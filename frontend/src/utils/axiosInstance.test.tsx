import { screen, waitFor } from '@testing-library/react';
import { http } from 'msw';

import { urls } from '../config/config';
import { API, fail, ok, orderer, server } from '../test/server';
import { renderApp } from '../test/renderApp';
import api from './axiosInstance';

describe('refresh on 401', () => {
  it('refreshes once for concurrent 401s and retries each request with the new token', async () => {
    let refreshCalls = 0;
    const seen: string[] = [];
    server.use(
      http.post(`${API}/auth/refresh`, () => {
        refreshCalls += 1;
        return ok({ access_token: 'fresh', expires_in: 900 });
      }),
      http.get(`${API}/auth/me`, ({ request }) => {
        const auth = request.headers.get('authorization') ?? '';
        seen.push(auth);
        return auth === 'Bearer fresh' ? ok(orderer) : fail(401, 'UNAUTHENTICATED');
      }),
    );
    const { store } = renderApp('/', { user: orderer, token: 'stale' });
    const results = await Promise.all([api.get(urls.authMe()), api.get(urls.authMe())]);
    expect(results.every((r) => r.status === 200)).toBe(true);
    expect(refreshCalls).toBe(1);
    expect(store.getState().auth.accessToken).toBe('fresh');
    expect(seen.filter((s) => s === 'Bearer fresh')).toHaveLength(2);
  });

  it('sends the user to login with a session-expired message when refresh fails', async () => {
    server.use(http.get(`${API}/auth/me`, () => fail(401, 'UNAUTHENTICATED')));
    const { store, router } = renderApp('/', { user: orderer, token: 'stale' });
    await expect(api.get(urls.authMe())).rejects.toBeTruthy();
    expect(store.getState().auth.status).toBe('anonymous');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(await screen.findByText(/session expired/i)).toBeInTheDocument();
  });
});

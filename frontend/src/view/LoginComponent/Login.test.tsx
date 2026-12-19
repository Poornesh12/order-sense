import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { API, fail, ok, orderer, server } from '../../test/server';
import { renderApp } from '../../test/renderApp';

describe('login', () => {
  it('signs in, keeps the token in memory and lands on the dashboard', async () => {
    let body: unknown;
    server.use(
      http.post(`${API}/auth/login`, async ({ request }) => {
        body = await request.json();
        return ok({ access_token: 'abc', token_type: 'bearer', expires_in: 900, user: orderer });
      }),
    );
    const { store, router } = renderApp('/login');
    await userEvent.type(screen.getByLabelText(/email/i), 'orderer@ordersense.local');
    await userEvent.type(screen.getByLabelText(/^password/i), 'orderer-pass-123');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByText(/good (morning|afternoon|evening), riley/i)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');
    expect(store.getState().auth.accessToken).toBe('abc');
    expect(body).toEqual({ email: 'orderer@ordersense.local', password: 'orderer-pass-123' });
    expect(window.localStorage.length).toBe(0);
  });

  it('shows a clear message for wrong credentials and lockout', async () => {
    server.use(http.post(`${API}/auth/login`, () => fail(401, 'INVALID_CREDENTIALS')));
    renderApp('/login');
    await userEvent.type(screen.getByLabelText(/email/i), 'x@y.local');
    await userEvent.type(screen.getByLabelText(/^password/i), 'nope');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/don’t match/i);

    server.use(http.post(`${API}/auth/login`, () => fail(429, 'ACCOUNT_LOCKED')));
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/15 minutes/i));
  });

  it('redirects anonymous users to login', async () => {
    const { router } = renderApp('/admin/users');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
  });
});

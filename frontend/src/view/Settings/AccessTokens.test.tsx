import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server } from '../../test/server';

const row = {
  id: 1,
  name: 'Claude Code',
  prefix: 'ab12cd34',
  permissions: ['catalog:view', 'order:view'],
  created_at: '2027-03-01T10:00:00Z',
  expires_at: '2027-03-31T10:00:00Z',
  last_used_at: null,
  revoked_at: null as string | null,
  active: true,
};

it('creates a token shown once, with chosen permissions, and revokes it', async () => {
  let items: (typeof row)[] = [];
  let posted: unknown = null;
  server.use(
    http.get(`${API}/me/access-tokens`, () =>
      ok({ items, permissions: ['catalog:view', 'order:view', 'order:edit', 'order:place'] }),
    ),
    http.post(`${API}/me/access-tokens`, async ({ request }) => {
      posted = await request.json();
      items = [row];
      return ok({ ...row, token: 'osk_ab12cd34_secretvalue' }, 201);
    }),
    http.delete(`${API}/me/access-tokens/1`, () => {
      items = [{ ...row, active: false, revoked_at: '2027-03-02T10:00:00Z' }];
      return ok(items[0]);
    }),
  );
  renderApp('/settings/access-tokens', { user: orderer });
  expect(await screen.findByText(/No tokens yet/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'New token' }));
  await userEvent.type(screen.getByLabelText('Name'), 'Claude Code');
  await userEvent.click(screen.getByRole('checkbox', { name: /Create and edit drafts/ }));
  await userEvent.click(screen.getByRole('button', { name: 'Create token' }));
  await waitFor(() =>
    expect(posted).toEqual({
      name: 'Claude Code',
      permissions: ['catalog:view', 'order:view', 'order:edit'],
      days: 30,
    }),
  );
  expect(await screen.findByTestId('new-token')).toHaveTextContent('osk_ab12cd34_secretvalue');
  const tokenRow = await screen.findByTestId('token-row');
  await userEvent.click(within(tokenRow).getByRole('button', { name: 'Revoke Claude Code' }));
  expect(await within(screen.getByTestId('token-row')).findByText('Revoked')).toBeInTheDocument();
});

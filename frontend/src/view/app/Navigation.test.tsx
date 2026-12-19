import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { admin, orderer } from '../../test/server';
import { renderApp } from '../../test/renderApp';

describe('navigation', () => {
  it('shows admin items only to users with the permission', async () => {
    renderApp('/', { user: orderer });
    const nav = (await screen.findAllByRole('navigation', { name: /main navigation/i }))[0];
    expect(within(nav).getByText('Dashboard')).toBeInTheDocument();
    expect(within(nav).queryByText('Users')).not.toBeInTheDocument();
  });

  it('shows the Users item to admins', async () => {
    renderApp('/', { user: admin });
    const nav = (await screen.findAllByRole('navigation', { name: /main navigation/i }))[0];
    expect(within(nav).getByText('Users')).toBeInTheDocument();
  });

  it('shows not-found for a page the user may not open', async () => {
    renderApp('/admin/users', { user: orderer });
    expect(await screen.findByText(/took a different route/i)).toBeInTheDocument();
  });

  it('signs out from the account menu', async () => {
    const { store, router } = renderApp('/', { user: orderer });
    await userEvent.click(await screen.findByRole('button', { name: /account menu/i }));
    await userEvent.click(await screen.findByRole('menuitem', { name: /sign out/i }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(store.getState().auth.accessToken).toBeNull();
  });
});

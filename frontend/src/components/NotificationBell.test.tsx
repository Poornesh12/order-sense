import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { renderApp } from '../test/renderApp';
import { API, ok, orderer, server } from '../test/server';

it('shows the unread count, opens a notification and marks all read', async () => {
  let readAll = false;
  let read: string | null = null;
  const items = [
    {
      id: 1,
      type: 'autopilot.drafts_ready',
      title: '2 drafts ready for R-101',
      body: 'Cutoff 14:00 — review and place.',
      link: '/orders',
      read_at: null,
      created_at: '2027-03-09T15:00:00Z',
    },
    {
      id: 2,
      type: 'reminder',
      title: 'Old one',
      body: '',
      link: null,
      read_at: '2027-03-09T15:00:00Z',
      created_at: '2027-03-08T15:00:00Z',
    },
  ];
  server.use(
    http.get(`${API}/notifications`, () =>
      ok({ items, total: 2, page: 1, page_size: 20, unread: readAll ? 0 : 1 }),
    ),
    http.post(`${API}/notifications/:id/read`, ({ params }) => {
      read = String(params.id);
      return ok({});
    }),
    http.post(`${API}/notifications/read-all`, () => {
      readAll = true;
      return ok({ marked: 1 });
    }),
  );
  renderApp('/', { user: orderer });
  const bell = await screen.findByRole('button', { name: 'Notifications (1 unread)' });
  await userEvent.click(bell);
  expect(await screen.findByText('2 drafts ready for R-101')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Mark all read' }));
  await waitFor(() => expect(readAll).toBe(true));
  await userEvent.keyboard('{Escape}');
  expect(await screen.findByRole('button', { name: 'Notifications' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Notifications' }));
  await userEvent.click(await screen.findByText('2 drafts ready for R-101'));
  await waitFor(() => expect(read).toBe('1'));
  expect(await screen.findByRole('heading', { name: /orders/i })).toBeInTheDocument();
});

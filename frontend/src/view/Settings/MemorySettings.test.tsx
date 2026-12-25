import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server, sse } from '../../test/server';

const rows = [
  {
    id: 1,
    scope: 'user',
    location: null,
    text: 'Round pastries to packs of 6',
    created_by: 'user_request',
    created_at: '2027-03-01T10:00:00Z',
    last_used_at: null,
    editable: true,
  },
  {
    id: 2,
    scope: 'location',
    location: 'DT-ATRIUM',
    text: 'Atrium Tower never wants nut products',
    created_by: 'user_request',
    created_at: '2027-03-02T10:00:00Z',
    last_used_at: '2027-03-08T10:00:00Z',
    editable: false,
  },
];

it('lists, edits and deletes memories; colleagues’ location memories are read-only', async () => {
  let patched: unknown = null;
  let deleted = false;
  server.use(
    http.get(`${API}/me/memories`, () =>
      ok({ items: deleted ? [rows[1]] : rows, count: 1, limit: 200 }),
    ),
    http.patch(`${API}/me/memories/1`, async ({ request }) => {
      patched = await request.json();
      return ok({});
    }),
    http.delete(`${API}/me/memories/1`, () => {
      deleted = true;
      return ok({ deleted: true });
    }),
  );
  renderApp('/settings/memory', { user: orderer });
  const [mine, place] = await screen.findAllByTestId('memory-row');
  expect(within(place).getByText(/added by a colleague/)).toBeInTheDocument();
  expect(within(place).queryByRole('button', { name: /Edit/ })).not.toBeInTheDocument();
  await userEvent.click(within(mine).getByRole('button', { name: /Edit Round pastries/ }));
  const box = await screen.findByLabelText('Memory text');
  await userEvent.clear(box);
  await userEvent.type(box, 'Round pastries to packs of 12');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(patched).toEqual({ text: 'Round pastries to packs of 12' }));
  await userEvent.click(within(mine).getByRole('button', { name: /Delete Round pastries/ }));
  await waitFor(() => expect(screen.getAllByTestId('memory-row')).toHaveLength(1));
});

it('shows a Remembered chip that can be undone', async () => {
  let undone = false;
  server.use(
    http.get(`${API}/assistant/status`, () =>
      ok({ enabled: true, model: 'm', daily_limit: 200, used_today: 0 }),
    ),
    http.get(`${API}/assistant/conversations`, () =>
      ok({ items: [], total: 0, page: 1, page_size: 30 }),
    ),
    http.post(`${API}/assistant/conversations`, () =>
      ok({ id: 'c-1', title: 'New conversation', created_at: '', updated_at: '' }),
    ),
    http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
      sse([
        [
          'turn_finished',
          {
            turn_id: 't',
            status: 'COMPLETED',
            usage: {},
            changed_orders: [],
            pending_actions: [],
            messages: [
              {
                id: 1,
                turn_id: 't',
                role: 'user',
                text: 'remember it',
                created_at: '2027-03-09T15:00:00Z',
                refs: [],
              },
              {
                id: 2,
                turn_id: 't',
                role: 'tool',
                text: 'Saved a preference',
                tool_name: 'save_memory',
                ok: true,
                created_at: '2027-03-09T15:00:01Z',
                refs: [
                  { type: 'memory', code: '7', label: 'Atrium Tower: no nut products', key: '7' },
                ],
              },
              {
                id: 3,
                turn_id: 't',
                role: 'assistant',
                text: 'I’ll remember that.',
                created_at: '2027-03-09T15:00:02Z',
                refs: [],
              },
            ],
          },
        ],
      ]),
    ),
    http.delete(`${API}/me/memories/7`, () => {
      undone = true;
      return ok({ deleted: true });
    }),
  );
  renderApp('/', { user: orderer });
  await userEvent.click(await screen.findByRole('button', { name: /^assistant$/i }));
  await userEvent.type(
    await screen.findByLabelText(/message the assistant/i),
    'remember it{Enter}',
  );
  const chip = await screen.findByTestId('memory-chip');
  expect(chip).toHaveTextContent('Remembered: Atrium Tower: no nut products');
  await userEvent.click(within(chip).getByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(undone).toBe(true));
  expect(await within(chip).findByText(/forgotten/)).toBeInTheDocument();
});

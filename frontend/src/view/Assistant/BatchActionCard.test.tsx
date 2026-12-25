import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import type { PendingAction } from '../../redux/assistantTypes';
import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server, sse } from '../../test/server';

const item = (n: number, review: 'ok' | 'needs_attention' = 'ok') => ({
  order_id: `o-${n}`,
  order_number: `OS-2027-00000${n}`,
  order_version: 2,
  location: { code: `LOC-${n}`, name: `Location ${n}` },
  delivery_date: '2027-03-10',
  cutoff_at: '2999-03-09T14:00:00-05:00',
  line_count: 4,
  total_quantity: 20,
  total_amount: '50.00',
  review,
  notes: review === 'ok' ? [] : ['Nut bar conflicts with the "no nuts" preference'],
  result: null,
});

const batch: PendingAction = {
  id: 'b-1',
  action_type: 'PLACE_ORDERS',
  status: 'PENDING',
  summary: {
    count: 3,
    total_quantity: 60,
    total_amount: '150.00',
    currency: 'USD',
    delivery_dates: ['2027-03-10'],
    earliest_cutoff_at: '2999-03-09T14:00:00-05:00',
    needs_attention: 1,
  } as unknown as PendingAction['summary'],
  expires_at: '2999-01-01T00:00:00Z',
  result: null,
  created_at: '2027-03-09T15:00:01Z',
  order_id: null,
  items: [item(1), item(2, 'needs_attention'), item(3)],
};

it('renders a batch card with review flags and shows per-order results after confirming', async () => {
  let confirmed = false;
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
            turn_id: 't-1',
            status: 'COMPLETED',
            usage: {},
            changed_orders: [],
            messages: [
              {
                id: 1,
                turn_id: 't-1',
                role: 'user',
                text: 'place them',
                created_at: '2027-03-09T15:00:00Z',
                refs: [],
              },
              {
                id: 2,
                turn_id: 't-1',
                role: 'assistant',
                text: 'Please confirm.',
                created_at: '2027-03-09T15:00:02Z',
                refs: [],
              },
            ],
            pending_actions: [batch],
          },
        ],
      ]),
    ),
    http.post(`${API}/assistant/actions/b-1/confirm`, () => {
      confirmed = true;
      return ok({
        ...batch,
        status: 'PARTIAL',
        result: { placed: 2, not_placed: 1 },
        items: [
          { ...item(1), result: { status: 'CONFIRMED' } },
          {
            ...item(2, 'needs_attention'),
            result: { status: 'STALE', message: 'changed since prepared' },
          },
          { ...item(3), result: { status: 'CONFIRMED' } },
        ],
      });
    }),
    http.get(`${API}/assistant/conversations/c-1`, () =>
      ok({
        id: 'c-1',
        title: 't',
        created_at: '',
        updated_at: '',
        messages: [],
        pending_actions: [],
      }),
    ),
  );
  const { store } = renderApp('/', { user: orderer });
  await userEvent.click(await screen.findByRole('button', { name: /^assistant$/i }));
  await userEvent.type(await screen.findByLabelText(/message the assistant/i), 'place them{Enter}');
  const card = await screen.findByTestId('batch-action');
  expect(within(card).getByText('Place 3 orders?')).toBeInTheDocument();
  expect(within(card).getAllByTestId('batch-item')).toHaveLength(3);
  expect(within(card).getByText(/1 order needs a look/)).toBeInTheDocument();
  expect(within(card).getByText(/Nut bar conflicts/)).toBeInTheDocument();
  expect(within(card).getByText('$150.00')).toBeInTheDocument();
  await userEvent.click(within(card).getByRole('button', { name: 'Confirm all' }));
  await waitFor(() => expect(confirmed).toBe(true));
  await waitFor(() =>
    expect(store.getState().assistant.changedOrders['OS-2027-000001']).toBeGreaterThan(0),
  );
  expect(store.getState().assistant.changedOrders['OS-2027-000002']).toBeUndefined();
});

import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import type { PendingAction } from '../../redux/assistantTypes';
import { makeOrder, menu } from '../../test/orderFixtures';
import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server, sse } from '../../test/server';

const action: PendingAction = {
  id: 'a-1',
  action_type: 'PLACE_ORDER',
  status: 'PENDING',
  summary: {
    order_number: 'OS-2027-000001',
    location: { code: 'DT-ATRIUM', name: 'Atrium Tower' },
    delivery_date: '2027-03-10',
    cutoff_at: '2999-03-09T14:00:00-05:00',
    total_quantity: 3,
    total_amount: '22.50',
    lines: [{ sku: 'WRAP', name: 'Chicken Wrap', quantity: 3, line_amount: '22.50' }],
    reason: null,
  },
  expires_at: '2999-01-01T00:00:00Z',
  result: null,
  created_at: '2027-03-09T15:00:01Z',
  order_id: 'o-1',
};

function enabled(extra: Parameters<typeof server.use> = []) {
  server.use(
    http.get(`${API}/assistant/status`, () =>
      ok({ enabled: true, model: 'gemini-helium', daily_limit: 200, used_today: 3 }),
    ),
    http.get(`${API}/assistant/conversations`, () =>
      ok({ items: [], total: 0, page: 1, page_size: 30 }),
    ),
    http.post(`${API}/assistant/conversations`, () =>
      ok({
        id: 'c-1',
        title: 'New conversation',
        created_at: '2027-03-09T15:00:00Z',
        updated_at: '2027-03-09T15:00:00Z',
      }),
    ),
    ...extra,
  );
}

/** The streamed form of a finished turn: started, then finished with the stored rows. */
function turnStream(result: { turn_id: string; messages: object[] } & Record<string, unknown>) {
  return sse([
    [
      'turn_started',
      { turn_id: result.turn_id, conversation_id: 'c-1', user_message: result.messages[0] },
    ],
    ['turn_finished', result],
  ]);
}

async function openDrawer() {
  await userEvent.click(await screen.findByRole('button', { name: /^assistant$/i }));
}

describe('assistant drawer', () => {
  it('explains when the assistant is not configured', async () => {
    server.use(
      http.get(`${API}/assistant/status`, () =>
        ok({ enabled: false, model: null, daily_limit: 200, used_today: 0 }),
      ),
    );
    renderApp('/', { user: orderer });
    await openDrawer();
    expect(await screen.findByText(/isn’t set up on this server/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/message the assistant/i)).not.toBeInTheDocument();
  });

  it('sends a message and renders the reply, tool chips and references', async () => {
    let sent: unknown;
    enabled([
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, async ({ request }) => {
        sent = await request.json();
        return turnStream({
          turn_id: 't-1',
          status: 'COMPLETED',
          messages: [
            {
              id: 1,
              turn_id: 't-1',
              role: 'user',
              text: 'Build an order',
              created_at: '2027-03-09T15:00:00Z',
              refs: [],
            },
            {
              id: 2,
              turn_id: 't-1',
              role: 'assistant',
              text: null,
              tool_calls: ['create_draft_order'],
              created_at: '2027-03-09T15:00:01Z',
              refs: [],
            },
            {
              id: 3,
              turn_id: 't-1',
              role: 'tool',
              text: 'Created draft',
              tool_name: 'create_draft_order',
              ok: true,
              created_at: '2027-03-09T15:00:02Z',
              refs: [
                { type: 'order', code: 'OS-2027-000001', label: 'OS-2027-000001', key: 'o-1' },
              ],
            },
            {
              id: 4,
              turn_id: 't-1',
              role: 'assistant',
              text: 'Done:\n\n- **Chicken Wrap** × 3',
              created_at: '2027-03-09T15:00:03Z',
              refs: [],
            },
          ],
          pending_actions: [],
          usage: { input_tokens: 10, output_tokens: 5 },
          changed_orders: ['OS-2027-000001'],
        });
      }),
    ]);
    const { store } = renderApp('/', { user: orderer });
    await openDrawer();
    expect(await screen.findByText(/197 of 200 messages left today/i)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/message the assistant/i), 'Build an order{Enter}');
    expect(await screen.findByText('Chicken Wrap')).toBeInTheDocument(); // markdown bold rendered
    expect(sent).toEqual({ text: 'Build an order' });
    expect(screen.getByText('Created draft')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'OS-2027-000001' })).toHaveAttribute(
      'href',
      '/orders/o-1',
    );
    expect(store.getState().assistant.changedOrders['OS-2027-000001']).toBeGreaterThan(0);
  });

  it('renders a confirmation card and confirms it', async () => {
    let confirmed = false;
    enabled([
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
        turnStream({
          turn_id: 't-2',
          status: 'COMPLETED',
          messages: [
            {
              id: 1,
              turn_id: 't-2',
              role: 'user',
              text: 'place it',
              created_at: '2027-03-09T15:00:00Z',
              refs: [],
            },
            {
              id: 2,
              turn_id: 't-2',
              role: 'assistant',
              text: 'Please confirm on the card.',
              created_at: '2027-03-09T15:00:03Z',
              refs: [],
            },
          ],
          pending_actions: [action],
          usage: {},
          changed_orders: [],
        }),
      ),
      http.post(`${API}/assistant/actions/a-1/confirm`, () => {
        confirmed = true;
        return ok({
          ...action,
          status: 'CONFIRMED',
          result: { order_number: 'OS-2027-000001', status: 'PLACED' },
        });
      }),
      http.get(`${API}/assistant/conversations/c-1`, () =>
        ok({
          id: 'c-1',
          title: 'place it',
          created_at: '',
          updated_at: '',
          pending_actions: [{ ...action, status: 'CONFIRMED' }],
          messages: [
            {
              id: 9,
              turn_id: null,
              role: 'system_note',
              text: 'Order OS-2027-000001 was placed after your confirmation.',
              created_at: '2027-03-09T15:01:00Z',
              refs: [],
            },
          ],
        }),
      ),
    ]);
    renderApp('/', { user: orderer });
    await openDrawer();
    await userEvent.type(screen.getByLabelText(/message the assistant/i), 'place it{Enter}');
    const card = await screen.findByTestId('pending-action');
    expect(within(card).getByText('Place order?')).toBeInTheDocument();
    expect(within(card).getAllByText('$22.50')).toHaveLength(2); // line + total
    expect(confirmed).toBe(false);
    await userEvent.click(within(card).getByRole('button', { name: /confirm/i }));
    await waitFor(() => expect(confirmed).toBe(true));
    expect(await screen.findByText(/placed after your confirmation/i)).toBeInTheDocument();
    expect(
      within(await screen.findByTestId('pending-action')).getByText('Placed'),
    ).toBeInTheDocument();
  });

  it('shows a clear message at the daily limit', async () => {
    enabled([
      http.post(
        `${API}/assistant/conversations/c-1/messages/stream`,
        () =>
          new Response(
            JSON.stringify({
              status: { statusCode: 429, statusMessage: 'limit' },
              result: null,
              error: { code: 'ASSISTANT_DAILY_LIMIT', details: {} },
            }),
            { status: 429, headers: { 'content-type': 'application/json' } },
          ),
      ),
    ]);
    renderApp('/', { user: orderer });
    await openDrawer();
    await userEvent.type(await screen.findByLabelText(/message the assistant/i), 'hi{Enter}');
    expect(await screen.findByText(/used all your assistant messages/i)).toBeInTheDocument();
  });
});

describe('order builder sync', () => {
  it('reloads an unedited draft when the assistant changes it', async () => {
    let gets = 0;
    enabled([
      http.get(`${API}/orders/o-1`, () => {
        gets += 1;
        return ok(makeOrder({ version: gets }));
      }),
      http.get(`${API}/delivery-locations/7/menu`, () => ok(menu)),
      http.get(`${API}/delivery-locations/7/suggestions`, () => ok({ items: [] })),
    ]);
    const { store } = renderApp('/orders/o-1/edit', { user: orderer });
    await screen.findByLabelText('Quantity for Chicken Wrap');
    await new Promise((r) => setTimeout(r, 5));
    store.dispatch({
      type: 'assistant/send/fulfilled',
      payload: {
        messages: [],
        pending_actions: [],
        changed_orders: ['OS-2027-000001'],
        conversationId: 'c-1',
      },
      meta: {},
    });
    await waitFor(() => expect(gets).toBe(2));
  });
});

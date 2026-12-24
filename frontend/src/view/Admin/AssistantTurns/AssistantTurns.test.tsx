import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import type { AdminTurnRow, TurnTimeline } from '../../../redux/assistantTypes';
import { renderApp } from '../../../test/renderApp';
import { admin, API, ok, orderer, server } from '../../../test/server';

const row: AdminTurnRow = {
  id: 't-1',
  conversation_id: 'c-1',
  user: { id: 3, full_name: 'Riley Ortiz', email: 'orderer@ordersense.local' },
  status: 'COMPLETED',
  error_code: null,
  steps: 2,
  input_tokens: 1800,
  output_tokens: 120,
  total_tokens: 1920,
  model: 'nemotron',
  prompt_version: '2026-12-24.1',
  toolset_version: '24a6a48e791b',
  started_at: '2027-03-09T15:00:00Z',
  finished_at: '2027-03-09T15:00:04Z',
  duration_ms: 4200,
  question: 'Which locations still need orders?',
  feedback: { up: 0, down: 1, comment: 'Wrong location' },
};

const detail: TurnTimeline = {
  ...row,
  conversation_title: 'Which locations still need orders?',
  cancel_requested_at: null,
  user_message: 'Which locations still need orders?',
  final_reply: 'Two locations still need an order.',
  pending_actions: [],
  ratings: [
    {
      message_id: 9,
      rating: 'down',
      comment: 'Wrong location',
      user: { id: 3, full_name: 'Riley Ortiz' },
      created_at: '2027-03-09T15:01:00Z',
    },
  ],
  timeline: [
    {
      step: 1,
      message_id: 7,
      started_at: '2027-03-09T15:00:00Z',
      duration_ms: 1500,
      model: 'nemotron',
      input_tokens: 800,
      output_tokens: 40,
      text: null,
      synthetic: false,
      tool_calls: [
        {
          id: 'k1',
          name: 'get_order',
          arguments: { order_number: 'OS-404' },
          ok: false,
          error_code: 'NOT_FOUND',
          result: { ok: false, error: { code: 'NOT_FOUND' } },
          label: 'Opened order — NOT_FOUND',
          duration_ms: 12,
        },
      ],
    },
    {
      step: 2,
      message_id: 9,
      started_at: '2027-03-09T15:00:02Z',
      duration_ms: 2100,
      model: 'nemotron',
      input_tokens: 1000,
      output_tokens: 80,
      text: 'Two locations still need an order.',
      synthetic: false,
      tool_calls: [],
    },
  ],
};

describe('admin assistant turns', () => {
  it('lists turns, filters by feedback and opens the timeline', async () => {
    const queries: URLSearchParams[] = [];
    server.use(
      http.get(`${API}/admin/assistant/turns`, ({ request }) => {
        queries.push(new URL(request.url).searchParams);
        return ok({ items: [row], total: 1, page: 1, page_size: 25 });
      }),
      http.get(`${API}/admin/assistant/turns/t-1`, () => ok(detail)),
    );
    renderApp('/admin/assistant', { user: admin });
    const cell = await screen.findByText('Which locations still need orders?');
    const tableRow = cell.closest('tr') as HTMLElement;
    expect(within(tableRow).getByText('Riley Ortiz')).toBeInTheDocument();
    expect(within(tableRow).getByText('1,920')).toBeInTheDocument();
    expect(within(tableRow).getByText('4.2 s')).toBeInTheDocument();
    expect(within(tableRow).getByLabelText('thumbs down')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Thumbs down' }));
    await waitFor(() => expect(queries.at(-1)?.get('feedback')).toBe('down'));
    await userEvent.click(screen.getByLabelText('Errors only'));
    await waitFor(() => expect(queries.at(-1)?.get('has_error')).toBe('true'));

    await userEvent.click(screen.getByText('Which locations still need orders?'));
    expect(await screen.findByText('Step 1')).toBeInTheDocument();
    expect(screen.getByText('get_order')).toBeInTheDocument();
    expect(screen.getByText('NOT_FOUND')).toBeInTheDocument();
    expect(screen.getAllByText('Two locations still need an order.').length).toBeGreaterThan(0);
    expect(screen.getByText('“Wrong location”')).toBeInTheDocument();
    expect(screen.getByText('24a6a48e791b')).toBeInTheDocument();
    await userEvent.click(screen.getByText('get_order'));
    expect(await screen.findByText(/"order_number": "OS-404"/)).toBeInTheDocument();
  });

  it('is only for admins', async () => {
    renderApp('/admin/assistant', { user: orderer });
    expect(
      await screen.findByText(/don’t have access|not allowed|permission/i),
    ).toBeInTheDocument();
  });
});

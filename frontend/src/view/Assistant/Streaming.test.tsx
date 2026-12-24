import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { parseSse } from '../../utils/sse';
import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server, sse } from '../../test/server';

const userMessage = {
  id: 1,
  turn_id: 't-1',
  role: 'user',
  text: 'Find vegan lunch',
  created_at: '2027-03-09T15:00:00Z',
  refs: [],
};

function finished(status: string, reply: string, extra: object[] = []) {
  return {
    turn_id: 't-1',
    status,
    usage: { input_tokens: 10, output_tokens: 5 },
    changed_orders: [],
    pending_actions: [],
    messages: [
      userMessage,
      ...extra,
      {
        id: 4,
        turn_id: 't-1',
        role: 'assistant',
        text: reply,
        created_at: '2027-03-09T15:00:03Z',
        refs: [],
        feedback: null,
      },
    ],
  };
}

const toolRow = {
  id: 3,
  turn_id: 't-1',
  role: 'tool',
  text: 'Searched products',
  tool_name: 'search_products',
  ok: true,
  created_at: '2027-03-09T15:00:02Z',
  refs: [],
};

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((r) => (resolve = r));
  return { promise, resolve };
}

function enabled(...extra: Parameters<typeof server.use>) {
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
    ...extra,
  );
}

async function ask(text: string) {
  await userEvent.click(await screen.findByRole('button', { name: /^assistant$/i }));
  await userEvent.type(await screen.findByLabelText(/message the assistant/i), `${text}{Enter}`);
}

describe('sse parser', () => {
  it('splits events, skips keep-alive comments and keeps partial input', () => {
    const { events, rest } = parseSse(
      ': ping\n\nevent: text_delta\ndata: {"text":"Hi"}\n\nevent: step_started\ndata: {"st',
    );
    expect(events).toEqual([{ event: 'text_delta', data: { text: 'Hi' } }]);
    expect(rest).toBe('event: step_started\ndata: {"st');
  });
});

describe('streaming assistant', () => {
  it('shows tool chips and text as they arrive, then the stored reply', async () => {
    const gate = deferred();
    const finish = deferred();
    enabled();
    server.use(
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
        sse([
          ['turn_started', { turn_id: 't-1', conversation_id: 'c-1', user_message: userMessage }],
          ['step_started', { step: 1 }],
          [
            'tool_call_started',
            { step: 1, call_id: 'k1', name: 'search_products', args_summary: "text='vegan'" },
          ],
          gate.promise,
          [
            'tool_call_finished',
            {
              step: 1,
              call_id: 'k1',
              name: 'search_products',
              ok: true,
              summary: 'Searched products',
              duration_ms: 12,
            },
          ],
          ['step_started', { step: 2 }],
          ['text_delta', { step: 2, text: 'Here are ' }],
          ['text_delta', { step: 2, text: 'two options' }],
          finish.promise,
          [
            'turn_finished',
            finished('COMPLETED', 'Here are two options: **Falafel Wrap** and Quinoa Bowl.', [
              toolRow,
            ]),
          ],
        ]),
      ),
    );
    const { store } = renderApp('/', { user: orderer });
    await ask('Find vegan lunch');
    const live = await screen.findByTestId('live-turn');
    const chip = await within(live).findByText('Searching products…');
    expect(chip.closest('[data-status]')).toHaveAttribute('data-status', 'running');
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
    gate.resolve();
    expect(await within(live).findByText(/Here are two options/)).toBeInTheDocument();
    expect(within(live).getByText('Searched products').closest('[data-status]')).toHaveAttribute(
      'data-status',
      'ok',
    );
    finish.resolve();
    expect(await screen.findByText('Falafel Wrap')).toBeInTheDocument(); // stored markdown reply
    expect(screen.queryByTestId('live-turn')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeInTheDocument();
    expect(store.getState().assistant.messages.map((m) => m.id)).toEqual([1, 3, 4]);
  });

  it('stops a running turn', async () => {
    const cancelled = deferred();
    let cancelUrl = '';
    enabled(
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
        sse([
          ['turn_started', { turn_id: 't-1', conversation_id: 'c-1', user_message: userMessage }],
          ['step_started', { step: 1 }],
          cancelled.promise,
          [
            'turn_finished',
            finished('CANCELLED', 'Stopped as you asked. Before stopping I did: nothing yet.'),
          ],
        ]),
      ),
      http.post(`${API}/assistant/turns/:id/cancel`, ({ request }) => {
        cancelUrl = new URL(request.url).pathname;
        cancelled.resolve();
        return ok({ turn_id: 't-1', cancel_requested: true });
      }),
    );
    renderApp('/', { user: orderer });
    await ask('Find vegan lunch');
    const stop = await screen.findByRole('button', { name: 'Stop' });
    await waitFor(() => expect(stop).toBeEnabled()); // enabled once the turn id is known
    await userEvent.click(stop);
    expect(await screen.findByText(/Stopped as you asked/)).toBeInTheDocument();
    expect(cancelUrl).toBe('/api/v1/assistant/turns/t-1/cancel');
  });

  it('sends thumbs up and thumbs down with a comment', async () => {
    const bodies: unknown[] = [];
    enabled(
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
        sse([['turn_finished', finished('COMPLETED', 'Falafel Wrap is vegan.')]]),
      ),
      http.post(`${API}/assistant/messages/4/feedback`, async ({ request }) => {
        bodies.push(await request.json());
        return ok({});
      }),
    );
    renderApp('/', { user: orderer });
    await ask('Find vegan lunch');
    await userEvent.click(await screen.findByRole('button', { name: 'Good answer' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Good answer' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Bad answer' }));
    await userEvent.type(await screen.findByLabelText('Feedback comment'), 'Not vegan');
    await userEvent.click(screen.getByRole('button', { name: 'Send feedback' }));
    await waitFor(() =>
      expect(bodies).toEqual([
        { rating: 'up', comment: null },
        { rating: 'down', comment: 'Not vegan' },
      ]),
    );
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Bad answer' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    ); // the dialog hides the page until its exit transition ends
  });

  it('reports an error event from the stream', async () => {
    enabled(
      http.post(`${API}/assistant/conversations/c-1/messages/stream`, () =>
        sse([
          ['turn_started', { turn_id: 't-1', conversation_id: 'c-1', user_message: userMessage }],
          ['error', { code: 'ASSISTANT_UPSTREAM_ERROR', message: 'down', details: {} }],
        ]),
      ),
    );
    renderApp('/', { user: orderer });
    await ask('Find vegan lunch');
    expect(await screen.findByText(/didn’t respond. Your message was saved/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.getByText('Find vegan lunch')).toBeInTheDocument();
  });
});

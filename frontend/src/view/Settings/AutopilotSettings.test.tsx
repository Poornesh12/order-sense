import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server } from '../../test/server';

const off = {
  globally_enabled: true,
  enabled: false,
  route_codes: [],
  triggers: [],
  lead_hours: 3,
  since: null,
  available_routes: [
    { code: 'R-101', name: 'Downtown Core' },
    { code: 'R-102', name: 'Harbor' },
  ],
  available_triggers: ['CUTOFF_APPROACHING', 'PRODUCT_UNAVAILABLE'],
};

it('turns Autopilot on for chosen routes and triggers', async () => {
  let sent: unknown = null;
  server.use(
    http.get(`${API}/me/autopilot`, () => ok(off)),
    http.put(`${API}/me/autopilot`, async ({ request }) => {
      sent = await request.json();
      return ok({
        ...off,
        enabled: true,
        route_codes: ['R-101'],
        triggers: ['CUTOFF_APPROACHING'],
        lead_hours: 6,
        since: '2027-03-09T15:00:00Z',
      });
    }),
  );
  renderApp('/settings/autopilot', { user: orderer });
  await userEvent.click(await screen.findByLabelText('Autopilot on'));
  await userEvent.click(screen.getByRole('button', { name: /R-102/ })); // deselect R-102
  await userEvent.click(screen.getByRole('checkbox', { name: /Product unavailable/ }));
  screen.getByRole('slider', { name: 'Lead time in hours' }).focus();
  await userEvent.keyboard('{ArrowRight}{ArrowRight}{ArrowRight}');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(sent).toEqual({
      route_codes: ['R-101'],
      triggers: ['CUTOFF_APPROACHING'],
      lead_hours: 6,
    }),
  );
  expect(await screen.findByText(/On since/)).toBeInTheDocument();
});

it('opens the assistant on a conversation from a notification link', async () => {
  let opened = false;
  server.use(
    http.get(`${API}/assistant/status`, () =>
      ok({ enabled: true, model: 'm', daily_limit: 200, used_today: 0 }),
    ),
    http.get(`${API}/assistant/conversations`, () =>
      ok({ items: [], total: 0, page: 1, page_size: 30 }),
    ),
    http.get(`${API}/assistant/conversations/c-9`, () => {
      opened = true;
      return ok({
        id: 'c-9',
        title: 'Autopilot · R-101',
        created_at: '',
        updated_at: '',
        messages: [
          {
            id: 1,
            turn_id: 't',
            role: 'user',
            text: 'Scheduled check',
            created_at: '2027-03-09T15:00:00Z',
            refs: [],
          },
          {
            id: 2,
            turn_id: 't',
            role: 'assistant',
            text: 'Two drafts are ready for you.',
            created_at: '2027-03-09T15:00:01Z',
            refs: [],
          },
        ],
        pending_actions: [],
      });
    }),
  );
  renderApp('/?assistant=c-9', { user: orderer });
  await waitFor(() => expect(opened).toBe(true));
  expect(await screen.findByText('Two drafts are ready for you.')).toBeInTheDocument();
});

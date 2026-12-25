import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { makeOrder, menu } from '../../test/orderFixtures';
import { renderApp } from '../../test/renderApp';
import { API, ok, orderer, server } from '../../test/server';

const proposal = {
  id: 'p-1',
  action_type: 'UPDATE_DRAFT',
  status: 'PENDING',
  summary: {
    order_number: 'OS-2027-000001',
    order_status: 'DRAFT',
    location: { code: 'DT-ATRIUM', name: 'Atrium Tower' },
    delivery_date: '2027-03-10',
    cutoff_at: '2999-03-09T14:00:00-05:00',
    rationale:
      'Chicken Wrap is unavailable tomorrow; Falafel Wrap is the closest vegan-friendly swap.',
    diff: [
      { sku: 'WRAP', name: 'Chicken Wrap', from: 3, to: 0 },
      { sku: 'FALAFEL', name: 'Falafel Wrap', from: 0, to: 3 },
    ],
    manual: false,
    total_before: '22.50',
    total_after: '20.85',
  },
  expires_at: '2999-01-01T00:00:00Z',
  result: null,
  created_at: '2027-03-09T15:00:01Z',
  order_id: 'o-1',
  items: null,
  created_by_trigger: 'autopilot',
};

it('shows an Autopilot proposal with its diff and applies it', async () => {
  let applied = false;
  let gets = 0;
  server.use(
    http.get(`${API}/orders/o-1`, () => {
      gets += 1;
      return ok(makeOrder({ version: gets }));
    }),
    http.get(`${API}/delivery-locations/7/menu`, () => ok(menu)),
    http.get(`${API}/delivery-locations/7/suggestions`, () => ok({ items: [] })),
    http.get(`${API}/orders/o-1/proposals`, () => ok({ items: applied ? [] : [proposal] })),
    http.post(`${API}/assistant/actions/p-1/confirm`, () => {
      applied = true;
      return ok({ ...proposal, status: 'CONFIRMED' });
    }),
  );
  renderApp('/orders/o-1/edit', { user: orderer });
  const card = await screen.findByTestId('proposal');
  expect(within(card).getByText('Autopilot')).toBeInTheDocument();
  expect(within(card).getByText(/closest vegan-friendly swap/)).toBeInTheDocument();
  const lines = within(card).getAllByTestId('proposal-line');
  expect(lines[0]).toHaveTextContent('Chicken Wrap3remove');
  expect(lines[1]).toHaveTextContent('Falafel Wrap03');
  await userEvent.click(within(card).getByRole('button', { name: 'Apply' }));
  await waitFor(() => expect(applied).toBe(true));
  await waitFor(() => expect(gets).toBe(2)); // the order reloads with the applied changes
  await waitFor(() => expect(screen.queryByTestId('proposal')).not.toBeInTheDocument());
});

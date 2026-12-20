import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';

import { makeOrder, menu } from '../../test/orderFixtures';
import { renderApp } from '../../test/renderApp';
import { API, fail, ok, orderer, server } from '../../test/server';

function serveEditor(order = makeOrder()) {
  server.use(
    http.get(`${API}/orders/o-1`, () => ok(order)),
    http.get(`${API}/delivery-locations/7/menu`, () => ok(menu)),
    http.get(`${API}/delivery-locations/7/suggestions`, () =>
      ok({
        items: [
          {
            product_id: 1,
            sku: 'WRAP',
            name: 'Chicken Wrap',
            quantity: 6,
            basis: 'history',
            history: [5, 7],
          },
        ],
      }),
    ),
  );
}

describe('order editor', () => {
  it('edits quantities with live totals and saves lines with the version', async () => {
    serveEditor();
    let sent: unknown;
    server.use(
      http.put(`${API}/orders/o-1/lines`, async ({ request }) => {
        sent = await request.json();
        return ok(makeOrder({ version: 2 }));
      }),
    );
    renderApp('/orders/o-1/edit', { user: orderer });
    const juice = await screen.findByLabelText('Quantity for Green Juice');
    await userEvent.type(juice, '4');
    expect(screen.getByText('$38.50')).toBeInTheDocument(); // 3 × 7.50 + 4 × 4.00
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /save draft/i }));
    await waitFor(() =>
      expect(sent).toEqual({
        version: 1,
        lines: [
          { product_id: 1, quantity: 3 },
          { product_id: 2, quantity: 4 },
        ],
      }),
    );
    await waitFor(() => expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument());
  });

  it('flags quantities outside the menu limits and blocks saving', async () => {
    serveEditor();
    renderApp('/orders/o-1/edit', { user: orderer });
    const wrap = await screen.findByLabelText('Quantity for Chicken Wrap');
    await userEvent.clear(wrap);
    await userEvent.type(wrap, '1');
    expect(screen.getByText('Min 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /save draft/i })).toBeDisabled();
  });

  it('explains a version conflict and reloads on request', async () => {
    serveEditor();
    let gets = 0;
    server.use(
      http.get(`${API}/orders/o-1`, () => {
        gets += 1;
        return ok(makeOrder({ version: gets > 1 ? 5 : 1 }));
      }),
      http.put(`${API}/orders/o-1/lines`, () => fail(409, 'VERSION_CONFLICT')),
    );
    renderApp('/orders/o-1/edit', { user: orderer });
    await userEvent.type(await screen.findByLabelText('Quantity for Green Juice'), '2');
    await userEvent.click(screen.getByRole('button', { name: /save draft/i }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/possibly the assistant/i)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: /reload order/i }));
    await waitFor(() => expect(gets).toBe(2));
  });
});

describe('review and place', () => {
  it('places only after confirmation and opens the order', async () => {
    let placed = false;
    server.use(
      http.get(`${API}/orders/o-1`, () =>
        ok(
          placed
            ? makeOrder({ status: 'PLACED', publish_status: 'PENDING', version: 2 })
            : makeOrder(),
        ),
      ),
      http.get(`${API}/orders/o-1/timeline`, () => ok([])),
      http.post(`${API}/orders/o-1/place`, () => {
        placed = true;
        return ok({ order: makeOrder({ status: 'PLACED', version: 2 }), repriced_lines: [] });
      }),
    );
    const { router } = renderApp('/orders/o-1/review', { user: orderer });
    await userEvent.click(await screen.findByRole('button', { name: /place order/i }));
    expect(placed).toBe(false);
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: /place order/i }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/orders/o-1'));
    expect(placed).toBe(true);
    expect(await screen.findByText(/order placed/i)).toBeInTheDocument();
  });
});

describe('order detail', () => {
  it('cancels a placed order with a reason', async () => {
    let body: unknown;
    server.use(
      http.get(`${API}/orders/o-1`, () =>
        ok(
          makeOrder({
            status: 'PLACED',
            publish_status: 'PUBLISHED',
            version: 2,
            allowed_actions: {
              can_edit: false,
              can_place: false,
              can_cancel: true,
              can_delete: false,
            },
          }),
        ),
      ),
      http.get(`${API}/orders/o-1/timeline`, () =>
        ok([
          {
            at: '2027-03-08T10:00:00Z',
            kind: 'order.placed',
            label: 'Placed',
            user: 'Riley Ortiz',
            source: 'ui',
            details: {},
          },
        ]),
      ),
      http.post(`${API}/orders/o-1/cancel`, async ({ request }) => {
        body = await request.json();
        return ok(
          makeOrder({
            status: 'CANCELLED',
            version: 3,
            cancel_reason: 'Site closed',
            cancelled_by: 'Riley Ortiz',
            allowed_actions: {
              can_edit: false,
              can_place: false,
              can_cancel: false,
              can_delete: false,
            },
          }),
        );
      }),
    );
    renderApp('/orders/o-1', { user: orderer });
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: /cancel order/i }));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: /cancel order/i });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/reason/i), 'Site closed');
    await userEvent.click(confirm);
    await waitFor(() => expect(body).toEqual({ version: 2, reason: 'Site closed' }));
    expect(
      await screen.findByText('Cancelled', { selector: '.MuiChip-label' }),
    ).toBeInTheDocument();
  });
});

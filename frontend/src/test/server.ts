import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';

import type { Me } from '../redux/types';

// Same origin as jsdom, so XHR does not apply CORS checks.
export const API = `${window.location.origin}/api/v1`;

export const ok = <T>(result: T, status = 200) =>
  HttpResponse.json(
    { status: { statusCode: status, statusMessage: 'success' }, result },
    { status },
  );

export const fail = (status: number, code: string, message = code) =>
  HttpResponse.json(
    {
      status: { statusCode: status, statusMessage: message },
      result: null,
      error: { code, details: {} },
    },
    { status },
  );

export const orderer: Me = {
  id: 3,
  email: 'orderer@ordersense.local',
  full_name: 'Riley Ortiz',
  role: 'orderer',
  permissions: [
    'catalog:view',
    'order:view',
    'order:edit',
    'order:place',
    'order:cancel',
    'assistant:use',
  ],
  routes: [{ id: 1, code: 'R-101', name: 'Downtown Core' }],
};

export const admin: Me = {
  ...orderer,
  id: 1,
  email: 'admin@ordersense.local',
  full_name: 'Avery Admin',
  role: 'admin',
  permissions: [
    ...orderer.permissions,
    'insights:view',
    'admin:users',
    'admin:knowledge',
    'admin:events',
    'admin:assistant',
  ],
  routes: [],
};

const emptyPage = { items: [], total: 0, page: 1, page_size: 20 };

export const server = setupServer(
  http.post(`${API}/auth/refresh`, () => fail(401, 'UNAUTHENTICATED')),
  http.post(`${API}/auth/logout`, () => ok({ signed_out: true })),
  // Dashboard data (tests override these when they care)
  http.get(`${API}/insights/missing-orders`, () => ok({ delivery_date: '2027-03-10', items: [] })),
  http.get(`${API}/orders`, () => ok(emptyPage)),
  http.get(`${API}/alerts`, () => ok(emptyPage)),
  http.get(`${API}/routes`, () => ok(emptyPage)),
  http.get(`${API}/notifications`, () => ok({ ...emptyPage, unread: 0 })),
  http.get(`${API}/orders/:id/proposals`, () => ok({ items: [] })),
);

const encoder = new TextEncoder();

/** A `text/event-stream` response. Each item is an event, or a promise to wait for before going on. */
export const sse = (items: ([string, unknown] | Promise<unknown>)[]) =>
  new HttpResponse(
    new ReadableStream({
      async start(controller) {
        for (const item of items) {
          if (item instanceof Promise) {
            await item;
            continue;
          }
          const [event, data] = item;
          controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
        }
        controller.close();
      },
    }),
    { headers: { 'content-type': 'text/event-stream' } },
  );

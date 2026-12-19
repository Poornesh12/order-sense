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
  ],
  routes: [],
};

export const server = setupServer(
  http.post(`${API}/auth/refresh`, () => fail(401, 'UNAUTHENTICATED')),
  http.post(`${API}/auth/logout`, () => ok({ signed_out: true })),
);

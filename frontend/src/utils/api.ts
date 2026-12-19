import { isAxiosError } from 'axios';

export interface Envelope<T> {
  status: { statusCode: number; statusMessage: string };
  result: T;
  error?: { code: string; details: Record<string, unknown> };
}

export interface PageResult<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ApiError {
  status: number;
  code: string;
  message: string;
  details: Record<string, unknown>;
}

export function toApiError(err: unknown): ApiError {
  if (isAxiosError(err)) {
    const body = err.response?.data as Envelope<unknown> | undefined;
    if (body?.error) {
      return {
        status: body.status.statusCode,
        code: body.error.code,
        message: body.status.statusMessage,
        details: body.error.details ?? {},
      };
    }
    if (!err.response) {
      return { status: 0, code: 'NETWORK_ERROR', message: 'Cannot reach the server', details: {} };
    }
    return { status: err.response.status, code: 'HTTP_ERROR', message: err.message, details: {} };
  }
  return { status: 0, code: 'UNKNOWN', message: String(err), details: {} };
}

export function fieldErrors(err: ApiError): Record<string, string> {
  const fields = (err.details.fields ?? []) as { loc: (string | number)[]; msg: string }[];
  return Object.fromEntries(fields.map((f) => [String(f.loc[f.loc.length - 1]), f.msg]));
}

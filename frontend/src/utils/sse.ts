import { getConfig } from '../config/config';
import type { ApiError, Envelope } from './api';
import { currentAccessToken, refreshAccessToken } from './axiosInstance';

export interface SseEvent {
  event: string;
  data: unknown;
}

/** Splits a server-sent-events text buffer into complete events; returns them and the unfinished rest. */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n');
  const rest = blocks.pop() ?? '';
  const events: SseEvent[] = [];
  for (const block of blocks) {
    let event = 'message';
    const data: string[] = [];
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue; // comments are keep-alives
      if (line.startsWith('event:')) event = line.slice(6).trim();
      else if (line.startsWith('data:')) data.push(line.slice(5).trimStart());
    }
    if (data.length) {
      try {
        events.push({ event, data: JSON.parse(data.join('\n')) });
      } catch {
        events.push({ event, data: data.join('\n') });
      }
    }
  }
  return { events, rest };
}

async function errorFrom(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as Envelope<unknown>;
    if (body.error) {
      return {
        status: res.status,
        code: body.error.code,
        message: body.status.statusMessage,
        details: body.error.details ?? {},
      };
    }
  } catch {
    // not JSON
  }
  return { status: res.status, code: 'HTTP_ERROR', message: res.statusText, details: {} };
}

/**
 * POST a JSON body and read the `text/event-stream` answer (EventSource can't POST or send headers).
 * Retries once after refreshing the access token on 401. Throws an ApiError for non-2xx answers.
 */
export async function postStream(
  path: string,
  body: unknown,
  onEvent: (e: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const send = (token: string | null) =>
    fetch(`${getConfig().apiBaseUrl}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
      signal,
    });

  let res: Response;
  try {
    res = await send(currentAccessToken());
    if (res.status === 401) res = await send(await refreshAccessToken());
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    throw { status: 0, code: 'NETWORK_ERROR', message: 'Cannot reach the server', details: {} };
  }
  if (!res.ok || !res.body) throw await errorFrom(res);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSse(buffer);
    buffer = parsed.rest;
    parsed.events.forEach(onEvent);
  }
  parseSse(buffer + '\n\n').events.forEach(onEvent);
}

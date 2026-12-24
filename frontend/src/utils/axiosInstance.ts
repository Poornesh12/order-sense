import axios, { type AxiosError, type InternalAxiosRequestConfig } from 'axios';

import { getConfig, urls } from '../config/config';
import type { Envelope } from './api';

/**
 * Hooks the store registers at startup. Kept as callbacks so this module never imports the store
 * (avoids an import cycle between the store, slices and axios).
 */
interface AuthHooks {
  getToken: () => string | null;
  onRefreshed: (token: string) => void;
  onSessionExpired: () => void;
}

let hooks: AuthHooks = {
  getToken: () => null,
  onRefreshed: () => undefined,
  onSessionExpired: () => undefined,
};

export function registerAuthHooks(next: AuthHooks): void {
  hooks = next;
}

/** The current access token (for requests that can't go through axios, such as fetch streams). */
export function currentAccessToken(): string | null {
  return hooks.getToken();
}

const api = axios.create({ withCredentials: true, timeout: 30_000 });

api.interceptors.request.use((config) => {
  config.baseURL = getConfig().apiBaseUrl;
  const token = hooks.getToken();
  if (token && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

let refreshing: Promise<string> | null = null;

/** One refresh for any number of concurrent 401s (single flight). */
export function refreshAccessToken(): Promise<string> {
  if (!refreshing) {
    refreshing = axios
      .post<Envelope<{ access_token: string }>>(
        `${getConfig().apiBaseUrl}${urls.authRefresh()}`,
        null,
        { withCredentials: true },
      )
      .then((res) => {
        const token = res.data.result.access_token;
        hooks.onRefreshed(token);
        return token;
      })
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

const NO_RETRY = [urls.authLogin(), urls.authRefresh(), urls.authLogout()];

api.interceptors.response.use(
  (res) => res,
  async (error: AxiosError) => {
    const original = error.config as
      (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined;
    const skip = !original || original._retried || NO_RETRY.some((u) => original.url?.endsWith(u));
    if (error.response?.status !== 401 || skip) throw error;

    original._retried = true;
    let token: string;
    try {
      token = await refreshAccessToken();
    } catch {
      hooks.onSessionExpired();
      throw error;
    }
    original.headers.Authorization = `Bearer ${token}`;
    return api.request(original);
  },
);

export default api;

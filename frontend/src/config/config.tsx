export interface AppConfig {
  apiBaseUrl: string;
  environment: string;
}

let current: AppConfig | null = null;

/** Loads `/config.json` once at startup so one build works in every environment. */
export async function loadConfig(): Promise<AppConfig> {
  const res = await fetch('/config.json', { cache: 'no-store' });
  if (!res.ok) throw new Error(`Could not load /config.json (${res.status})`);
  current = (await res.json()) as AppConfig;
  return current;
}

export function setConfig(config: AppConfig): void {
  current = config;
}

export function getConfig(): AppConfig {
  if (!current) throw new Error('Config not loaded');
  return current;
}

/** API paths, relative to `apiBaseUrl` (axiosInstance adds the base). */
export const urls = {
  authLogin: () => '/auth/login',
  authRefresh: () => '/auth/refresh',
  authLogout: () => '/auth/logout',
  authMe: () => '/auth/me',
  authChangePassword: () => '/auth/change-password',
  routes: () => '/routes',
  adminUsers: () => '/admin/users',
  adminUser: (id: number) => `/admin/users/${id}`,
  adminUserRoutes: (id: number) => `/admin/users/${id}/routes`,
};

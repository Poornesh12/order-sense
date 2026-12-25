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
  locations: () => '/delivery-locations',
  location: (id: number) => `/delivery-locations/${id}`,
  locationMenu: (id: number) => `/delivery-locations/${id}/menu`,
  locationDates: (id: number) => `/delivery-locations/${id}/delivery-dates`,
  locationSuggestions: (id: number) => `/delivery-locations/${id}/suggestions`,
  orders: () => '/orders',
  order: (id: string) => `/orders/${id}`,
  orderLines: (id: string) => `/orders/${id}/lines`,
  orderTimeline: (id: string) => `/orders/${id}/timeline`,
  orderProposals: (id: string) => `/orders/${id}/proposals`,
  meAutopilot: () => '/me/autopilot',
  meMemories: () => '/me/memories',
  meMemory: (id: number | string) => `/me/memories/${id}`,
  meAccessTokens: () => `/me/access-tokens`,
  meAccessToken: (id: number | string) => `/me/access-tokens/${id}`,
  notifications: () => '/notifications',
  notificationRead: (id: number) => `/notifications/${id}/read`,
  notificationsReadAll: () => '/notifications/read-all',
  orderApplySuggestions: (id: string) => `/orders/${id}/apply-suggestions`,
  orderCopyFrom: (id: string) => `/orders/${id}/copy-from`,
  orderPlace: (id: string) => `/orders/${id}/place`,
  orderCancel: (id: string) => `/orders/${id}/cancel`,
  missingOrders: () => '/insights/missing-orders',
  alerts: () => '/alerts',
  alertResolve: (id: number) => `/alerts/${id}/resolve`,
  adminEvents: () => '/admin/events',
  adminEvent: (id: string) => `/admin/events/${id}`,
  adminEventRetry: (id: string) => `/admin/events/${id}/retry`,
  assistantStatus: () => '/assistant/status',
  conversations: () => '/assistant/conversations',
  conversation: (id: string) => `/assistant/conversations/${id}`,
  conversationMessages: (id: string) => `/assistant/conversations/${id}/messages`,
  conversationStream: (id: string) => `/assistant/conversations/${id}/messages/stream`,
  turnCancel: (id: string) => `/assistant/turns/${id}/cancel`,
  messageFeedback: (id: number) => `/assistant/messages/${id}/feedback`,
  adminTurns: () => '/admin/assistant/turns',
  adminTurn: (id: string) => `/admin/assistant/turns/${id}`,
  actionConfirm: (id: string) => `/assistant/actions/${id}/confirm`,
  actionReject: (id: string) => `/assistant/actions/${id}/reject`,
  knowledge: () => '/admin/knowledge',
  knowledgeDoc: (id: number) => `/admin/knowledge/${id}`,
  knowledgeReindex: () => '/admin/knowledge/reindex',
};

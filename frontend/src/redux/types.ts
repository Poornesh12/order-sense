export interface RouteRef {
  id: number;
  code: string;
  name: string;
}

export type RoleCode = 'orderer' | 'manager' | 'admin';

export interface Me {
  id: number;
  email: string;
  full_name: string;
  role: RoleCode;
  permissions: string[];
  routes: RouteRef[];
}

export interface AdminUser {
  id: number;
  email: string;
  full_name: string;
  role: RoleCode;
  is_active: boolean;
  routes: RouteRef[];
  last_login_at: string | null;
  created_at: string;
}

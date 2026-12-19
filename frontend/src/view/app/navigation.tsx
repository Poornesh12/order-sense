import DashboardOutlined from '@mui/icons-material/DashboardOutlined';
import PeopleAltOutlined from '@mui/icons-material/PeopleAltOutlined';
import type { ReactNode } from 'react';

export interface NavItem {
  label: string;
  path: string;
  icon: ReactNode;
  permission?: string;
  section: 'Workspace' | 'Admin';
}

export const NAV_ITEMS: NavItem[] = [
  { label: 'Dashboard', path: '/', icon: <DashboardOutlined />, section: 'Workspace' },
  {
    label: 'Users',
    path: '/admin/users',
    icon: <PeopleAltOutlined />,
    permission: 'admin:users',
    section: 'Admin',
  },
];

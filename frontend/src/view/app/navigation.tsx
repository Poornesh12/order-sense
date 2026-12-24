import AutoAwesomeOutlined from '@mui/icons-material/AutoAwesomeOutlined';
import DashboardOutlined from '@mui/icons-material/DashboardOutlined';
import AddCircleOutlineRounded from '@mui/icons-material/AddCircleOutlineRounded';
import HubOutlined from '@mui/icons-material/HubOutlined';
import MenuBookOutlined from '@mui/icons-material/MenuBookOutlined';
import PeopleAltOutlined from '@mui/icons-material/PeopleAltOutlined';
import ReceiptLongOutlined from '@mui/icons-material/ReceiptLongOutlined';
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
    label: 'New order',
    path: '/orders/new',
    icon: <AddCircleOutlineRounded />,
    permission: 'order:edit',
    section: 'Workspace',
  },
  {
    label: 'Orders',
    path: '/orders',
    icon: <ReceiptLongOutlined />,
    permission: 'order:view',
    section: 'Workspace',
  },
  {
    label: 'Users',
    path: '/admin/users',
    icon: <PeopleAltOutlined />,
    permission: 'admin:users',
    section: 'Admin',
  },
  {
    label: 'Events',
    path: '/admin/events',
    icon: <HubOutlined />,
    permission: 'admin:events',
    section: 'Admin',
  },
  {
    label: 'Knowledge base',
    path: '/admin/knowledge',
    icon: <MenuBookOutlined />,
    permission: 'admin:knowledge',
    section: 'Admin',
  },
  {
    label: 'Assistant turns',
    path: '/admin/assistant',
    icon: <AutoAwesomeOutlined />,
    permission: 'admin:assistant',
    section: 'Admin',
  },
];

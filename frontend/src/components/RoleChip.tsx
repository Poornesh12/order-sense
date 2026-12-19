import { Chip } from '@mui/material';

import type { RoleCode } from '../redux/types';

const ROLE_STYLE: Record<RoleCode, { label: string; color: 'secondary' | 'info' | 'default' }> = {
  admin: { label: 'Admin', color: 'secondary' },
  manager: { label: 'Manager', color: 'info' },
  orderer: { label: 'Orderer', color: 'default' },
};

export default function RoleChip({ role }: { role: RoleCode }) {
  const style = ROLE_STYLE[role];
  return <Chip size="small" label={style.label} color={style.color} variant="outlined" />;
}

import CloudDoneOutlined from '@mui/icons-material/CloudDoneOutlined';
import CloudOffOutlined from '@mui/icons-material/CloudOffOutlined';
import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined';
import { Chip } from '@mui/material';

import type { OrderStatus, PublishStatus } from '../redux/orderTypes';

const STATUS: Record<
  OrderStatus,
  { label: string; color: 'default' | 'success' | 'error' | 'warning' }
> = {
  DRAFT: { label: 'Draft', color: 'warning' },
  PLACED: { label: 'Placed', color: 'success' },
  CANCELLED: { label: 'Cancelled', color: 'default' },
};

export function StatusChip({ status }: { status: OrderStatus }) {
  const s = STATUS[status];
  return <Chip size="small" label={s.label} color={s.color} variant="outlined" />;
}

export function PublishChip({ status }: { status: PublishStatus }) {
  if (status === 'NOT_APPLICABLE') return null;
  if (status === 'PENDING')
    return (
      <Chip
        size="small"
        icon={<CloudUploadOutlined />}
        label="Sending"
        color="info"
        variant="outlined"
      />
    );
  if (status === 'PUBLISHED')
    return (
      <Chip
        size="small"
        icon={<CloudDoneOutlined />}
        label="Sent"
        color="success"
        variant="outlined"
      />
    );
  return <Chip size="small" icon={<CloudOffOutlined />} label="Send failed" color="error" />;
}

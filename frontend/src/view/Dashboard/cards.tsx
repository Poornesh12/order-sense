import AddRounded from '@mui/icons-material/AddRounded';
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded';
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded';
import TaskAltRounded from '@mui/icons-material/TaskAltRounded';
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  LinearProgress,
  ListItemButton,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { type ReactNode, useState } from 'react';
import { Link, useNavigate } from 'react-router';

import { PublishChip, StatusChip } from '../../components/OrderChips';
import { urls } from '../../config/config';
import { useCan } from '../../hooks/store';
import { useApi } from '../../hooks/useApi';
import { useNow } from '../../hooks/useNow';
import type { Alert, MissingOrder, OrderSummary } from '../../redux/orderTypes';
import type { PageResult } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatDate, formatMoney, timeLeft } from '../../utils/format';

function CardShell({
  title,
  subtitle,
  action,
  loading,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  action?: ReactNode;
  loading?: boolean;
  children: ReactNode;
}) {
  return (
    <Card sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ px: 3, pt: 2.5, pb: 1.5, display: 'flex', alignItems: 'flex-start', gap: 2 }}>
        <Box sx={{ flexGrow: 1 }}>
          <Typography variant="h6">{title}</Typography>
          {subtitle && (
            <Typography sx={{ color: 'text.secondary', fontSize: 13.5, mt: 0.25 }}>
              {subtitle}
            </Typography>
          )}
        </Box>
        {action}
      </Box>
      <Box sx={{ height: 2 }}>{loading && <LinearProgress />}</Box>
      <CardContent sx={{ pt: 1, flexGrow: 1 }}>{children}</CardContent>
    </Card>
  );
}

function Empty({ icon, text }: { icon: ReactNode; text: string }) {
  return (
    <Box sx={{ py: 4, textAlign: 'center', color: 'text.secondary' }}>
      <Box sx={{ fontSize: 36, color: 'success.main', mb: 1 }}>{icon}</Box>
      <Typography sx={{ fontSize: 14.5 }}>{text}</Typography>
    </Box>
  );
}

export function MissingOrdersCard() {
  const navigate = useNavigate();
  const can = useCan();
  const [picked, setPicked] = useState('');
  const now = useNow();
  const { data, loading, reload } = useApi<{ delivery_date: string | null; items: MissingOrder[] }>(
    urls.missingOrders(),
    picked ? { delivery_date: picked } : undefined,
  );
  const date = data?.delivery_date;

  const startOrder = async (m: MissingOrder) => {
    if (m.draft) return navigate(`/orders/${m.draft.id}/edit`);
    const res = await api.post(urls.orders(), {
      delivery_location_id: m.delivery_location.id,
      delivery_date: date,
    });
    navigate(`/orders/${res.data.result.id}/edit`);
    reload();
  };

  return (
    <CardShell
      title="Missing orders"
      subtitle={
        date ? `For delivery ${formatDate(date, { weekday: 'long' })}` : 'No upcoming deliveries'
      }
      loading={loading}
      action={
        <Stack direction="row" spacing={1} sx={{ alignItems: 'center' }}>
          {!!data?.items.length && (
            <Chip color="warning" label={`${data.items.length} to do`} size="small" />
          )}
          <TextField
            type="date"
            size="small"
            value={picked || date || ''}
            onChange={(e) => setPicked(e.target.value)}
            sx={{ width: 160 }}
            slotProps={{ htmlInput: { 'aria-label': 'Delivery date' } }}
          />
        </Stack>
      }
    >
      {data && data.items.length === 0 && (
        <Empty
          icon={<TaskAltRounded fontSize="inherit" />}
          text="Every location has an order. Nice."
        />
      )}
      <Stack spacing={1}>
        {data?.items.map((m) => {
          const urgent = m.seconds_left < 3 * 3600;
          return (
            <Box
              key={m.delivery_location.id}
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 2,
                p: 1.5,
                borderRadius: 2.5,
                border: 1,
                borderColor: 'divider',
              }}
            >
              <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                <Typography sx={{ fontWeight: 600, fontSize: 14.5 }} noWrap>
                  {m.delivery_location.name}
                </Typography>
                <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                  {m.route.code} · cutoff {formatCutoff(m.cutoff_at)} ·{' '}
                  <Box
                    component="span"
                    sx={{ color: urgent ? 'error.main' : 'inherit', fontWeight: 600 }}
                  >
                    {timeLeft(m.cutoff_at, now)}
                  </Box>
                </Typography>
              </Box>
              {can('order:edit') && (
                <Button
                  size="small"
                  variant={m.draft ? 'outlined' : 'contained'}
                  startIcon={m.draft ? undefined : <AddRounded />}
                  onClick={() => startOrder(m)}
                >
                  {m.draft ? `Continue ${m.draft.order_number}` : 'Start'}
                </Button>
              )}
            </Box>
          );
        })}
      </Stack>
    </CardShell>
  );
}

function OrderRow({ o }: { o: OrderSummary }) {
  return (
    <ListItemButton
      component={Link}
      to={o.status === 'DRAFT' && !o.cutoff_passed ? `/orders/${o.id}/edit` : `/orders/${o.id}`}
      sx={{ px: 1.5, py: 1.25, gap: 1.5 }}
    >
      <Box sx={{ flexGrow: 1, minWidth: 0 }}>
        <Typography sx={{ fontWeight: 600, fontSize: 14.5 }} noWrap>
          {o.delivery_location.name}
        </Typography>
        <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
          {o.order_number} · {formatDate(o.delivery_date)} · {formatMoney(o.total_amount)}
        </Typography>
      </Box>
      <Stack direction="row" spacing={0.75} sx={{ alignItems: 'center' }}>
        <PublishChip status={o.publish_status} />
        <StatusChip status={o.status} />
        <ChevronRightRounded sx={{ color: 'text.secondary' }} />
      </Stack>
    </ListItemButton>
  );
}

export function MyDraftsCard() {
  const { data, loading } = useApi<PageResult<OrderSummary>>(urls.orders(), {
    status: 'DRAFT',
    sort: 'delivery',
    page_size: 6,
  });
  const open = data?.items.filter((o) => !o.cutoff_passed) ?? [];
  return (
    <CardShell title="Open drafts" subtitle="Place them before cutoff" loading={loading}>
      {data && open.length === 0 && (
        <Empty icon={<TaskAltRounded fontSize="inherit" />} text="No drafts waiting." />
      )}
      {open.map((o) => (
        <OrderRow key={o.id} o={o} />
      ))}
    </CardShell>
  );
}

export function RecentOrdersCard() {
  const { data, loading } = useApi<PageResult<OrderSummary>>(urls.orders(), { page_size: 6 });
  return (
    <CardShell
      title="Recent orders"
      loading={loading}
      action={
        <Button component={Link} to="/orders" size="small" endIcon={<ChevronRightRounded />}>
          All orders
        </Button>
      }
    >
      {data?.items.map((o) => (
        <OrderRow key={o.id} o={o} />
      ))}
    </CardShell>
  );
}

export function AlertsCard() {
  const { data, reload } = useApi<PageResult<Alert>>(urls.alerts(), { page_size: 5 });
  if (!data || data.total === 0) return null;
  return (
    <Card sx={{ mb: 3, borderColor: 'error.main', bgcolor: 'rgba(209,69,59,0.04)' }}>
      <CardContent sx={{ p: 2.5 }}>
        <Stack spacing={1.5}>
          {data.items.map((a) => (
            <Box key={a.id} sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start' }}>
              <ErrorOutlineRounded color="error" />
              <Box sx={{ flexGrow: 1 }}>
                <Typography sx={{ fontWeight: 650 }}>{a.title}</Typography>
                <Typography sx={{ fontSize: 13.5, color: 'text.secondary' }}>
                  {a.message}
                </Typography>
              </Box>
              {a.entity_type === 'order' && (
                <Button size="small" component={Link} to={`/orders/${a.entity_id}`}>
                  View order
                </Button>
              )}
              <Button
                size="small"
                color="inherit"
                onClick={async () => {
                  await api.post(urls.alertResolve(a.id), { note: 'Resolved from dashboard' });
                  reload();
                }}
              >
                Resolve
              </Button>
            </Box>
          ))}
        </Stack>
      </CardContent>
    </Card>
  );
}

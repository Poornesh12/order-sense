import CancelOutlined from '@mui/icons-material/CancelOutlined';
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded';
import ScheduleRounded from '@mui/icons-material/ScheduleRounded';
import SendRounded from '@mui/icons-material/SendRounded';
import { Alert, Box, Button, Card, Chip, Divider, Stack, Typography } from '@mui/material';
import { useState } from 'react';
import { Link } from 'react-router';

import { useAppDispatch } from '../../hooks/store';
import { useNow } from '../../hooks/useNow';
import type { PendingAction } from '../../redux/assistantTypes';
import { decideAction } from '../../redux/reducer/assistantSlice';
import { formatCutoff, formatDate, formatMoney } from '../../utils/format';

const STATUS_TEXT: Record<PendingAction['status'], string> = {
  PENDING: '',
  CONFIRMED: 'Done',
  REJECTED: 'You rejected this',
  EXPIRED: 'Expired — ask the assistant to prepare it again',
  STALE: 'The order changed since this was prepared — not applied',
  FAILED: 'Could not be completed',
  PARTIAL: 'Some orders could not be placed',
};

export default function PendingActionCard({ action }: { action: PendingAction }) {
  const dispatch = useAppDispatch();
  const now = useNow(15_000);
  const [busy, setBusy] = useState<'confirm' | 'reject' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const s = action.summary;
  const place = action.action_type === 'PLACE_ORDER';
  const expired = action.status === 'PENDING' && new Date(action.expires_at).getTime() <= now;
  const status = expired ? 'EXPIRED' : action.status;
  const open = status === 'PENDING';

  const decide = async (decision: 'confirm' | 'reject') => {
    setBusy(decision);
    setError(null);
    const res = await dispatch(decideAction({ id: action.id, decision }));
    if (decideAction.rejected.match(res)) setError(res.payload?.message ?? 'Something went wrong');
    setBusy(null);
  };

  return (
    <Card
      sx={{
        borderColor: open ? (place ? 'primary.main' : 'error.main') : 'divider',
        borderWidth: open ? 2 : 1,
        boxShadow: 'none',
      }}
      data-testid="pending-action"
    >
      <Box sx={{ px: 2, pt: 1.75, pb: 1.25 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: 'center', mb: 0.75 }}>
          {place ? (
            <SendRounded fontSize="small" color="primary" />
          ) : (
            <CancelOutlined fontSize="small" color="error" />
          )}
          <Typography sx={{ fontWeight: 700, fontSize: 14.5, flexGrow: 1 }}>
            {place ? 'Place order?' : 'Cancel order?'}
          </Typography>
          <Chip
            size="small"
            label={s.order_number}
            component={Link}
            to={`/orders/${action.order_id}`}
            clickable
          />
        </Stack>
        <Typography sx={{ fontWeight: 600 }}>{s.location.name}</Typography>
        <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>
          Delivery {formatDate(s.delivery_date, { weekday: 'long' })} · cutoff{' '}
          {formatCutoff(s.cutoff_at)}
        </Typography>
        {s.reason && (
          <Typography sx={{ fontSize: 13, mt: 0.5 }}>
            Reason: <i>{s.reason}</i>
          </Typography>
        )}
      </Box>
      <Divider />
      <Box sx={{ px: 2, py: 1, maxHeight: 180, overflow: 'auto' }}>
        {s.lines.map((l) => (
          <Box key={l.sku} sx={{ display: 'flex', fontSize: 13.5, py: 0.25 }}>
            <Box sx={{ flexGrow: 1 }}>
              {l.name}{' '}
              <Box component="span" sx={{ color: 'text.secondary' }}>
                × {l.quantity}
              </Box>
            </Box>
            <Box sx={{ fontVariantNumeric: 'tabular-nums' }}>{formatMoney(l.line_amount)}</Box>
          </Box>
        ))}
      </Box>
      <Divider />
      <Box sx={{ px: 2, py: 1.25, display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography sx={{ fontWeight: 800, flexGrow: 1 }}>
          {formatMoney(s.total_amount)}{' '}
          <Box component="span" sx={{ fontWeight: 500, fontSize: 13, color: 'text.secondary' }}>
            · {s.total_quantity} items
          </Box>
        </Typography>
        {open ? (
          <>
            <Button
              size="small"
              color="inherit"
              onClick={() => decide('reject')}
              disabled={!!busy}
              loading={busy === 'reject'}
            >
              Reject
            </Button>
            <Button
              size="small"
              variant="contained"
              color={place ? 'primary' : 'error'}
              onClick={() => decide('confirm')}
              disabled={!!busy}
              loading={busy === 'confirm'}
            >
              Confirm
            </Button>
          </>
        ) : (
          <Chip
            size="small"
            icon={status === 'CONFIRMED' ? <CheckCircleRounded /> : <ScheduleRounded />}
            color={
              status === 'CONFIRMED' ? 'success' : status === 'REJECTED' ? 'default' : 'warning'
            }
            label={
              status === 'CONFIRMED'
                ? place
                  ? 'Placed'
                  : 'Cancelled'
                : status.charAt(0) + status.slice(1).toLowerCase()
            }
          />
        )}
      </Box>
      {(!open && status !== 'CONFIRMED') || error ? (
        <Alert
          severity={error || status === 'FAILED' ? 'error' : 'info'}
          sx={{ m: 1.5, mt: 0, py: 0 }}
        >
          {error ?? action.result?.message ?? STATUS_TEXT[status]}
        </Alert>
      ) : null}
    </Card>
  );
}

import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded';
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded';
import PlaylistAddCheckRounded from '@mui/icons-material/PlaylistAddCheckRounded';
import ReportProblemOutlined from '@mui/icons-material/ReportProblemOutlined';
import ScheduleRounded from '@mui/icons-material/ScheduleRounded';
import { Alert, Box, Button, Card, Chip, Divider, Stack, Tooltip, Typography } from '@mui/material';
import { useState } from 'react';
import { Link } from 'react-router';

import { useAppDispatch } from '../../hooks/store';
import { useNow } from '../../hooks/useNow';
import type { BatchItem, BatchSummary, PendingAction } from '../../redux/assistantTypes';
import { decideAction } from '../../redux/reducer/assistantSlice';
import { formatCutoff, formatDate, formatMoney } from '../../utils/format';

const DONE: Record<string, { label: string; color: 'success' | 'warning' | 'error' | 'default' }> =
  {
    CONFIRMED: { label: 'All placed', color: 'success' },
    PARTIAL: { label: 'Partly placed', color: 'warning' },
    FAILED: { label: 'None placed', color: 'error' },
    REJECTED: { label: 'Rejected', color: 'default' },
    EXPIRED: { label: 'Expired', color: 'warning' },
  };

function ItemResult({ item }: { item: BatchItem }) {
  if (!item.result) return null;
  if (item.result.status === 'CONFIRMED')
    return (
      <Chip size="small" color="success" variant="outlined" label="Placed" sx={{ height: 20 }} />
    );
  return (
    <Tooltip title={item.result.message ?? ''}>
      <Chip
        size="small"
        color={item.result.status === 'STALE' ? 'warning' : 'error'}
        variant="outlined"
        label={item.result.status === 'STALE' ? 'Changed — not placed' : 'Not placed'}
        sx={{ height: 20 }}
      />
    </Tooltip>
  );
}

/** One confirmation for several drafts (route batch / Autopilot). */
export default function BatchActionCard({ action }: { action: PendingAction }) {
  const dispatch = useAppDispatch();
  const now = useNow(15_000);
  const [busy, setBusy] = useState<'confirm' | 'reject' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const s = action.summary as unknown as BatchSummary;
  const items = action.items ?? [];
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
        borderColor: open ? 'primary.main' : 'divider',
        borderWidth: open ? 2 : 1,
        boxShadow: 'none',
      }}
      data-testid="batch-action"
    >
      <Box sx={{ px: 2, pt: 1.75, pb: 1.25 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: 'center', mb: 0.5 }}>
          <PlaylistAddCheckRounded fontSize="small" color="primary" />
          <Typography sx={{ fontWeight: 700, fontSize: 14.5, flexGrow: 1 }}>
            Place {s.count} {s.count === 1 ? 'order' : 'orders'}?
          </Typography>
          {action.created_by_trigger === 'autopilot' && (
            <Chip size="small" label="Autopilot" color="secondary" variant="outlined" />
          )}
        </Stack>
        <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>
          Delivery {s.delivery_dates.map((d) => formatDate(d, { weekday: 'long' })).join(', ')} ·
          first cutoff {formatCutoff(s.earliest_cutoff_at)}
        </Typography>
        {s.needs_attention > 0 && open && (
          <Alert
            severity="warning"
            icon={<ReportProblemOutlined fontSize="small" />}
            sx={{ mt: 1, py: 0 }}
          >
            {s.needs_attention === 1 ? '1 order needs' : `${s.needs_attention} orders need`} a look
            before you confirm.
          </Alert>
        )}
      </Box>
      <Divider />
      <Box sx={{ maxHeight: 260, overflow: 'auto' }}>
        {items.map((i) => (
          <Box
            key={i.order_number}
            data-testid="batch-item"
            sx={{
              px: 2,
              py: 0.9,
              borderBottom: 1,
              borderColor: 'divider',
              '&:last-child': { border: 0 },
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                <Typography sx={{ fontSize: 13.5, fontWeight: 600 }} noWrap>
                  {i.location.name}
                </Typography>
                <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                  <Box
                    component={Link}
                    to={`/orders/${i.order_id}`}
                    sx={{ color: 'inherit', textDecorationColor: 'inherit' }}
                  >
                    {i.order_number}
                  </Box>{' '}
                  · {i.line_count} lines
                </Typography>
              </Box>
              {i.review === 'needs_attention' && (
                <Tooltip title={i.notes.join(' ')}>
                  <ReportProblemOutlined
                    sx={{ fontSize: 18, color: 'warning.main' }}
                    aria-label={`Needs attention: ${i.notes.join(' ')}`}
                  />
                </Tooltip>
              )}
              {i.review === 'adjusted' && (
                <Tooltip title={i.notes.join(' ')}>
                  <Chip size="small" label="Adjusted" variant="outlined" sx={{ height: 20 }} />
                </Tooltip>
              )}
              <ItemResult item={i} />
              <Typography
                sx={{
                  fontSize: 13.5,
                  fontVariantNumeric: 'tabular-nums',
                  minWidth: 64,
                  textAlign: 'right',
                }}
              >
                {formatMoney(i.total_amount)}
              </Typography>
            </Box>
            {i.review === 'needs_attention' && i.notes.length > 0 && (
              <Typography sx={{ fontSize: 12, color: 'warning.dark', mt: 0.25 }}>
                {i.notes[0]}
              </Typography>
            )}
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
              onClick={() => decide('confirm')}
              disabled={!!busy}
              loading={busy === 'confirm'}
            >
              Confirm all
            </Button>
          </>
        ) : (
          <Chip
            size="small"
            icon={
              status === 'CONFIRMED' ? (
                <CheckCircleRounded />
              ) : status === 'FAILED' ? (
                <ErrorOutlineRounded />
              ) : (
                <ScheduleRounded />
              )
            }
            color={DONE[status]?.color ?? 'default'}
            label={
              status === 'PARTIAL' && action.result
                ? `Placed ${action.result.placed} of ${s.count}`
                : (DONE[status]?.label ?? status)
            }
          />
        )}
      </Box>
      {error && (
        <Alert severity="error" sx={{ m: 1.5, mt: 0, py: 0 }}>
          {error}
        </Alert>
      )}
    </Card>
  );
}

import CancelOutlined from '@mui/icons-material/CancelOutlined';
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded';
import EditOutlined from '@mui/icons-material/EditOutlined';
import SendRounded from '@mui/icons-material/SendRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';

import OrderLinesTable from '../../components/OrderLinesTable';
import { PublishChip, StatusChip } from '../../components/OrderChips';
import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import type { Order, TimelineItem } from '../../redux/orderTypes';
import { toApiError, type Envelope } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatDate, formatDateTime, formatMoney } from '../../utils/format';

const SOURCE_LABEL: Record<string, string> = {
  ui: 'Web app',
  assistant: 'Assistant',
  system: 'System',
};
const POLL_MS = 3000;
const POLL_LIMIT_MS = 120_000;

function Info({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <Box>
      <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>{label}</Typography>
      <Typography component="div" sx={{ fontWeight: 600, fontSize: 14.5 }}>
        {value}
      </Typography>
    </Box>
  );
}

export default function OrderDetail() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const justPlaced = (location.state as { justPlaced?: boolean } | null)?.justPlaced;
  const order = useApi<Order>(urls.order(id));
  const timeline = useApi<TimelineItem[]>(urls.orderTimeline(id));
  const [cancelOpen, setCancelOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const o = order.data;

  // Poll while the event is being sent (stop after two minutes).
  const pending = o?.publish_status === 'PENDING';
  const { reload: reloadOrder } = order;
  const { reload: reloadTimeline } = timeline;
  useEffect(() => {
    if (!pending) return;
    const started = Date.now();
    const t = setInterval(() => {
      if (Date.now() - started > POLL_LIMIT_MS) return clearInterval(t);
      reloadOrder();
      reloadTimeline();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [pending, reloadOrder, reloadTimeline]);

  if (order.error)
    return (
      <Alert severity="error">
        {order.error.status === 404 ? 'Order not found.' : order.error.message}
      </Alert>
    );
  if (!o) return <LinearProgress sx={{ mt: 4 }} />;

  const cancel = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.post<Envelope<Order>>(urls.orderCancel(id), {
        version: o.version,
        reason,
      });
      order.setData(res.data.result);
      timeline.reload();
      setCancelOpen(false);
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.delete(urls.order(id), { params: { version: o.version } });
      navigate('/orders', { replace: true });
    } catch (err) {
      setError(toApiError(err).message);
      setDeleteOpen(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'flex-end', mb: 3 }}>
        <Box sx={{ flexGrow: 1 }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: 'center', mb: 0.5 }}>
            <Typography variant="overline" sx={{ color: 'text.secondary' }}>
              {o.order_number}
            </Typography>
            <StatusChip status={o.status} />
            <PublishChip status={o.publish_status} />
          </Stack>
          <Typography variant="h4" component="h1">
            {o.delivery_location.name}
          </Typography>
          <Typography sx={{ color: 'text.secondary', mt: 0.5 }}>
            Delivery {formatDate(o.delivery_date, { weekday: 'long', month: 'long' })} ·{' '}
            {o.route.code} · {o.account.name}
          </Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          {o.allowed_actions.can_delete && (
            <Button
              color="error"
              startIcon={<DeleteOutlineRounded />}
              onClick={() => setDeleteOpen(true)}
            >
              Delete draft
            </Button>
          )}
          {o.allowed_actions.can_edit && (
            <Button
              variant="outlined"
              startIcon={<EditOutlined />}
              component={Link}
              to={`/orders/${id}/edit`}
            >
              Edit
            </Button>
          )}
          {o.allowed_actions.can_place && (
            <Button
              variant="contained"
              endIcon={<SendRounded />}
              component={Link}
              to={`/orders/${id}/review`}
            >
              Review & place
            </Button>
          )}
          {o.allowed_actions.can_cancel && (
            <Button
              color="error"
              variant="outlined"
              startIcon={<CancelOutlined />}
              onClick={() => setCancelOpen(true)}
            >
              Cancel order
            </Button>
          )}
        </Stack>
      </Box>

      {justPlaced && o.status === 'PLACED' && (
        <Alert severity="success" sx={{ mb: 2 }}>
          Order placed.{' '}
          {o.publish_status === 'PUBLISHED'
            ? 'It has been sent to production and logistics.'
            : 'Sending it to production and logistics…'}
        </Alert>
      )}
      {o.publish_status === 'FAILED' && (
        <Alert severity="error" sx={{ mb: 2 }}>
          This order is placed but could not be sent yet. An admin has been alerted and can retry
          it.
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      <Box
        sx={{
          display: 'grid',
          gap: 3,
          gridTemplateColumns: { xs: '1fr', lg: '1fr 340px' },
          alignItems: 'start',
        }}
      >
        <Stack spacing={3}>
          <Card>
            <CardContent
              sx={{
                p: 3,
                display: 'grid',
                gap: 2.5,
                gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, 1fr)' },
              }}
            >
              <Info label="Total" value={formatMoney(o.total_amount)} />
              <Info label="Items" value={o.total_quantity} />
              <Info label="Cutoff" value={formatCutoff(o.cutoff_at)} />
              <Info
                label="Created by"
                value={`${o.created_by} · ${SOURCE_LABEL[o.created_source] ?? o.created_source}`}
              />
              {o.placed_by && (
                <Info
                  label="Placed by"
                  value={`${o.placed_by} · ${o.placed_at ? formatDateTime(o.placed_at) : ''}`}
                />
              )}
              {o.cancel_reason && (
                <Info label="Cancelled" value={`${o.cancelled_by}: “${o.cancel_reason}”`} />
              )}
              {o.notes && <Info label="Notes" value={o.notes} />}
            </CardContent>
          </Card>
          <Card>
            {o.lines.length ? (
              <OrderLinesTable order={o} />
            ) : (
              <CardContent>No lines yet.</CardContent>
            )}
          </Card>
        </Stack>

        <Card>
          <CardContent sx={{ p: 3 }}>
            <Typography variant="h6" sx={{ mb: 2 }}>
              Timeline
            </Typography>
            <Box sx={{ position: 'relative', pl: 3 }}>
              <Box
                sx={{
                  position: 'absolute',
                  left: 7,
                  top: 6,
                  bottom: 6,
                  width: 2,
                  bgcolor: 'divider',
                }}
              />
              {timeline.data?.map((t, i) => (
                <Box key={i} sx={{ position: 'relative', pb: 2.25 }}>
                  <Box
                    sx={{
                      position: 'absolute',
                      left: -22,
                      top: 4,
                      width: 12,
                      height: 12,
                      borderRadius: '50%',
                      border: 2,
                      borderColor: 'background.paper',
                      bgcolor:
                        t.kind === 'event.failed' || t.kind === 'order.cancelled'
                          ? 'error.main'
                          : t.kind === 'event.published' || t.kind === 'order.placed'
                            ? 'success.main'
                            : 'secondary.main',
                    }}
                  />
                  <Typography component="div" sx={{ fontWeight: 600, fontSize: 14 }}>
                    {t.label}
                    {t.details?.trigger === 'autopilot' && (
                      <Chip
                        size="small"
                        label="Autopilot"
                        color="secondary"
                        variant="outlined"
                        sx={{ ml: 1, height: 20, fontSize: 11.5 }}
                      />
                    )}
                  </Typography>
                  <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                    {formatDateTime(t.at)}
                    {t.user && ` · ${t.user}`}
                    {t.source !== 'system' && ` · ${SOURCE_LABEL[t.source] ?? t.source}`}
                  </Typography>
                </Box>
              ))}
            </Box>
          </CardContent>
        </Card>
      </Box>

      <Dialog
        open={cancelOpen}
        onClose={() => !busy && setCancelOpen(false)}
        maxWidth="xs"
        fullWidth
      >
        <DialogTitle>Cancel {o.order_number}?</DialogTitle>
        <DialogContent>
          <Typography sx={{ mb: 2 }}>
            Production and logistics will be told the order is cancelled. You can place a new order
            for this date before the cutoff.
          </Typography>
          <TextField
            label="Reason"
            value={reason}
            onChange={(e) => setReason(e.target.value.slice(0, 200))}
            autoFocus
            helperText="3–200 characters"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCancelOpen(false)} color="inherit" disabled={busy}>
            Keep order
          </Button>
          <Button
            color="error"
            variant="contained"
            onClick={cancel}
            loading={busy}
            disabled={reason.trim().length < 3}
          >
            Cancel order
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={deleteOpen}
        onClose={() => !busy && setDeleteOpen(false)}
        maxWidth="xs"
        fullWidth
      >
        <DialogTitle>Delete this draft?</DialogTitle>
        <DialogContent>
          <Typography>The draft and its lines will be removed. This can’t be undone.</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteOpen(false)} color="inherit" disabled={busy}>
            Keep draft
          </Button>
          <Button color="error" variant="contained" onClick={remove} loading={busy}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

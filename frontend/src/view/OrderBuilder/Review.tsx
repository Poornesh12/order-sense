import ArrowBackRounded from '@mui/icons-material/ArrowBackRounded';
import SendRounded from '@mui/icons-material/SendRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router';

import OrderLinesTable from '../../components/OrderLinesTable';
import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import { useNow } from '../../hooks/useNow';
import type { Order } from '../../redux/orderTypes';
import { toApiError, type Envelope } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatDate, formatMoney, timeLeft } from '../../utils/format';

export default function Review() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const now = useNow();
  const { data: order, setData } = useApi<Order>(urls.order(id));
  const [confirm, setConfirm] = useState(false);
  const [placing, setPlacing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<string | null>(null);

  if (!order) return <LinearProgress sx={{ mt: 4 }} />;
  if (order.status !== 'DRAFT') return <Navigate to={`/orders/${id}`} replace />;
  const notesValue = notes ?? order.notes ?? '';

  const place = async () => {
    setPlacing(true);
    setError(null);
    try {
      let version = order.version;
      if (notesValue !== (order.notes ?? '')) {
        const res = await api.patch<Envelope<Order>>(urls.order(id), {
          version,
          notes: notesValue,
        });
        version = res.data.result.version;
        setData(res.data.result);
      }
      const res = await api.post<Envelope<{ order: Order; repriced_lines: unknown[] }>>(
        urls.orderPlace(id),
        {
          version,
        },
      );
      navigate(`/orders/${id}`, {
        state: { justPlaced: true, repriced: res.data.result.repriced_lines },
      });
    } catch (err) {
      const e = toApiError(err);
      setError(
        e.code === 'VERSION_CONFLICT'
          ? 'This order changed elsewhere (maybe by the assistant). Go back to the editor to see the latest version.'
          : e.message,
      );
      setConfirm(false);
    } finally {
      setPlacing(false);
    }
  };

  return (
    <Box sx={{ maxWidth: 960 }}>
      <PageHeader
        overline={`Review · ${order.order_number}`}
        title={order.delivery_location.name}
        subtitle={`Delivery ${formatDate(order.delivery_date, { weekday: 'long', month: 'long' })}`}
        actions={
          <Button
            component={Link}
            to={`/orders/${id}/edit`}
            startIcon={<ArrowBackRounded />}
            color="inherit"
          >
            Back to editing
          </Button>
        }
      />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {order.cutoff_passed && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          The cutoff for this delivery has passed. It can no longer be placed.
        </Alert>
      )}
      <Box
        sx={{
          display: 'grid',
          gap: 3,
          gridTemplateColumns: { xs: '1fr', lg: '1fr 300px' },
          alignItems: 'start',
        }}
      >
        <Card>
          <OrderLinesTable order={order} />
        </Card>
        <Stack spacing={2}>
          <Card>
            <CardContent sx={{ p: 2.5 }}>
              <Typography variant="overline" sx={{ color: 'text.secondary' }}>
                Total
              </Typography>
              <Typography sx={{ fontSize: 30, fontWeight: 800, letterSpacing: '-0.02em' }}>
                {formatMoney(order.total_amount)}
              </Typography>
              <Typography sx={{ color: 'text.secondary', fontSize: 14 }}>
                {order.total_quantity} items · {order.lines.length} products
              </Typography>
              <Box sx={{ my: 2, p: 1.5, borderRadius: 2, bgcolor: 'action.hover' }}>
                <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>Cutoff</Typography>
                <Typography sx={{ fontWeight: 650 }}>{formatCutoff(order.cutoff_at)}</Typography>
                <Typography sx={{ fontSize: 13, fontWeight: 600, color: 'warning.main' }}>
                  {timeLeft(order.cutoff_at, now)}
                </Typography>
              </Box>
              <TextField
                label="Notes for the commissary"
                multiline
                minRows={2}
                value={notesValue}
                onChange={(e) => setNotes(e.target.value.slice(0, 500))}
                helperText={`${notesValue.length}/500`}
              />
              <Button
                fullWidth
                size="large"
                variant="contained"
                sx={{ mt: 2 }}
                endIcon={<SendRounded />}
                disabled={!order.allowed_actions.can_place}
                onClick={() => setConfirm(true)}
              >
                Place order
              </Button>
            </CardContent>
          </Card>
        </Stack>
      </Box>

      <Dialog open={confirm} onClose={() => !placing && setConfirm(false)} maxWidth="xs" fullWidth>
        <DialogTitle>Place this order?</DialogTitle>
        <DialogContent>
          <Typography>
            {order.total_quantity} items for {order.delivery_location.name}, delivered{' '}
            {formatDate(order.delivery_date, { weekday: 'long' })}, totalling{' '}
            <b>{formatMoney(order.total_amount)}</b>. It will be sent to production and logistics.
            You can cancel it until the cutoff.
          </Typography>
        </DialogContent>
        {placing && <LinearProgress />}
        <DialogActions>
          <Button onClick={() => setConfirm(false)} color="inherit" disabled={placing}>
            Not yet
          </Button>
          <Button variant="contained" onClick={place} loading={placing}>
            Place order
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

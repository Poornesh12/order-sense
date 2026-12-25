import ArrowForwardRounded from '@mui/icons-material/ArrowForwardRounded';
import AutoAwesomeOutlined from '@mui/icons-material/AutoAwesomeOutlined';
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded';
import SaveOutlined from '@mui/icons-material/SaveOutlined';
import ScheduleRounded from '@mui/icons-material/ScheduleRounded';
import SearchRounded from '@mui/icons-material/SearchRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  InputAdornment,
  LinearProgress,
  List,
  ListItemButton,
  ListItemText,
  Snackbar,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { useEffect, useMemo, useState } from 'react';
import { Navigate, useBlocker, useNavigate, useParams } from 'react-router';

import { StatusChip } from '../../components/OrderChips';
import { urls } from '../../config/config';
import { useAppSelector } from '../../hooks/store';
import { useApi } from '../../hooks/useApi';
import { useNow } from '../../hooks/useNow';
import type { Menu, MenuItem, Order, OrderSummary, SuggestionItem } from '../../redux/orderTypes';
import { toApiError, type ApiError, type Envelope, type PageResult } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatDate, formatMoney, timeLeft } from '../../utils/format';
import QtyInput from './QtyInput';
import ProposalBanner from './ProposalBanner';

type Quantities = Record<number, string>;

function problemFor(item: MenuItem, raw: string): string | null {
  if (raw === '' || raw === '0') return null;
  const q = Number(raw);
  if (!Number.isInteger(q) || q < 0) return 'Whole numbers only';
  if (item.min_qty !== null && q < item.min_qty) return `Min ${item.min_qty}`;
  if (item.max_qty !== null && q > item.max_qty) return `Max ${item.max_qty}`;
  return null;
}

function describeError(err: ApiError): string {
  if (err.code === 'INVALID_QUANTITY') {
    const lines = (err.details.lines ?? []) as { sku: string; problem: string }[];
    return `Check quantities: ${lines.map((l) => `${l.sku} (${l.problem})`).join(', ')}`;
  }
  if (err.code === 'PRODUCT_NOT_ON_MENU') {
    return `No longer on the menu: ${((err.details.skus ?? []) as string[]).join(', ')}`;
  }
  return err.message;
}

export default function OrderEditorPage() {
  const { id = '' } = useParams();
  const order = useApi<Order>(urls.order(id));
  const locationId = order.data?.delivery_location.id;
  const menu = useApi<Menu>(locationId ? urls.locationMenu(locationId) : null);
  const suggestions = useApi<{ items: SuggestionItem[] }>(
    locationId ? urls.locationSuggestions(locationId) : null,
    order.data ? { delivery_date: order.data.delivery_date } : undefined,
  );

  if (order.error?.status === 404) return <Navigate to="/orders" replace />;
  if (order.data && !order.data.allowed_actions.can_edit) {
    return <Navigate to={`/orders/${id}`} replace />;
  }
  if (!order.data || !menu.data || !suggestions.data) {
    return <LinearProgress sx={{ mt: 4 }} />;
  }
  return (
    <Editor
      key={`${order.data.id}:${order.data.version}`}
      order={order.data}
      menu={menu.data}
      suggestions={suggestions.data.items}
      onSaved={(o) => order.setData(o)}
      onReload={order.reload}
    />
  );
}

interface EditorProps {
  order: Order;
  menu: Menu;
  suggestions: SuggestionItem[];
  onSaved: (o: Order) => void;
  onReload: () => void;
}

function Editor({ order, menu, suggestions, onSaved, onReload }: EditorProps) {
  const navigate = useNavigate();
  const initial = useMemo(
    () =>
      Object.fromEntries(order.lines.map((l) => [l.product_id, String(l.quantity)])) as Quantities,
    [order],
  );
  const [qty, setQty] = useState<Quantities>(initial);
  const now = useNow();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [copyOpen, setCopyOpen] = useState(false);
  const [confirmSuggest, setConfirmSuggest] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  // When the assistant changes this draft: reload silently if there are no local edits, otherwise ask.
  const assistantChangedAt = useAppSelector((st) => st.assistant.changedOrders[order.order_number]);
  const [mountedAt] = useState(() => Date.now());
  const changedElsewhere = assistantChangedAt !== undefined && assistantChangedAt > mountedAt;

  const suggestionBy = useMemo(
    () => new Map(suggestions.map((s) => [s.product_id, s])),
    [suggestions],
  );
  const dirty = menu.items.some(
    (i) => (Number(qty[i.product_id]) || 0) !== (Number(initial[i.product_id]) || 0),
  );
  useEffect(() => {
    if (changedElsewhere && !dirty) onReload();
  }, [changedElsewhere, dirty, onReload]);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty && currentLocation.pathname !== nextLocation.pathname,
  );

  const rows = menu.items.filter((i) => {
    if (category && i.category !== category) return false;
    if (!query) return true;
    const q = query.toLowerCase();
    return (
      i.name.toLowerCase().includes(q) ||
      i.sku.toLowerCase().includes(q) ||
      i.description.toLowerCase().includes(q)
    );
  });
  const problems = menu.items.map((i) => problemFor(i, qty[i.product_id] ?? '')).filter(Boolean);
  const totals = menu.items.reduce(
    (acc, i) => {
      const q = Number(qty[i.product_id]) || 0;
      if (q > 0) {
        acc.lines += 1;
        acc.qty += q;
        acc.amount += q * Number(i.unit_price);
      }
      return acc;
    },
    { lines: 0, qty: 0, amount: 0 },
  );

  const handle = (err: unknown) => {
    const apiErr = toApiError(err);
    if (apiErr.code === 'VERSION_CONFLICT') setConflict(true);
    else setError(describeError(apiErr));
  };

  const save = async (): Promise<Order | null> => {
    setSaving(true);
    setError(null);
    try {
      const lines = Object.entries(qty)
        .filter(([, v]) => Number(v) > 0)
        .map(([pid, v]) => ({ product_id: Number(pid), quantity: Number(v) }));
      const res = await api.put<Envelope<Order>>(urls.orderLines(order.id), {
        version: order.version,
        lines,
      });
      return res.data.result;
    } catch (err) {
      handle(err);
      return null;
    } finally {
      setSaving(false);
    }
  };

  const saveAndStay = async () => {
    const saved = await save();
    if (saved) {
      onSaved(saved);
    }
  };

  const review = async () => {
    if (!dirty) return navigate(`/orders/${order.id}/review`);
    const saved = await save();
    if (saved) {
      onSaved(saved);
      navigate(`/orders/${order.id}/review`);
    }
  };

  const applySuggestions = async () => {
    setConfirmSuggest(false);
    setSaving(true);
    try {
      const res = await api.post<Envelope<Order>>(urls.orderApplySuggestions(order.id), {
        version: order.version,
      });
      onSaved(res.data.result);
    } catch (err) {
      handle(err);
    } finally {
      setSaving(false);
    }
  };

  const copyFrom = async (source: OrderSummary) => {
    setCopyOpen(false);
    setSaving(true);
    try {
      const res = await api.post<
        Envelope<{
          order: Order;
          skipped: { name: string }[];
          adjusted: { name: string; from: number; to: number }[];
        }>
      >(urls.orderCopyFrom(order.id), { version: order.version, source_order_id: source.id });
      const { skipped, adjusted } = res.data.result;
      const notes = [
        skipped.length
          ? `${skipped.length} skipped (${skipped.map((s) => s.name).join(', ')})`
          : '',
        adjusted.length ? `${adjusted.length} adjusted to current limits` : '',
      ].filter(Boolean);
      setToast(`Copied ${source.order_number}${notes.length ? ` — ${notes.join('; ')}` : ''}`);
      onSaved(res.data.result.order);
    } catch (err) {
      handle(err);
    } finally {
      setSaving(false);
    }
  };

  const urgent = new Date(order.cutoff_at).getTime() - now < 3 * 3600 * 1000;

  return (
    <Box sx={{ pb: 12 }}>
      <Card sx={{ mb: 2.5 }}>
        <Box
          sx={{
            p: { xs: 2.5, sm: 3 },
            display: 'flex',
            flexWrap: 'wrap',
            gap: 2,
            alignItems: 'center',
          }}
        >
          <Box sx={{ flexGrow: 1, minWidth: 240 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5 }}>
              <Typography variant="overline" sx={{ color: 'text.secondary' }}>
                {order.order_number}
              </Typography>
              <StatusChip status={order.status} />
            </Box>
            <Typography variant="h5" component="h1">
              {order.delivery_location.name}
            </Typography>
            <Typography sx={{ color: 'text.secondary', mt: 0.5 }}>
              Delivery {formatDate(order.delivery_date, { weekday: 'long', month: 'long' })} ·{' '}
              {order.route.code}
            </Typography>
          </Box>
          <Chip
            icon={<ScheduleRounded />}
            label={`${timeLeft(order.cutoff_at, now)} · cutoff ${formatCutoff(order.cutoff_at)}`}
            color={urgent ? 'error' : 'default'}
            variant="outlined"
          />
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            <Button
              variant="outlined"
              startIcon={<AutoAwesomeOutlined />}
              onClick={() => (dirty ? setConfirmSuggest(true) : applySuggestions())}
              disabled={saving}
            >
              Apply suggestions
            </Button>
            <Button
              variant="outlined"
              startIcon={<ContentCopyRounded />}
              onClick={() => setCopyOpen(true)}
              disabled={saving || dirty}
            >
              Copy previous
            </Button>
          </Box>
        </Box>
        {saving && <LinearProgress />}
      </Card>

      {changedElsewhere && dirty && (
        <Alert
          severity="info"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" onClick={onReload}>
              Reload
            </Button>
          }
        >
          The assistant changed this order — reload? Your unsaved edits here will be discarded.
        </Alert>
      )}
      <ProposalBanner orderId={order.id} dirty={dirty} onApplied={onReload} />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}

      <Card>
        <Box
          sx={{
            p: 2,
            display: 'flex',
            gap: 1.5,
            flexWrap: 'wrap',
            alignItems: 'center',
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <TextField
            size="small"
            placeholder="Search products"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            sx={{ maxWidth: 280 }}
            slotProps={{
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchRounded fontSize="small" />
                  </InputAdornment>
                ),
              },
              htmlInput: { 'aria-label': 'Search products' },
            }}
          />
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            <Chip
              label="All"
              onClick={() => setCategory(null)}
              color={category === null ? 'secondary' : 'default'}
            />
            {menu.categories.map((c) => (
              <Chip
                key={c}
                label={c}
                onClick={() => setCategory(c)}
                color={category === c ? 'secondary' : 'default'}
              />
            ))}
          </Box>
        </Box>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ pl: 3 }}>Product</TableCell>
                <TableCell align="right">Price</TableCell>
                <TableCell align="center">Suggested</TableCell>
                <TableCell align="center">Quantity</TableCell>
                <TableCell align="right" sx={{ pr: 3 }}>
                  Total
                </TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((item) => {
                const raw = qty[item.product_id] ?? '';
                const problem = problemFor(item, raw);
                const sug = suggestionBy.get(item.product_id);
                const q = Number(raw) || 0;
                return (
                  <TableRow
                    key={item.product_id}
                    hover
                    sx={{ opacity: item.is_available ? 1 : 0.5 }}
                  >
                    <TableCell sx={{ pl: 3, py: 1.25 }}>
                      <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>{item.name}</Typography>
                      <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                        {item.sku} · {item.category}
                        {item.allergens.length > 0 && ` · contains ${item.allergens.join(', ')}`}
                      </Typography>
                    </TableCell>
                    <TableCell align="right" sx={{ fontVariantNumeric: 'tabular-nums' }}>
                      {formatMoney(item.unit_price)}
                    </TableCell>
                    <TableCell align="center">
                      {sug && sug.quantity > 0 ? (
                        <Tooltip
                          title={
                            sug.basis === 'history'
                              ? `Average of the last ${sug.history.length} same-weekday orders: ${sug.history.join(', ')}`
                              : 'Par level for this location'
                          }
                        >
                          <Chip
                            size="small"
                            label={sug.quantity}
                            variant={q === sug.quantity ? 'filled' : 'outlined'}
                            onClick={
                              item.is_available
                                ? () => setQty({ ...qty, [item.product_id]: String(sug.quantity) })
                                : undefined
                            }
                            sx={{ minWidth: 40, cursor: 'pointer' }}
                          />
                        </Tooltip>
                      ) : (
                        <Typography sx={{ color: 'text.disabled' }}>—</Typography>
                      )}
                    </TableCell>
                    <TableCell align="center">
                      {item.is_available ? (
                        <Box>
                          <QtyInput
                            label={item.name}
                            value={raw}
                            error={!!problem}
                            onChange={(v) => setQty({ ...qty, [item.product_id]: v })}
                          />
                          <Typography
                            sx={{
                              fontSize: 11,
                              color: problem ? 'error.main' : 'text.disabled',
                              mt: 0.25,
                            }}
                          >
                            {problem ??
                              (item.min_qty || item.max_qty
                                ? `${item.min_qty ?? 0}–${item.max_qty ?? '∞'}`
                                : ' ')}
                          </Typography>
                        </Box>
                      ) : (
                        <Chip size="small" label="Unavailable" />
                      )}
                    </TableCell>
                    <TableCell
                      align="right"
                      sx={{
                        pr: 3,
                        fontWeight: q > 0 ? 650 : 400,
                        fontVariantNumeric: 'tabular-nums',
                      }}
                    >
                      {q > 0 ? formatMoney(q * Number(item.unit_price)) : '—'}
                    </TableCell>
                  </TableRow>
                );
              })}
              {rows.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={5}
                    sx={{ py: 6, textAlign: 'center', color: 'text.secondary' }}
                  >
                    No products match.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      </Card>

      <Box
        sx={{
          position: 'fixed',
          bottom: 16,
          left: { xs: 16, md: 252 + 40 },
          right: { xs: 16, md: 40 },
          zIndex: 10,
        }}
      >
        <Card sx={{ maxWidth: 1320, mx: 'auto', boxShadow: '0 12px 40px rgba(15,36,48,0.18)' }}>
          <Box
            sx={{
              px: 3,
              py: 1.75,
              display: 'flex',
              alignItems: 'center',
              gap: 3,
              flexWrap: 'wrap',
            }}
          >
            <Box>
              <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>Lines</Typography>
              <Typography sx={{ fontWeight: 700 }}>{totals.lines}</Typography>
            </Box>
            <Box>
              <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>Items</Typography>
              <Typography sx={{ fontWeight: 700 }}>{totals.qty}</Typography>
            </Box>
            <Box>
              <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>Total</Typography>
              <Typography sx={{ fontWeight: 800, fontSize: 18 }}>
                {formatMoney(totals.amount)}
              </Typography>
            </Box>
            <Box sx={{ flexGrow: 1 }} />
            {dirty && <Chip size="small" color="warning" label="Unsaved changes" />}
            <Button
              variant="outlined"
              startIcon={<SaveOutlined />}
              onClick={saveAndStay}
              disabled={!dirty || saving || problems.length > 0}
            >
              Save draft
            </Button>
            <Button
              variant="contained"
              endIcon={<ArrowForwardRounded />}
              onClick={review}
              disabled={saving || problems.length > 0 || totals.lines === 0}
            >
              Review
            </Button>
          </Box>
        </Card>
      </Box>

      <CopyDialog
        open={copyOpen}
        order={order}
        onClose={() => setCopyOpen(false)}
        onPick={copyFrom}
      />

      <Dialog open={conflict}>
        <DialogTitle>This order changed elsewhere</DialogTitle>
        <DialogContent>
          <Typography>
            Someone else — possibly the assistant — saved a newer version of this order. Reload to
            see the latest version. Your unsaved edits here will be discarded.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button
            variant="contained"
            onClick={() => {
              setConflict(false);
              onReload();
            }}
          >
            Reload order
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={confirmSuggest} onClose={() => setConfirmSuggest(false)}>
        <DialogTitle>Replace your changes with suggestions?</DialogTitle>
        <DialogContent>
          <Typography>Your unsaved edits will be replaced by the suggested quantities.</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmSuggest(false)} color="inherit">
            Keep editing
          </Button>
          <Button variant="contained" onClick={applySuggestions}>
            Apply suggestions
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={blocker.state === 'blocked'}>
        <DialogTitle>Leave without saving?</DialogTitle>
        <DialogContent>
          <Typography>You have unsaved changes to this draft.</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => blocker.reset?.()} color="inherit">
            Stay
          </Button>
          <Button color="error" onClick={() => blocker.proceed?.()}>
            Discard changes
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar
        open={!!toast}
        autoHideDuration={5000}
        onClose={() => setToast(null)}
        message={toast}
      />
    </Box>
  );
}

function CopyDialog({
  open,
  order,
  onClose,
  onPick,
}: {
  open: boolean;
  order: Order;
  onClose: () => void;
  onPick: (o: OrderSummary) => void;
}) {
  const { data, loading } = useApi<PageResult<OrderSummary>>(open ? urls.orders() : null, {
    delivery_location_id: order.delivery_location.id,
    status: 'PLACED',
    page_size: 8,
  });
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="xs">
      <DialogTitle>Copy a previous order</DialogTitle>
      {loading && <LinearProgress />}
      <List sx={{ px: 1, pb: 2 }}>
        {data?.items.map((o) => (
          <ListItemButton key={o.id} onClick={() => onPick(o)}>
            <ListItemText
              primary={formatDate(o.delivery_date, { weekday: 'long' })}
              secondary={`${o.order_number} · ${o.total_quantity} items · ${formatMoney(o.total_amount)}`}
            />
          </ListItemButton>
        ))}
        {data && data.items.length === 0 && (
          <Typography sx={{ px: 2, color: 'text.secondary' }}>
            No placed orders for this location yet.
          </Typography>
        )}
      </List>
    </Dialog>
  );
}

import AddRounded from '@mui/icons-material/AddRounded';
import SearchRounded from '@mui/icons-material/SearchRounded';
import {
  Box,
  Button,
  Card,
  InputAdornment,
  LinearProgress,
  MenuItem,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router';

import { PublishChip, StatusChip } from '../../components/OrderChips';
import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { useCan } from '../../hooks/store';
import { useApi } from '../../hooks/useApi';
import { useDebounced } from '../../hooks/useDebounced';
import type { OrderSummary } from '../../redux/orderTypes';
import type { RouteRef } from '../../redux/types';
import type { PageResult } from '../../utils/api';
import { formatDate, formatMoney } from '../../utils/format';

export default function OrdersPage() {
  const navigate = useNavigate();
  const can = useCan();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [route, setRoute] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(20);
  const query = useDebounced(q);
  const routes = useApi<PageResult<RouteRef>>(urls.routes(), { page_size: 100 });
  const { data, loading } = useApi<PageResult<OrderSummary>>(urls.orders(), {
    q: query || undefined,
    status: status || undefined,
    route_id: route || undefined,
    delivery_date_from: from || undefined,
    delivery_date_to: to || undefined,
    page: page + 1,
    page_size: pageSize,
  });
  const reset =
    <T,>(fn: (v: T) => void) =>
    (v: T) => {
      fn(v);
      setPage(0);
    };

  return (
    <Box>
      <PageHeader
        overline="Orders"
        title="All orders"
        subtitle="Drafts, placed and cancelled orders on your routes."
        actions={
          can('order:edit') && (
            <Button
              variant="contained"
              startIcon={<AddRounded />}
              component={Link}
              to="/orders/new"
            >
              New order
            </Button>
          )
        }
      />
      <Card>
        <Box
          sx={{
            p: 2,
            display: 'grid',
            gap: 1.5,
            gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr', lg: '2fr 1fr 1fr 1fr 1fr' },
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <TextField
            size="small"
            sx={{ gridColumn: { sm: 'span 2', lg: 'auto' } }}
            placeholder="Order number or location"
            value={q}
            onChange={(e) => reset(setQ)(e.target.value)}
            slotProps={{
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchRounded fontSize="small" />
                  </InputAdornment>
                ),
              },
              htmlInput: { 'aria-label': 'Search orders' },
            }}
          />
          <TextField
            select
            size="small"
            label="Status"
            value={status}
            onChange={(e) => reset(setStatus)(e.target.value)}
          >
            <MenuItem value="">Any status</MenuItem>
            <MenuItem value="DRAFT">Draft</MenuItem>
            <MenuItem value="PLACED">Placed</MenuItem>
            <MenuItem value="CANCELLED">Cancelled</MenuItem>
          </TextField>
          <TextField
            select
            size="small"
            label="Route"
            value={route}
            onChange={(e) => reset(setRoute)(e.target.value)}
          >
            <MenuItem value="">All routes</MenuItem>
            {routes.data?.items.map((r) => (
              <MenuItem key={r.id} value={String(r.id)}>
                {r.code}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            size="small"
            type="date"
            label="From"
            value={from}
            onChange={(e) => reset(setFrom)(e.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
          />
          <TextField
            size="small"
            type="date"
            label="To"
            value={to}
            onChange={(e) => reset(setTo)(e.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
          />
        </Box>
        <Box sx={{ height: 3 }}>{loading && <LinearProgress />}</Box>
        <TableContainer>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell>Order</TableCell>
                <TableCell>Delivery</TableCell>
                <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Route</TableCell>
                <TableCell align="right">Total</TableCell>
                <TableCell>Status</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {data?.items.map((o) => (
                <TableRow
                  key={o.id}
                  hover
                  sx={{ cursor: 'pointer' }}
                  onClick={() => navigate(`/orders/${o.id}`)}
                >
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>
                      {o.delivery_location.name}
                    </Typography>
                    <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                      {o.order_number} · {o.line_count} lines
                    </Typography>
                  </TableCell>
                  <TableCell>{formatDate(o.delivery_date)}</TableCell>
                  <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>
                    {o.route.code}
                  </TableCell>
                  <TableCell
                    align="right"
                    sx={{ fontWeight: 650, fontVariantNumeric: 'tabular-nums' }}
                  >
                    {formatMoney(o.total_amount)}
                  </TableCell>
                  <TableCell>
                    <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
                      <StatusChip status={o.status} />
                      <PublishChip status={o.publish_status} />
                    </Box>
                  </TableCell>
                </TableRow>
              ))}
              {data && data.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={5}
                    sx={{ py: 8, textAlign: 'center', color: 'text.secondary' }}
                  >
                    No orders match these filters.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div"
          count={data?.total ?? 0}
          page={page}
          onPageChange={(_, p) => setPage(p)}
          rowsPerPage={pageSize}
          onRowsPerPageChange={(e) => {
            setPageSize(Number(e.target.value));
            setPage(0);
          }}
          rowsPerPageOptions={[10, 20, 50, 100]}
        />
      </Card>
    </Box>
  );
}

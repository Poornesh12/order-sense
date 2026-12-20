import ReplayRounded from '@mui/icons-material/ReplayRounded';
import {
  Box,
  Button,
  Card,
  Chip,
  Dialog,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tabs,
  Tooltip,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { Link } from 'react-router';

import PageHeader from '../../../components/PageHeader';
import { urls } from '../../../config/config';
import { useApi } from '../../../hooks/useApi';
import type { OutboxEventRow } from '../../../redux/orderTypes';
import type { PageResult } from '../../../utils/api';
import api from '../../../utils/axiosInstance';
import { formatDateTime } from '../../../utils/format';

type Status = 'FAILED' | 'PENDING' | 'PUBLISHED' | '';
const COLORS = { PENDING: 'info', PUBLISHED: 'success', FAILED: 'error' } as const;

export default function EventsPage() {
  const [status, setStatus] = useState<Status>('');
  const [page, setPage] = useState(0);
  const [viewing, setViewing] = useState<string | null>(null);
  const list = useApi<PageResult<OutboxEventRow> & { counts: Record<string, number> }>(
    urls.adminEvents(),
    {
      status: status || undefined,
      page: page + 1,
      page_size: 25,
    },
  );
  const detail = useApi<OutboxEventRow>(viewing ? urls.adminEvent(viewing) : null);
  const counts = list.data?.counts;

  const retry = async (id: string) => {
    await api.post(urls.adminEventRetry(id));
    list.reload();
  };

  return (
    <Box>
      <PageHeader
        overline="Admin"
        title="Event outbox"
        subtitle="Every OrderPlaced / OrderCancelled event and whether it reached the event bus."
      />
      <Card>
        <Tabs
          value={status}
          onChange={(_, v) => {
            setStatus(v);
            setPage(0);
          }}
          sx={{ px: 2, borderBottom: 1, borderColor: 'divider' }}
        >
          <Tab value="" label="All" />
          {(['FAILED', 'PENDING', 'PUBLISHED'] as const).map((s) => (
            <Tab
              key={s}
              value={s}
              label={
                <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                  {s.charAt(0) + s.slice(1).toLowerCase()}
                  <Chip
                    size="small"
                    label={counts?.[s] ?? 0}
                    color={s === 'FAILED' && counts?.FAILED ? 'error' : 'default'}
                  />
                </Box>
              }
            />
          ))}
        </Tabs>
        <Box sx={{ height: 3 }}>{list.loading && <LinearProgress />}</Box>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ pl: 3 }}>Event</TableCell>
                <TableCell>Order</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Attempts</TableCell>
                <TableCell>Created</TableCell>
                <TableCell align="right" sx={{ pr: 3 }} />
              </TableRow>
            </TableHead>
            <TableBody>
              {list.data?.items.map((e) => (
                <TableRow key={e.id} hover>
                  <TableCell sx={{ pl: 3, py: 1.25 }}>
                    <Typography sx={{ fontWeight: 600, fontSize: 14 }}>{e.event_type}</Typography>
                    <Typography
                      sx={{ fontSize: 12, color: 'text.secondary', fontFamily: 'monospace' }}
                    >
                      {e.id.slice(0, 8)}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Typography
                      component={Link}
                      to={`/orders/${e.order_id}`}
                      sx={{ fontSize: 14, fontWeight: 600, color: 'secondary.light' }}
                    >
                      {e.order_number}
                    </Typography>
                    <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                      {e.location}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Tooltip title={e.last_error ?? ''}>
                      <Chip
                        size="small"
                        label={e.status}
                        color={COLORS[e.status]}
                        variant="outlined"
                      />
                    </Tooltip>
                  </TableCell>
                  <TableCell>{e.attempts}</TableCell>
                  <TableCell sx={{ color: 'text.secondary', fontSize: 13 }}>
                    {formatDateTime(e.created_at)}
                  </TableCell>
                  <TableCell align="right" sx={{ pr: 3, whiteSpace: 'nowrap' }}>
                    <Button size="small" onClick={() => setViewing(e.id)}>
                      Payload
                    </Button>
                    {e.status === 'FAILED' && (
                      <Button
                        size="small"
                        variant="contained"
                        startIcon={<ReplayRounded />}
                        onClick={() => retry(e.id)}
                      >
                        Retry
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              {list.data && list.data.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={6}
                    sx={{ py: 8, textAlign: 'center', color: 'text.secondary' }}
                  >
                    No events here.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div"
          count={list.data?.total ?? 0}
          page={page}
          onPageChange={(_, p) => setPage(p)}
          rowsPerPage={25}
          rowsPerPageOptions={[25]}
        />
      </Card>
      <Dialog open={!!viewing} onClose={() => setViewing(null)} maxWidth="md" fullWidth>
        <DialogTitle>{detail.data?.event_type ?? 'Event'} payload</DialogTitle>
        <DialogContent>
          {detail.loading && <LinearProgress />}
          {detail.data?.last_error && (
            <Typography sx={{ color: 'error.main', mb: 1.5, fontSize: 14 }}>
              Last error: {detail.data.last_error}
            </Typography>
          )}
          <Box
            component="pre"
            sx={{
              m: 0,
              p: 2,
              borderRadius: 2,
              bgcolor: 'action.hover',
              fontSize: 12.5,
              overflow: 'auto',
              maxHeight: 480,
            }}
          >
            {detail.data && JSON.stringify(detail.data.payload, null, 2)}
          </Box>
        </DialogContent>
      </Dialog>
    </Box>
  );
}

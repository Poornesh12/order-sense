import {
  Box,
  Card,
  FormControlLabel,
  LinearProgress,
  MenuItem,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { useNavigate } from 'react-router';

import PageHeader from '../../../components/PageHeader';
import { urls } from '../../../config/config';
import { useApi } from '../../../hooks/useApi';
import type { AdminTurnRow, TurnStatus } from '../../../redux/assistantTypes';
import type { PageResult } from '../../../utils/api';
import { formatDateTime } from '../../../utils/format';
import {
  FeedbackSummary,
  formatMs,
  formatTokens,
  statusLabel,
  TURN_STATUSES,
  TurnStatusChip,
} from './turnUi';

type Feedback = '' | 'down' | 'up' | 'any';

export default function AssistantTurnsPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<TurnStatus | ''>('');
  const [feedback, setFeedback] = useState<Feedback>('');
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [minTokens, setMinTokens] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(0);
  const list = useApi<PageResult<AdminTurnRow>>(urls.adminTurns(), {
    status: status || undefined,
    feedback: feedback || undefined,
    has_error: errorsOnly || undefined,
    min_tokens: minTokens ? Number(minTokens) : undefined,
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    page: page + 1,
    page_size: 25,
  });
  const reset =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v);
      setPage(0);
    };

  return (
    <Box>
      <PageHeader
        overline="Admin"
        title="Assistant turns"
        subtitle="Every message the assistant answered: what it did, what it cost and how users rated it."
      />
      <Card>
        <Box
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: 1.5,
            alignItems: 'center',
            px: 2.5,
            py: 2,
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <ToggleButtonGroup
            size="small"
            exclusive
            value={feedback}
            onChange={(_, v: Feedback | null) => reset(setFeedback)(v ?? '')}
            aria-label="Feedback filter"
          >
            <ToggleButton value="">All</ToggleButton>
            <ToggleButton value="down">Thumbs down</ToggleButton>
            <ToggleButton value="up">Thumbs up</ToggleButton>
            <ToggleButton value="any">Rated</ToggleButton>
          </ToggleButtonGroup>
          <TextField
            select
            size="small"
            label="Status"
            value={status}
            slotProps={{ inputLabel: { shrink: true }, select: { displayEmpty: true } }}
            onChange={(e) => reset(setStatus)(e.target.value as TurnStatus | '')}
            fullWidth={false}
            sx={{ width: 170 }}
          >
            <MenuItem value="">Any status</MenuItem>
            {TURN_STATUSES.map((s) => (
              <MenuItem key={s} value={s}>
                {statusLabel(s)}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            size="small"
            type="date"
            label="From"
            value={dateFrom}
            onChange={(e) => reset(setDateFrom)(e.target.value)}
            fullWidth={false}
            sx={{ width: 170 }}
            slotProps={{ inputLabel: { shrink: true } }}
          />
          <TextField
            size="small"
            type="date"
            label="To"
            value={dateTo}
            onChange={(e) => reset(setDateTo)(e.target.value)}
            fullWidth={false}
            sx={{ width: 170 }}
            slotProps={{ inputLabel: { shrink: true } }}
          />
          <TextField
            size="small"
            label="Min tokens"
            value={minTokens}
            onChange={(e) => reset(setMinTokens)(e.target.value.replace(/\D/g, ''))}
            fullWidth={false}
            sx={{ width: 120 }}
            slotProps={{ htmlInput: { inputMode: 'numeric' } }}
          />
          <FormControlLabel
            control={
              <Switch
                size="small"
                checked={errorsOnly}
                onChange={(e) => reset(setErrorsOnly)(e.target.checked)}
              />
            }
            label={<Typography sx={{ fontSize: 14 }}>Errors only</Typography>}
          />
        </Box>
        <Box sx={{ height: 3 }}>{list.loading && <LinearProgress />}</Box>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ pl: 3 }}>Message</TableCell>
                <TableCell>User</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Steps</TableCell>
                <TableCell align="right">Tokens</TableCell>
                <TableCell align="right">Time</TableCell>
                <TableCell>Feedback</TableCell>
                <TableCell sx={{ pr: 3 }}>Started</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {list.data?.items.map((t) => (
                <TableRow
                  key={t.id}
                  hover
                  onClick={() => navigate(`/admin/assistant/${t.id}`)}
                  sx={{ cursor: 'pointer' }}
                >
                  <TableCell sx={{ pl: 3, py: 1.25, maxWidth: 380 }}>
                    <Typography sx={{ fontWeight: 600, fontSize: 14 }} noWrap>
                      {t.question || '—'}
                    </Typography>
                    <Typography
                      sx={{ fontSize: 12, color: 'text.secondary', fontFamily: 'monospace' }}
                      noWrap
                    >
                      {t.model} · prompt {t.prompt_version} · tools {t.toolset_version ?? '–'}
                    </Typography>
                  </TableCell>
                  <TableCell sx={{ fontSize: 13.5 }}>{t.user?.full_name ?? '–'}</TableCell>
                  <TableCell>
                    <TurnStatusChip status={t.status} error={t.error_code} />
                  </TableCell>
                  <TableCell align="right">{t.steps}</TableCell>
                  <TableCell align="right" sx={{ fontVariantNumeric: 'tabular-nums' }}>
                    {formatTokens(t.total_tokens)}
                  </TableCell>
                  <TableCell align="right" sx={{ fontVariantNumeric: 'tabular-nums' }}>
                    {formatMs(t.duration_ms)}
                  </TableCell>
                  <TableCell>
                    <FeedbackSummary feedback={t.feedback} />
                  </TableCell>
                  <TableCell sx={{ pr: 3, color: 'text.secondary', fontSize: 13 }}>
                    {formatDateTime(t.started_at)}
                  </TableCell>
                </TableRow>
              ))}
              {list.data && list.data.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={8}
                    sx={{ py: 8, textAlign: 'center', color: 'text.secondary' }}
                  >
                    No turns match these filters.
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
    </Box>
  );
}

import AutoAwesomeRounded from '@mui/icons-material/AutoAwesomeRounded';
import EastRounded from '@mui/icons-material/EastRounded';
import { Alert, Box, Button, Card, Chip, Stack, Typography } from '@mui/material';
import { useState } from 'react';

import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import type { PendingAction, ProposalSummary } from '../../redux/assistantTypes';
import { toApiError } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatMoney } from '../../utils/format';

/**
 * Open assistant proposals for this order (spec 05): a before → after diff with the rationale, and
 * Apply / Dismiss. Applying is blocked while there are unsaved edits (the proposal targets the saved
 * version).
 */
export default function ProposalBanner({
  orderId,
  dirty,
  onApplied,
}: {
  orderId: string;
  dirty: boolean;
  onApplied: () => void;
}) {
  const list = useApi<{ items: PendingAction[] }>(urls.orderProposals(orderId));
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const decide = async (id: string, decision: 'confirm' | 'reject') => {
    setBusy(id + decision);
    setError(null);
    try {
      await api.post(decision === 'confirm' ? urls.actionConfirm(id) : urls.actionReject(id));
      if (decision === 'confirm') onApplied();
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setBusy(null);
      list.reload();
    }
  };

  if (!list.data?.items.length) return null;
  return (
    <Stack spacing={1.5} sx={{ mb: 2 }}>
      {error && (
        <Alert severity="error" onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      {list.data.items.map((p) => {
        const s = p.summary as unknown as ProposalSummary;
        return (
          <Card
            key={p.id}
            data-testid="proposal"
            sx={{ borderColor: 'secondary.main', borderWidth: 2, boxShadow: 'none', p: 2 }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
              <AutoAwesomeRounded sx={{ fontSize: 19, color: 'secondary.main' }} />
              <Typography sx={{ fontWeight: 700, flexGrow: 1 }}>Suggested changes</Typography>
              {p.created_by_trigger === 'autopilot' && (
                <Chip size="small" label="Autopilot" color="secondary" variant="outlined" />
              )}
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                until {formatCutoff(s.cutoff_at)}
              </Typography>
            </Box>
            <Typography sx={{ fontSize: 14, mb: 1.25 }}>{s.rationale}</Typography>
            <Box sx={{ display: 'grid', gap: 0.5, mb: 1.5 }}>
              {s.diff.map((d) => (
                <Box
                  key={d.sku}
                  sx={{ display: 'flex', alignItems: 'center', gap: 1, fontSize: 14 }}
                  data-testid="proposal-line"
                >
                  <Box sx={{ flexGrow: 1 }}>{d.name}</Box>
                  <Box
                    sx={{
                      color: d.from ? 'text.secondary' : 'text.disabled',
                      textDecoration: d.to === 0 ? 'line-through' : 'none',
                      fontVariantNumeric: 'tabular-nums',
                    }}
                  >
                    {d.from}
                  </Box>
                  <EastRounded sx={{ fontSize: 15, color: 'text.disabled' }} />
                  <Box
                    sx={{
                      fontWeight: 700,
                      minWidth: 28,
                      fontVariantNumeric: 'tabular-nums',
                      color: d.to === 0 ? 'error.main' : 'success.dark',
                    }}
                  >
                    {d.to === 0 ? 'remove' : d.to}
                  </Box>
                </Box>
              ))}
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography sx={{ fontSize: 13, color: 'text.secondary', flexGrow: 1 }}>
                Total {formatMoney(s.total_before)} → <b>{formatMoney(s.total_after)}</b>
              </Typography>
              {s.manual ? (
                <Typography sx={{ fontSize: 13, color: 'warning.dark' }}>
                  This order is placed: cancel and re-place it to make these changes.
                </Typography>
              ) : null}
              <Button
                size="small"
                color="inherit"
                onClick={() => decide(p.id, 'reject')}
                loading={busy === p.id + 'reject'}
                disabled={!!busy}
              >
                Dismiss
              </Button>
              {!s.manual && (
                <Button
                  size="small"
                  variant="contained"
                  color="secondary"
                  onClick={() => decide(p.id, 'confirm')}
                  loading={busy === p.id + 'confirm'}
                  disabled={!!busy || dirty}
                  title={dirty ? 'Save or discard your edits first' : undefined}
                >
                  Apply
                </Button>
              )}
            </Box>
          </Card>
        );
      })}
    </Stack>
  );
}

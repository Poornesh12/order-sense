import ThumbDownAltRounded from '@mui/icons-material/ThumbDownAltRounded';
import ThumbUpAltRounded from '@mui/icons-material/ThumbUpAltRounded';
import { Box, Chip, Tooltip } from '@mui/material';

import type { AdminTurnRow, TurnStatus } from '../../../redux/assistantTypes';

const STATUS: Record<
  TurnStatus,
  { label: string; color: 'success' | 'info' | 'warning' | 'error' | 'default' }
> = {
  RUNNING: { label: 'Running', color: 'info' },
  COMPLETED: { label: 'Completed', color: 'success' },
  STEP_LIMIT: { label: 'Step limit', color: 'warning' },
  BUDGET_EXCEEDED: { label: 'Over budget', color: 'warning' },
  CANCELLED: { label: 'Cancelled', color: 'default' },
  FAILED: { label: 'Failed', color: 'error' },
};

export const TURN_STATUSES = Object.keys(STATUS) as TurnStatus[];

export function statusLabel(s: TurnStatus): string {
  return STATUS[s].label;
}

export function TurnStatusChip({ status, error }: { status: TurnStatus; error?: string | null }) {
  const chip = (
    <Chip
      size="small"
      variant="outlined"
      label={STATUS[status].label}
      color={STATUS[status].color}
    />
  );
  return error ? <Tooltip title={error}>{chip}</Tooltip> : chip;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms == null) return '–';
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

export function formatTokens(n: number | null | undefined): string {
  if (n == null) return '–';
  return n >= 10_000 ? `${(n / 1000).toFixed(1)}k` : n.toLocaleString('en-US');
}

export function FeedbackSummary({ feedback }: { feedback: AdminTurnRow['feedback'] }) {
  if (!feedback.up && !feedback.down) return <Box sx={{ color: 'text.disabled' }}>–</Box>;
  return (
    <Tooltip title={feedback.comment ? `“${feedback.comment}”` : ''}>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', fontSize: 13 }}>
        {feedback.up > 0 && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4, color: 'success.main' }}>
            <ThumbUpAltRounded sx={{ fontSize: 15 }} aria-label="thumbs up" />
            {feedback.up}
          </Box>
        )}
        {feedback.down > 0 && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.4, color: 'error.main' }}>
            <ThumbDownAltRounded sx={{ fontSize: 15 }} aria-label="thumbs down" />
            {feedback.down}
          </Box>
        )}
      </Box>
    </Tooltip>
  );
}

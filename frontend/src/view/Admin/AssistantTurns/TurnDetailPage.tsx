import ArrowBackRounded from '@mui/icons-material/ArrowBackRounded';
import AutoAwesomeRounded from '@mui/icons-material/AutoAwesomeRounded';
import BuildCircleOutlined from '@mui/icons-material/BuildCircleOutlined';
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded';
import ExpandMoreRounded from '@mui/icons-material/ExpandMoreRounded';
import ThumbDownAltRounded from '@mui/icons-material/ThumbDownAltRounded';
import ThumbUpAltRounded from '@mui/icons-material/ThumbUpAltRounded';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  LinearProgress,
  Typography,
} from '@mui/material';
import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router';

import PageHeader from '../../../components/PageHeader';
import { urls } from '../../../config/config';
import { useApi } from '../../../hooks/useApi';
import type { TimelineStep, TimelineToolCall, TurnTimeline } from '../../../redux/assistantTypes';
import { brand } from '../../../styles/theme';
import { formatDateTime } from '../../../utils/format';
import Markdown from '../../Assistant/Markdown';
import { formatMs, formatTokens, TurnStatusChip } from './turnUi';

function Json({ value }: { value: unknown }) {
  return (
    <Box
      component="pre"
      sx={{
        m: 0,
        p: 1.5,
        borderRadius: 1.5,
        bgcolor: 'action.hover',
        fontSize: 12,
        lineHeight: 1.5,
        overflow: 'auto',
        maxHeight: 320,
      }}
    >
      {JSON.stringify(value, null, 2)}
    </Box>
  );
}

function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <Box sx={{ minWidth: 0 }}>
      <Typography sx={{ fontSize: 12, color: 'text.secondary', mb: 0.25 }}>{label}</Typography>
      <Typography sx={{ fontSize: 14.5, fontWeight: 600 }} noWrap>
        {value}
      </Typography>
    </Box>
  );
}

function ToolCallRow({ call }: { call: TimelineToolCall }) {
  return (
    <Accordion
      disableGutters
      elevation={0}
      sx={{
        border: 1,
        borderColor: call.ok ? 'divider' : 'warning.light',
        borderRadius: '10px !important',
        '&:before': { display: 'none' },
      }}
    >
      <AccordionSummary expandIcon={<ExpandMoreRounded />} sx={{ minHeight: 44 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexGrow: 1, minWidth: 0 }}>
          {call.ok ? (
            <BuildCircleOutlined sx={{ fontSize: 18, color: 'text.secondary' }} />
          ) : (
            <ErrorOutlineRounded sx={{ fontSize: 18, color: 'warning.main' }} />
          )}
          <Typography sx={{ fontFamily: 'monospace', fontSize: 13.5, fontWeight: 600 }}>
            {call.name}
          </Typography>
          <Typography sx={{ fontSize: 13, color: 'text.secondary' }} noWrap>
            {call.label}
          </Typography>
          <Box sx={{ flexGrow: 1 }} />
          {call.error_code && (
            <Chip size="small" color="warning" variant="outlined" label={call.error_code} />
          )}
          <Typography sx={{ fontSize: 12.5, color: 'text.secondary', mr: 1, whiteSpace: 'nowrap' }}>
            {formatMs(call.duration_ms)}
          </Typography>
        </Box>
      </AccordionSummary>
      <AccordionDetails sx={{ display: 'grid', gap: 1.5, pt: 0 }}>
        <Box>
          <Typography variant="overline" sx={{ color: 'text.secondary' }}>
            Arguments
          </Typography>
          <Json value={call.arguments} />
        </Box>
        <Box>
          <Typography variant="overline" sx={{ color: 'text.secondary' }}>
            Result (as the model saw it)
          </Typography>
          <Json value={call.result} />
        </Box>
      </AccordionDetails>
    </Accordion>
  );
}

function StepCard({ step }: { step: TimelineStep }) {
  return (
    <Box sx={{ display: 'flex', gap: 2 }}>
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', pt: 0.25 }}>
        <Box
          sx={{
            width: 28,
            height: 28,
            borderRadius: '50%',
            display: 'grid',
            placeItems: 'center',
            fontSize: 13,
            fontWeight: 700,
            bgcolor: step.synthetic ? 'action.selected' : brand.navy,
            color: step.synthetic ? 'text.secondary' : '#fff',
            flexShrink: 0,
          }}
        >
          {step.synthetic ? '·' : step.step}
        </Box>
        <Box sx={{ width: 2, flexGrow: 1, bgcolor: 'divider', mt: 0.75 }} />
      </Box>
      <Box sx={{ flexGrow: 1, minWidth: 0, pb: 3 }}>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', gap: 1.5, mb: 1 }}>
          <Typography sx={{ fontWeight: 700 }}>
            {step.synthetic ? 'Closing message' : `Step ${step.step}`}
          </Typography>
          {!step.synthetic && (
            <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>
              {step.model} · {formatMs(step.duration_ms)} · {formatTokens(step.input_tokens)} in /{' '}
              {formatTokens(step.output_tokens)} out
            </Typography>
          )}
        </Box>
        {step.text && (
          <Box
            sx={{
              px: 1.75,
              py: 1.25,
              mb: step.tool_calls.length ? 1.25 : 0,
              borderRadius: 2,
              bgcolor: 'action.hover',
            }}
          >
            <Markdown text={step.text} />
          </Box>
        )}
        <Box sx={{ display: 'grid', gap: 1 }}>
          {step.tool_calls.map((c) => (
            <ToolCallRow key={c.id} call={c} />
          ))}
        </Box>
      </Box>
    </Box>
  );
}

export default function TurnDetailPage() {
  const { id = '' } = useParams();
  const { data: t, loading, error } = useApi<TurnTimeline>(urls.adminTurn(id));

  return (
    <Box>
      <Button
        component={Link}
        to="/admin/assistant"
        startIcon={<ArrowBackRounded />}
        color="inherit"
        sx={{ mb: 1.5, ml: -1 }}
      >
        All turns
      </Button>
      {loading && !t && <LinearProgress />}
      {error && <Alert severity="error">{error.message}</Alert>}
      {t && (
        <>
          <PageHeader
            overline="Assistant turn"
            title={t.user_message.length > 80 ? `${t.user_message.slice(0, 80)}…` : t.user_message}
            subtitle={
              <Box component="span" sx={{ display: 'inline-flex', gap: 1, alignItems: 'center' }}>
                <TurnStatusChip status={t.status} />
                {t.error_code && (
                  <Chip size="small" color="error" variant="outlined" label={t.error_code} />
                )}
                <span>
                  {t.user?.full_name} · {formatDateTime(t.started_at)}
                </span>
              </Box>
            }
          />
          <Card sx={{ mb: 3 }}>
            <CardContent
              sx={{
                display: 'grid',
                gap: 2,
                gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(6, 1fr)' },
              }}
            >
              <Stat label="Model" value={t.model} />
              <Stat label="Prompt version" value={t.prompt_version} />
              <Stat label="Toolset version" value={t.toolset_version ?? '–'} />
              <Stat label="Steps" value={t.steps} />
              <Stat
                label="Tokens (in / out)"
                value={`${formatTokens(t.input_tokens)} / ${formatTokens(t.output_tokens)}`}
              />
              <Stat label="Duration" value={formatMs(t.duration_ms)} />
            </CardContent>
          </Card>

          <Box
            sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', lg: '1fr 320px' } }}
          >
            <Card>
              <CardContent sx={{ p: 3 }}>
                <Box sx={{ display: 'flex', gap: 2, mb: 3 }}>
                  <Box
                    sx={{
                      width: 28,
                      height: 28,
                      borderRadius: '50%',
                      display: 'grid',
                      placeItems: 'center',
                      bgcolor: 'primary.main',
                      color: 'primary.contrastText',
                      fontSize: 12,
                      fontWeight: 700,
                      flexShrink: 0,
                    }}
                  >
                    U
                  </Box>
                  <Box
                    sx={{
                      px: 1.75,
                      py: 1.1,
                      borderRadius: 2,
                      bgcolor: brand.navy,
                      color: '#fff',
                      whiteSpace: 'pre-wrap',
                      fontSize: 14.5,
                    }}
                  >
                    {t.user_message}
                  </Box>
                </Box>
                {t.timeline.map((s) => (
                  <StepCard key={s.message_id} step={s} />
                ))}
                {t.timeline.length === 0 && (
                  <Typography sx={{ color: 'text.secondary' }}>No model steps recorded.</Typography>
                )}
              </CardContent>
            </Card>

            <Box sx={{ display: 'grid', gap: 3, alignContent: 'start' }}>
              <Card>
                <CardContent>
                  <Typography sx={{ fontWeight: 700, mb: 1.5 }}>Feedback</Typography>
                  {t.ratings.length === 0 && (
                    <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
                      Not rated.
                    </Typography>
                  )}
                  {t.ratings.map((r) => (
                    <Box
                      key={`${r.message_id}-${r.user.id}`}
                      sx={{ display: 'flex', gap: 1, mb: 1 }}
                    >
                      {r.rating === 'up' ? (
                        <ThumbUpAltRounded sx={{ fontSize: 18, color: 'success.main' }} />
                      ) : (
                        <ThumbDownAltRounded sx={{ fontSize: 18, color: 'error.main' }} />
                      )}
                      <Box>
                        <Typography sx={{ fontSize: 14 }}>
                          {r.comment
                            ? `“${r.comment}”`
                            : r.rating === 'up'
                              ? 'Helpful'
                              : 'Not helpful'}
                        </Typography>
                        <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                          {r.user.full_name}
                        </Typography>
                      </Box>
                    </Box>
                  ))}
                </CardContent>
              </Card>
              <Card>
                <CardContent>
                  <Typography sx={{ fontWeight: 700, mb: 1.5 }}>Confirmations created</Typography>
                  {t.pending_actions.length === 0 && (
                    <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>None.</Typography>
                  )}
                  {t.pending_actions.map((a) => (
                    <Box key={a.id} sx={{ mb: 1 }}>
                      <Typography sx={{ fontSize: 14, fontWeight: 600 }}>
                        {a.action_type === 'PLACE_ORDER' ? 'Place' : 'Cancel'}{' '}
                        {a.summary.order_number}
                      </Typography>
                      <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                        {a.summary.location.name} · {a.status.toLowerCase()}
                      </Typography>
                    </Box>
                  ))}
                </CardContent>
              </Card>
              <Card>
                <CardContent>
                  <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', mb: 1 }}>
                    <AutoAwesomeRounded sx={{ fontSize: 18, color: 'text.secondary' }} />
                    <Typography sx={{ fontWeight: 700 }}>Conversation</Typography>
                  </Box>
                  <Typography sx={{ fontSize: 14 }}>{t.conversation_title ?? '–'}</Typography>
                  <Typography
                    sx={{ fontSize: 12, color: 'text.secondary', fontFamily: 'monospace', mt: 0.5 }}
                  >
                    turn {t.id}
                  </Typography>
                </CardContent>
              </Card>
            </Box>
          </Box>
        </>
      )}
    </Box>
  );
}

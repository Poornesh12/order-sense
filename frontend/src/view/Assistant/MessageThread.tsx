import AutoModeRounded from '@mui/icons-material/AutoModeRounded';
import BookmarkAddedOutlined from '@mui/icons-material/BookmarkAddedOutlined';
import BuildCircleOutlined from '@mui/icons-material/BuildCircleOutlined';
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import { Box, Chip, CircularProgress, Stack } from '@mui/material';
import { keyframes } from '@mui/material/styles';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';

import { urls } from '../../config/config';
import api from '../../utils/axiosInstance';

import type {
  ChatMessageRow,
  LiveTool,
  LiveTurn,
  PendingAction,
  Ref,
} from '../../redux/assistantTypes';
import { brand } from '../../styles/theme';
import BatchActionCard from './BatchActionCard';
import FeedbackButtons from './FeedbackButtons';
import Markdown from './Markdown';
import PendingActionCard from './PendingActionCard';

const bounce = keyframes`0%, 80%, 100% { transform: scale(0.6); opacity: .4 } 40% { transform: scale(1); opacity: 1 }`;

export function TypingIndicator() {
  return (
    <Box
      sx={{
        display: 'flex',
        gap: 0.6,
        px: 1.75,
        py: 1.25,
        width: 'fit-content',
        borderRadius: 3,
        bgcolor: 'action.hover',
      }}
      aria-label="Assistant is typing"
    >
      {[0, 1, 2].map((i) => (
        <Box
          key={i}
          sx={{
            width: 7,
            height: 7,
            borderRadius: '50%',
            bgcolor: 'text.secondary',
            animation: `${bounce} 1.2s ${i * 0.16}s infinite ease-in-out`,
          }}
        />
      ))}
    </Box>
  );
}

const chipSx = { fontSize: 11.5, height: 22 };

function ToolChip({ label, status }: { label: string; status: LiveTool['status'] }) {
  const icon =
    status === 'running' ? (
      <CircularProgress size={11} thickness={6} sx={{ ml: '6px !important' }} />
    ) : status === 'ok' ? (
      <BuildCircleOutlined />
    ) : (
      <ErrorOutlineRounded />
    );
  return (
    <Chip
      size="small"
      variant="outlined"
      icon={icon}
      color={status === 'failed' ? 'warning' : 'default'}
      label={label}
      data-status={status}
      sx={chipSx}
    />
  );
}

/** The running turn: live tool chips, then the answer text as it streams in. */
function LiveReply({ live }: { live: LiveTurn }) {
  const showTyping = !live.text && live.tools.every((t) => t.status !== 'running');
  return (
    <Box sx={{ alignSelf: 'flex-start', maxWidth: '92%' }} data-testid="live-turn">
      {live.tools.length > 0 && (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, mb: 0.75 }}>
          {live.tools.map((t) => (
            <ToolChip key={t.key} label={t.label} status={t.status} />
          ))}
        </Box>
      )}
      {live.text ? (
        <Box
          sx={{ px: 1.75, py: 1.25, borderRadius: '16px 16px 16px 4px', bgcolor: 'action.hover' }}
        >
          <Markdown text={live.text} caret />
        </Box>
      ) : (
        showTyping && <TypingIndicator />
      )}
    </Box>
  );
}

function AutopilotTask({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Box
      sx={{
        border: 1,
        borderColor: 'divider',
        borderRadius: 2,
        px: 1.5,
        py: 1,
        bgcolor: 'background.paper',
      }}
      data-testid="autopilot-task"
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
        <AutoModeRounded sx={{ fontSize: 16, color: 'secondary.main' }} />
        <Box sx={{ fontSize: 12.5, fontWeight: 700, flexGrow: 1 }}>Autopilot task</Box>
        <Box
          component="button"
          type="button"
          onClick={() => setOpen((v) => !v)}
          sx={{
            border: 0,
            bgcolor: 'transparent',
            color: 'text.secondary',
            fontSize: 12,
            cursor: 'pointer',
            p: 0,
          }}
        >
          {open ? 'Hide' : 'Show details'}
        </Box>
      </Box>
      <Box
        sx={{
          fontSize: 12.5,
          color: 'text.secondary',
          whiteSpace: 'pre-wrap',
          mt: 0.5,
          ...(open
            ? {}
            : {
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }),
        }}
      >
        {text}
      </Box>
    </Box>
  );
}

/** "Remembered: …" with Undo (spec 05, Req 8.3). */
function MemoryChip({ memory }: { memory: Ref }) {
  const [state, setState] = useState<'saved' | 'busy' | 'undone'>('saved');
  const undo = async () => {
    setState('busy');
    try {
      await api.delete(urls.meMemory(memory.key));
      setState('undone');
    } catch {
      setState('saved');
    }
  };
  return (
    <Box
      data-testid="memory-chip"
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 0.75,
        px: 1.25,
        py: 0.5,
        mt: 0.75,
        borderRadius: 5,
        fontSize: 12.5,
        bgcolor:
          state === 'undone'
            ? 'action.hover'
            : 'rgba(var(--mui-palette-secondary-mainChannel) / 0.1)',
        color: state === 'undone' ? 'text.secondary' : 'text.primary',
      }}
    >
      <BookmarkAddedOutlined
        sx={{ fontSize: 15, color: state === 'undone' ? 'text.disabled' : 'secondary.main' }}
      />
      <span style={{ textDecoration: state === 'undone' ? 'line-through' : 'none' }}>
        Remembered: {memory.label}
      </span>
      {state !== 'undone' ? (
        <Box
          component="button"
          type="button"
          onClick={undo}
          disabled={state === 'busy'}
          sx={{
            border: 0,
            bgcolor: 'transparent',
            color: 'secondary.main',
            fontWeight: 700,
            fontSize: 12.5,
            cursor: 'pointer',
            p: 0,
            ml: 0.25,
          }}
        >
          Undo
        </Box>
      ) : (
        <span>· forgotten</span>
      )}
    </Box>
  );
}

function refLink(r: Ref): string | null {
  if (r.type === 'order') return `/orders/${r.key}`;
  if (r.type === 'location') return `/orders/new?location=${r.key}`;
  return null;
}

type Item =
  | {
      kind: 'message';
      at: string;
      message: ChatMessageRow;
      tools: ChatMessageRow[];
      refs: Ref[];
      memories: Ref[];
    }
  | { kind: 'action'; at: string; action: PendingAction };

/** Groups each turn's tool messages onto the assistant reply that follows them. */
function buildItems(messages: ChatMessageRow[], actions: PendingAction[]): Item[] {
  const items: Item[] = [];
  let tools: ChatMessageRow[] = [];
  for (const m of messages) {
    if (m.role === 'tool') {
      tools.push(m);
      continue;
    }
    if (m.role === 'assistant' && !m.text) continue; // tool-call step, shown via its tool chips
    const toolRefs = m.role === 'assistant' ? tools.flatMap((t) => t.refs) : [];
    const refs = dedupe(toolRefs.filter((r) => r.type !== 'pending_action' && r.type !== 'memory'));
    const memories = toolRefs.filter((r) => r.type === 'memory');
    items.push({
      kind: 'message',
      at: m.created_at,
      message: m,
      tools: m.role === 'assistant' ? tools : [],
      refs,
      memories,
    });
    if (m.role === 'assistant') tools = [];
  }
  if (tools.length) {
    const last = tools[tools.length - 1];
    items.push({
      kind: 'message',
      at: last.created_at,
      message: { ...last, role: 'assistant', text: null },
      tools,
      refs: [],
      memories: [],
    });
  }
  for (const a of actions) items.push({ kind: 'action', at: a.created_at, action: a });
  return items.sort((x, y) => x.at.localeCompare(y.at));
}

function dedupe(refs: Ref[]): Ref[] {
  const seen = new Set<string>();
  return refs.filter((r) =>
    seen.has(r.type + r.code) ? false : (seen.add(r.type + r.code), true),
  );
}

export default function MessageThread({
  messages,
  actions,
  typing,
  live = null,
  autopilot = false,
}: {
  messages: ChatMessageRow[];
  actions: PendingAction[];
  typing: boolean;
  live?: LiveTurn | null;
  /** Autopilot conversation: "user" messages are tasks written by OrderSense, not by the person. */
  autopilot?: boolean;
}) {
  const end = useRef<HTMLDivElement>(null);
  const items = useMemo(() => buildItems(messages, actions), [messages, actions]);
  const liveSize = live ? live.text.length + live.tools.length * 1000 : 0;
  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' });
  }, [items.length, typing, liveSize]);

  return (
    <Stack spacing={1.5} sx={{ px: 2, py: 2 }}>
      {items.map((item) => {
        if (item.kind === 'action')
          return item.action.action_type === 'PLACE_ORDERS' ? (
            <BatchActionCard key={item.action.id} action={item.action} />
          ) : (
            <PendingActionCard key={item.action.id} action={item.action} />
          );
        const m = item.message;
        if (m.role === 'user' && autopilot) {
          return <AutopilotTask key={m.id} text={m.text ?? ''} />;
        }
        if (m.role === 'user') {
          return (
            <Box
              key={m.id}
              sx={{
                alignSelf: 'flex-end',
                maxWidth: '85%',
                px: 1.75,
                py: 1.1,
                borderRadius: '16px 16px 4px 16px',
                bgcolor: brand.navy,
                color: '#fff',
                fontSize: 14.5,
                whiteSpace: 'pre-wrap',
                opacity: m.pending ? 0.7 : 1,
              }}
            >
              {m.text}
            </Box>
          );
        }
        if (m.role === 'system_note') {
          return (
            <Box
              key={m.id}
              sx={{
                display: 'flex',
                gap: 0.75,
                alignItems: 'center',
                alignSelf: 'center',
                color: 'text.secondary',
                fontSize: 12.5,
                px: 1.5,
                py: 0.5,
                borderRadius: 5,
                bgcolor: 'action.hover',
              }}
            >
              <InfoOutlined sx={{ fontSize: 15 }} /> {m.text}
            </Box>
          );
        }
        return (
          <Box key={m.id} sx={{ alignSelf: 'flex-start', maxWidth: '92%' }}>
            {item.tools.length > 0 && (
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, mb: 0.75 }}>
                {item.tools.map((t) => (
                  <ToolChip key={t.id} label={t.text ?? ''} status={t.ok ? 'ok' : 'failed'} />
                ))}
              </Box>
            )}
            {m.text && (
              <Box
                sx={{
                  px: 1.75,
                  py: 1.25,
                  borderRadius: '16px 16px 16px 4px',
                  bgcolor: 'action.hover',
                }}
              >
                <Markdown text={m.text} />
              </Box>
            )}
            {item.refs.length > 0 && (
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, mt: 0.75 }}>
                {item.refs.slice(0, 8).map((r) => {
                  const to = refLink(r);
                  return to ? (
                    <Chip
                      key={r.type + r.code}
                      size="small"
                      label={r.label}
                      component={Link}
                      to={to}
                      clickable
                      sx={{ height: 22, fontSize: 11.5 }}
                    />
                  ) : null;
                })}
              </Box>
            )}
            {item.memories.map((r) => (
              <Box key={r.key}>
                <MemoryChip memory={r} />
              </Box>
            ))}
            {m.text && typeof m.id === 'number' && m.role === 'assistant' && (
              <FeedbackButtons messageId={m.id} value={m.feedback} />
            )}
          </Box>
        );
      })}
      {live ? <LiveReply live={live} /> : typing && <TypingIndicator />}
      <div ref={end} />
    </Stack>
  );
}

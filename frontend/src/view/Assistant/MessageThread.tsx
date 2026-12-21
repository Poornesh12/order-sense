import BuildCircleOutlined from '@mui/icons-material/BuildCircleOutlined';
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import { Box, Chip, Stack } from '@mui/material';
import { keyframes } from '@mui/material/styles';
import { useEffect, useMemo, useRef } from 'react';
import { Link } from 'react-router';

import type { ChatMessageRow, PendingAction, Ref } from '../../redux/assistantTypes';
import { brand } from '../../styles/theme';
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

function refLink(r: Ref): string | null {
  if (r.type === 'order') return `/orders/${r.key}`;
  if (r.type === 'location') return `/orders/new?location=${r.key}`;
  return null;
}

type Item =
  | { kind: 'message'; at: string; message: ChatMessageRow; tools: ChatMessageRow[]; refs: Ref[] }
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
    const refs =
      m.role === 'assistant'
        ? dedupe(tools.flatMap((t) => t.refs).filter((r) => r.type !== 'pending_action'))
        : [];
    items.push({
      kind: 'message',
      at: m.created_at,
      message: m,
      tools: m.role === 'assistant' ? tools : [],
      refs,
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
}: {
  messages: ChatMessageRow[];
  actions: PendingAction[];
  typing: boolean;
}) {
  const end = useRef<HTMLDivElement>(null);
  const items = useMemo(() => buildItems(messages, actions), [messages, actions]);
  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' });
  }, [items.length, typing]);

  return (
    <Stack spacing={1.5} sx={{ px: 2, py: 2 }}>
      {items.map((item) => {
        if (item.kind === 'action')
          return <PendingActionCard key={item.action.id} action={item.action} />;
        const m = item.message;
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
                  <Chip
                    key={t.id}
                    size="small"
                    variant="outlined"
                    icon={t.ok ? <BuildCircleOutlined /> : <ErrorOutlineRounded />}
                    color={t.ok ? 'default' : 'warning'}
                    label={t.text}
                    sx={{ fontSize: 11.5, height: 22 }}
                  />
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
          </Box>
        );
      })}
      {typing && <TypingIndicator />}
      <div ref={end} />
    </Stack>
  );
}

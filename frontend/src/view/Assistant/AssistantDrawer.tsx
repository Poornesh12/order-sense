import AddCommentOutlined from '@mui/icons-material/AddCommentOutlined';
import ArrowUpwardRounded from '@mui/icons-material/ArrowUpwardRounded';
import AutoAwesomeRounded from '@mui/icons-material/AutoAwesomeRounded';
import CloseRounded from '@mui/icons-material/CloseRounded';
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded';
import HistoryRounded from '@mui/icons-material/HistoryRounded';
import StopRounded from '@mui/icons-material/StopRounded';
import {
  Alert,
  Box,
  Button,
  Drawer,
  IconButton,
  InputBase,
  LinearProgress,
  ListItemText,
  Menu,
  MenuItem,
  Tooltip,
  Typography,
} from '@mui/material';
import { type KeyboardEvent, useEffect, useState } from 'react';

import { useAppDispatch, useAppSelector, useCurrentUser } from '../../hooks/store';
import {
  clearError,
  deleteConversation,
  loadConversations,
  loadStatus,
  openConversation,
  sendMessage,
  startNewChat,
  stopTurn,
  toggleAssistant,
} from '../../redux/reducer/assistantSlice';
import { brand } from '../../styles/theme';
import MessageThread from './MessageThread';

export const ASSISTANT_WIDTH = 460;

const EXAMPLES = [
  'Which locations still need orders for the next delivery?',
  "Build tomorrow's order for Atrium Tower from suggestions",
  'Find vegan lunch options',
  'Can I cancel an order after it is placed?',
];

const ERRORS: Record<string, string> = {
  ASSISTANT_DAILY_LIMIT: 'You’ve used all your assistant messages for today.',
  CONVERSATION_BUSY: 'The assistant is still working on your previous message.',
  ASSISTANT_UPSTREAM_ERROR: 'The assistant service didn’t respond. Your message was saved.',
  ASSISTANT_QUOTA_EXHAUSTED:
    'The assistant’s model quota is used up for today. Please try again later.',
  STREAM_INTERRUPTED:
    'The connection dropped. The assistant keeps working; reopen this conversation in a moment to see its answer.',
  NETWORK_ERROR: 'Can’t reach the server.',
};

export default function AssistantDrawer() {
  const dispatch = useAppDispatch();
  const user = useCurrentUser();
  const s = useAppSelector((st) => st.assistant);
  const [text, setText] = useState('');
  const [historyAnchor, setHistoryAnchor] = useState<HTMLElement | null>(null);

  useEffect(() => {
    if (!s.open) return;
    dispatch(loadStatus()).then((r) => {
      if (loadStatus.fulfilled.match(r) && r.payload.enabled) dispatch(loadConversations());
    });
  }, [s.open, dispatch]);

  const send = (value = text) => {
    const v = value.trim();
    if (!v || s.sending) return;
    setText('');
    dispatch(sendMessage(v));
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  const enabled = s.status?.enabled;
  const remaining = s.status ? s.status.daily_limit - s.status.used_today : null;
  const empty = s.messages.length === 0 && !s.sending;

  return (
    <Drawer
      anchor="right"
      open={s.open}
      onClose={() => dispatch(toggleAssistant(false))}
      variant="temporary"
      ModalProps={{ keepMounted: true }}
      slotProps={{
        paper: {
          sx: {
            width: { xs: '100vw', sm: ASSISTANT_WIDTH },
            display: 'flex',
            flexDirection: 'column',
          },
        },
      }}
    >
      <Box
        sx={{
          px: 2,
          py: 1.5,
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          borderBottom: 1,
          borderColor: 'divider',
        }}
      >
        <Box
          sx={{
            width: 32,
            height: 32,
            borderRadius: 2,
            display: 'grid',
            placeItems: 'center',
            bgcolor: brand.navy,
          }}
        >
          <AutoAwesomeRounded sx={{ color: brand.lime, fontSize: 19 }} />
        </Box>
        <Box sx={{ flexGrow: 1, minWidth: 0 }}>
          <Typography sx={{ fontWeight: 700, lineHeight: 1.2 }}>Assistant</Typography>
          <Typography sx={{ fontSize: 12, color: 'text.secondary' }} noWrap>
            {enabled === false
              ? 'Not available'
              : remaining !== null
                ? `${remaining} of ${s.status?.daily_limit} messages left today`
                : ' '}
          </Typography>
        </Box>
        {enabled && (
          <>
            <Tooltip title="Conversations">
              <IconButton
                onClick={(e) => setHistoryAnchor(e.currentTarget)}
                aria-label="Conversations"
              >
                <HistoryRounded />
              </IconButton>
            </Tooltip>
            <Tooltip title="New chat">
              <IconButton onClick={() => dispatch(startNewChat())} aria-label="New chat">
                <AddCommentOutlined />
              </IconButton>
            </Tooltip>
          </>
        )}
        <IconButton onClick={() => dispatch(toggleAssistant(false))} aria-label="Close assistant">
          <CloseRounded />
        </IconButton>
      </Box>
      {s.loading && <LinearProgress />}

      <Menu
        anchorEl={historyAnchor}
        open={!!historyAnchor}
        onClose={() => setHistoryAnchor(null)}
        slotProps={{ paper: { sx: { width: 340, maxHeight: 420 } } }}
      >
        {s.conversations.length === 0 && <MenuItem disabled>No conversations yet</MenuItem>}
        {s.conversations.map((c) => (
          <MenuItem
            key={c.id}
            selected={c.id === s.conversationId}
            onClick={() => {
              setHistoryAnchor(null);
              dispatch(openConversation(c.id));
            }}
          >
            <ListItemText
              primary={c.title}
              secondary={new Date(c.updated_at).toLocaleString()}
              slotProps={{ primary: { noWrap: true } }}
            />
            <IconButton
              size="small"
              aria-label={`Delete ${c.title}`}
              onClick={(e) => {
                e.stopPropagation();
                dispatch(deleteConversation(c.id));
              }}
            >
              <DeleteOutlineRounded fontSize="small" />
            </IconButton>
          </MenuItem>
        ))}
      </Menu>

      <Box sx={{ flexGrow: 1, overflow: 'auto' }}>
        {enabled === false && (
          <Box sx={{ p: 3 }}>
            <Alert severity="info">
              The assistant isn’t set up on this server yet. Everything else in OrderSense works as
              usual. (An administrator needs to add a Gemini API key.)
            </Alert>
          </Box>
        )}
        {enabled && empty && (
          <Box sx={{ p: 3 }}>
            <Typography variant="h6" sx={{ mb: 0.5 }}>
              Hi {user?.full_name.split(' ')[0]} 👋
            </Typography>
            <Typography sx={{ color: 'text.secondary', fontSize: 14.5, mb: 2.5 }}>
              I can find locations and products, build and edit drafts, and answer policy questions.
              I’ll always ask you to confirm before anything is placed or cancelled.
            </Typography>
            <Box sx={{ display: 'grid', gap: 1 }}>
              {EXAMPLES.map((e) => (
                <Button
                  key={e}
                  variant="outlined"
                  color="inherit"
                  onClick={() => send(e)}
                  sx={{
                    justifyContent: 'flex-start',
                    textAlign: 'left',
                    fontWeight: 500,
                    borderColor: 'divider',
                  }}
                >
                  {e}
                </Button>
              ))}
            </Box>
          </Box>
        )}
        {enabled && !empty && (
          <MessageThread
            messages={s.messages}
            actions={s.actions}
            typing={s.sending}
            live={s.live}
            autopilot={s.conversationKind === 'autopilot'}
          />
        )}
      </Box>

      {s.error && (
        <Alert
          severity={s.error.code === 'ASSISTANT_DAILY_LIMIT' ? 'warning' : 'error'}
          sx={{ mx: 2, mb: 1 }}
          onClose={() => dispatch(clearError())}
          action={
            s.error.code === 'ASSISTANT_UPSTREAM_ERROR' && s.lastFailedText ? (
              <Button
                color="inherit"
                size="small"
                onClick={() => {
                  dispatch(clearError());
                  send(s.lastFailedText ?? '');
                }}
              >
                Retry
              </Button>
            ) : undefined
          }
        >
          {ERRORS[s.error.code] ?? s.error.message}
        </Alert>
      )}

      {enabled && (
        <Box sx={{ p: 1.5, borderTop: 1, borderColor: 'divider' }}>
          <Box
            sx={{
              display: 'flex',
              alignItems: 'flex-end',
              gap: 1,
              p: 1,
              pl: 1.75,
              borderRadius: 3,
              border: 1,
              borderColor: 'divider',
              bgcolor: 'background.paper',
              '&:focus-within': { borderColor: 'primary.main' },
            }}
          >
            <InputBase
              multiline
              maxRows={6}
              fullWidth
              placeholder="Ask about orders, products or policies…"
              value={text}
              onChange={(e) => setText(e.target.value.slice(0, 4000))}
              onKeyDown={onKey}
              disabled={s.sending || remaining === 0}
              inputProps={{ 'aria-label': 'Message the assistant' }}
              sx={{ fontSize: 14.5, py: 0.5 }}
            />
            {s.sending ? (
              <Tooltip title={s.stopping ? 'Stopping…' : 'Stop'}>
                <span>
                  <IconButton
                    onClick={() => dispatch(stopTurn())}
                    disabled={s.stopping || !s.live?.turnId}
                    aria-label="Stop"
                    sx={{
                      bgcolor: 'text.primary',
                      color: 'background.paper',
                      '&:hover': { bgcolor: 'text.secondary' },
                      '&.Mui-disabled': {
                        bgcolor: 'action.disabledBackground',
                        color: 'action.disabled',
                      },
                    }}
                  >
                    <StopRounded fontSize="small" />
                  </IconButton>
                </span>
              </Tooltip>
            ) : (
              <IconButton
                onClick={() => send()}
                disabled={!text.trim()}
                aria-label="Send"
                sx={{
                  bgcolor: 'primary.main',
                  color: 'primary.contrastText',
                  '&:hover': { bgcolor: 'primary.dark' },
                  '&.Mui-disabled': { bgcolor: 'action.disabledBackground' },
                }}
              >
                <ArrowUpwardRounded fontSize="small" />
              </IconButton>
            )}
          </Box>
          <Typography sx={{ fontSize: 11, color: 'text.disabled', textAlign: 'center', mt: 0.75 }}>
            The assistant can make mistakes. It never places or cancels orders without your
            confirmation.
          </Typography>
        </Box>
      )}
    </Drawer>
  );
}

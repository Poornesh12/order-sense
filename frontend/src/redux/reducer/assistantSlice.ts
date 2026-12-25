import { createAsyncThunk, createSlice, type PayloadAction } from '@reduxjs/toolkit';

import { urls } from '../../config/config';
import { toApiError, type ApiError, type Envelope, type PageResult } from '../../utils/api';
import { runningLabel } from '../../utils/assistantLabels';
import api from '../../utils/axiosInstance';
import { postStream, type SseEvent } from '../../utils/sse';
import type {
  AssistantStatus,
  ChatMessageRow,
  ConversationSummary,
  LiveTurn,
  PendingAction,
} from '../assistantTypes';

export interface AssistantState {
  open: boolean;
  status: AssistantStatus | null;
  conversations: ConversationSummary[];
  conversationId: string | null;
  conversationKind: 'chat' | 'autopilot';
  messages: ChatMessageRow[];
  actions: PendingAction[];
  sending: boolean;
  /** Streamed preview of the running turn; null when no turn is running. */
  live: LiveTurn | null;
  stopping: boolean;
  loading: boolean;
  error: ApiError | null;
  lastFailedText: string | null;
  /** order_number → time the assistant last changed it (Order Builder reloads on this). */
  changedOrders: Record<string, number>;
}

const initialState: AssistantState = {
  open: false,
  status: null,
  conversations: [],
  conversationId: null,
  conversationKind: 'chat',
  messages: [],
  actions: [],
  sending: false,
  live: null,
  stopping: false,
  loading: false,
  error: null,
  lastFailedText: null,
  changedOrders: {},
};

export const loadStatus = createAsyncThunk('assistant/status', async () => {
  const res = await api.get<Envelope<AssistantStatus>>(urls.assistantStatus());
  return res.data.result;
});

export const loadConversations = createAsyncThunk('assistant/conversations', async () => {
  const res = await api.get<Envelope<PageResult<ConversationSummary>>>(urls.conversations(), {
    params: { page_size: 30 },
  });
  return res.data.result.items;
});

export const openConversation = createAsyncThunk('assistant/open', async (id: string) => {
  const res = await api.get<
    Envelope<ConversationSummary & { messages: ChatMessageRow[]; pending_actions: PendingAction[] }>
  >(urls.conversation(id));
  return res.data.result;
});

export const newConversation = createAsyncThunk('assistant/new', async () => {
  const res = await api.post<Envelope<ConversationSummary>>(urls.conversations());
  return res.data.result;
});

export const deleteConversation = createAsyncThunk('assistant/delete', async (id: string) => {
  await api.delete(urls.conversation(id));
  return id;
});

interface TurnResponse {
  turn_id: string;
  status: string;
  messages: ChatMessageRow[];
  pending_actions: PendingAction[];
  changed_orders: string[];
}

function isApiError(e: unknown): e is ApiError {
  return typeof e === 'object' && e !== null && 'code' in e && 'status' in e;
}

/**
 * Sends a message over the streaming endpoint. Progress events update `live` as they arrive; the
 * `turn_finished` event carries the stored rows, which replace the preview.
 */
export const sendMessage = createAsyncThunk<
  TurnResponse & { conversationId: string },
  string,
  { state: { assistant: AssistantState }; rejectValue: ApiError }
>('assistant/send', async (text, { getState, dispatch, rejectWithValue }) => {
  let id = getState().assistant.conversationId;
  try {
    if (!id) {
      id = (await dispatch(newConversation()).unwrap()).id;
    }
    const outcome: { finished?: TurnResponse; error?: ApiError } = {};
    await postStream(urls.conversationStream(id), { text }, (e) => {
      if (e.event === 'turn_finished') outcome.finished = e.data as TurnResponse;
      else if (e.event === 'error') {
        const d = e.data as { code: string; message: string; details?: Record<string, unknown> };
        outcome.error = { status: 0, code: d.code, message: d.message, details: d.details ?? {} };
      } else dispatch(streamEvent(e));
    });
    if (outcome.error) return rejectWithValue(outcome.error);
    if (!outcome.finished) {
      return rejectWithValue({
        status: 0,
        code: 'STREAM_INTERRUPTED',
        message: 'The connection dropped before the answer finished.',
        details: {},
      });
    }
    return { ...outcome.finished, conversationId: id };
  } catch (err) {
    return rejectWithValue(isApiError(err) ? err : toApiError(err));
  }
});

/** Ask the running turn to stop (it stops before its next step or write; a started write finishes). */
export const stopTurn = createAsyncThunk<void, void, { state: { assistant: AssistantState } }>(
  'assistant/stop',
  async (_, { getState }) => {
    const turnId = getState().assistant.live?.turnId;
    if (!turnId) return;
    try {
      await api.post(urls.turnCancel(turnId));
    } catch {
      // TURN_NOT_RUNNING: it finished on its own meanwhile.
    }
  },
);

export const sendFeedback = createAsyncThunk<
  { messageId: number; rating: 'up' | 'down' },
  { messageId: number; rating: 'up' | 'down'; comment?: string },
  { rejectValue: ApiError }
>('assistant/feedback', async ({ messageId, rating, comment }, { rejectWithValue }) => {
  try {
    await api.post(urls.messageFeedback(messageId), { rating, comment: comment || null });
    return { messageId, rating };
  } catch (err) {
    return rejectWithValue(toApiError(err));
  }
});

export const decideAction = createAsyncThunk<
  PendingAction,
  { id: string; decision: 'confirm' | 'reject' },
  { state: { assistant: AssistantState }; rejectValue: ApiError }
>('assistant/decide', async ({ id, decision }, { getState, dispatch, rejectWithValue }) => {
  try {
    const url = decision === 'confirm' ? urls.actionConfirm(id) : urls.actionReject(id);
    const res = await api.post<Envelope<PendingAction>>(url);
    return res.data.result;
  } catch (err) {
    return rejectWithValue(toApiError(err));
  } finally {
    // Reload: the action's final state and the system note were written server-side.
    const conv = getState().assistant.conversationId;
    if (conv) dispatch(openConversation(conv));
  }
});

const slice = createSlice({
  name: 'assistant',
  initialState,
  reducers: {
    toggleAssistant(state, action: { payload: boolean | undefined }) {
      state.open = action.payload ?? !state.open;
    },
    startNewChat(state) {
      state.conversationId = null;
      state.conversationKind = 'chat';
      state.messages = [];
      state.actions = [];
      state.error = null;
    },
    clearError(state) {
      state.error = null;
    },
    streamEvent(state, { payload: e }: PayloadAction<SseEvent>) {
      const live = state.live;
      if (!live) return;
      const d = e.data as Record<string, unknown>;
      switch (e.event) {
        case 'turn_started': {
          live.turnId = d.turn_id as string;
          const stored = d.user_message as ChatMessageRow;
          state.messages = state.messages.map((m) => (m.pending ? stored : m));
          break;
        }
        case 'step_started':
          live.step = d.step as number;
          live.text = '';
          break;
        case 'text_delta':
          live.text += d.text as string;
          break;
        case 'tool_call_started':
          live.tools.push({
            key: `${d.step as number}-${d.call_id as string}`,
            callId: d.call_id as string,
            name: d.name as string,
            label: runningLabel(d.name as string),
            status: 'running',
          });
          break;
        case 'tool_call_finished': {
          const key = `${d.step as number}-${d.call_id as string}`;
          const tool = live.tools.find((t) => t.key === key);
          if (tool) {
            tool.status = d.ok ? 'ok' : 'failed';
            tool.label = d.summary as string;
          }
          break;
        }
        case 'pending_action': {
          const action = d.action as PendingAction;
          state.actions = state.actions.filter((a) => a.id !== action.id).concat(action);
          break;
        }
      }
    },
  },
  extraReducers: (b) => {
    b.addCase(loadStatus.fulfilled, (s, { payload }) => {
      s.status = payload;
    })
      .addCase(loadConversations.fulfilled, (s, { payload }) => {
        s.conversations = payload;
      })
      .addCase(openConversation.pending, (s) => {
        s.loading = true;
      })
      .addCase(openConversation.fulfilled, (s, { payload }) => {
        s.loading = false;
        s.conversationId = payload.id;
        s.conversationKind = payload.kind ?? 'chat';
        s.messages = payload.messages;
        s.actions = payload.pending_actions;
        s.error = null;
      })
      .addCase(openConversation.rejected, (s) => {
        s.loading = false;
      })
      .addCase(newConversation.fulfilled, (s, { payload }) => {
        s.conversationId = payload.id;
        s.conversations = [payload, ...s.conversations];
      })
      .addCase(deleteConversation.fulfilled, (s, { payload }) => {
        s.conversations = s.conversations.filter((c) => c.id !== payload);
        if (s.conversationId === payload) {
          s.conversationId = null;
          s.messages = [];
          s.actions = [];
        }
      })
      .addCase(sendMessage.pending, (s, { meta }) => {
        s.sending = true;
        s.stopping = false;
        s.live = { turnId: null, step: 0, text: '', tools: [] };
        s.error = null;
        s.messages.push({
          id: `pending-${meta.requestId}`,
          turn_id: null,
          role: 'user',
          text: meta.arg,
          created_at: new Date().toISOString(),
          refs: [],
          pending: true,
        });
      })
      .addCase(sendMessage.fulfilled, (s, { payload }) => {
        s.sending = false;
        s.live = null;
        s.stopping = false;
        s.lastFailedText = null;
        s.messages = s.messages
          .filter((m) => !m.pending && (!payload.turn_id || m.turn_id !== payload.turn_id))
          .concat(payload.messages);
        const fresh = new Set(payload.pending_actions.map((a) => a.id));
        s.actions = s.actions.filter((a) => !fresh.has(a.id)).concat(payload.pending_actions);
        const t = Date.now();
        payload.changed_orders.forEach((n) => (s.changedOrders[n] = t));
        if (s.status) s.status.used_today += 1;
        const conv = s.conversations.find((c) => c.id === payload.conversationId);
        const userText = payload.messages.find((m) => m.role === 'user')?.text ?? '';
        if (conv && conv.title === 'New conversation') conv.title = userText.slice(0, 60).trim();
      })
      .addCase(sendMessage.rejected, (s, { payload, meta }) => {
        s.sending = false;
        s.live = null;
        s.stopping = false;
        s.error = payload ?? {
          status: 0,
          code: 'UNKNOWN',
          message: 'Something went wrong',
          details: {},
        };
        s.lastFailedText = meta.arg;
        // Upstream errors keep the user message server-side; others don't. Keep it visible either way.
        s.messages = s.messages.map((m) => (m.pending ? { ...m, pending: false } : m));
      })
      .addCase(stopTurn.pending, (s) => {
        s.stopping = true;
      })
      .addCase(sendFeedback.fulfilled, (s, { payload }) => {
        const m = s.messages.find((x) => x.id === payload.messageId);
        if (m) m.feedback = payload.rating;
      })
      .addCase(decideAction.fulfilled, (s, { payload }) => {
        s.actions = s.actions.map((a) => (a.id === payload.id ? payload : a));
        const t = Date.now();
        if (payload.items)
          payload.items
            .filter((i) => i.result?.status === 'CONFIRMED')
            .forEach((i) => (s.changedOrders[i.order_number] = t));
        else if (payload.status === 'CONFIRMED') s.changedOrders[payload.summary.order_number] = t;
      });
  },
});

export const { toggleAssistant, startNewChat, clearError, streamEvent } = slice.actions;
export default slice.reducer;

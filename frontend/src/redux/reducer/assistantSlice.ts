import { createAsyncThunk, createSlice } from '@reduxjs/toolkit';

import { urls } from '../../config/config';
import { toApiError, type ApiError, type Envelope, type PageResult } from '../../utils/api';
import api from '../../utils/axiosInstance';
import type {
  AssistantStatus,
  ChatMessageRow,
  ConversationSummary,
  PendingAction,
} from '../assistantTypes';

export interface AssistantState {
  open: boolean;
  status: AssistantStatus | null;
  conversations: ConversationSummary[];
  conversationId: string | null;
  messages: ChatMessageRow[];
  actions: PendingAction[];
  sending: boolean;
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
  messages: [],
  actions: [],
  sending: false,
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
    const res = await api.post<Envelope<TurnResponse>>(urls.conversationMessages(id), { text });
    return { ...res.data.result, conversationId: id };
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
      state.messages = [];
      state.actions = [];
      state.error = null;
    },
    clearError(state) {
      state.error = null;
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
        s.lastFailedText = null;
        s.messages = s.messages.filter((m) => !m.pending).concat(payload.messages);
        s.actions = s.actions.concat(payload.pending_actions);
        const t = Date.now();
        payload.changed_orders.forEach((n) => (s.changedOrders[n] = t));
        if (s.status) s.status.used_today += 1;
        const conv = s.conversations.find((c) => c.id === payload.conversationId);
        const userText = payload.messages.find((m) => m.role === 'user')?.text ?? '';
        if (conv && conv.title === 'New conversation') conv.title = userText.slice(0, 60).trim();
      })
      .addCase(sendMessage.rejected, (s, { payload, meta }) => {
        s.sending = false;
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
      .addCase(decideAction.fulfilled, (s, { payload }) => {
        s.actions = s.actions.map((a) => (a.id === payload.id ? payload : a));
        if (payload.status === 'CONFIRMED')
          s.changedOrders[payload.summary.order_number] = Date.now();
      });
  },
});

export const { toggleAssistant, startNewChat, clearError } = slice.actions;
export default slice.reducer;

export interface Ref {
  type: 'order' | 'location' | 'product' | 'pending_action' | 'memory';
  code: string;
  label: string;
  key: string;
}

export interface ChatMessageRow {
  id: number | string;
  turn_id: string | null;
  role: 'user' | 'assistant' | 'tool' | 'system_note';
  text: string | null;
  created_at: string;
  refs: Ref[];
  tool_name?: string;
  ok?: boolean;
  tool_calls?: string[];
  feedback?: 'up' | 'down' | null;
  pending?: boolean; // optimistic, not yet saved
}

/** A tool call shown live while a streamed turn runs. */
export interface LiveTool {
  /** step + call id: providers may reuse call ids across steps. */
  key: string;
  callId: string;
  name: string;
  label: string;
  status: 'running' | 'ok' | 'failed';
}

/** The streamed preview of the running turn (replaced by the stored rows when it finishes). */
export interface LiveTurn {
  turnId: string | null;
  step: number;
  text: string;
  tools: LiveTool[];
}

export interface ActionSummary {
  order_number: string;
  location: { code: string; name: string };
  delivery_date: string;
  cutoff_at: string;
  total_quantity: number;
  total_amount: string;
  lines: { sku: string; name: string; quantity: number; line_amount: string }[];
  reason: string | null;
}

export interface BatchItem {
  order_id: string;
  order_number: string;
  order_version: number;
  location: { code: string; name: string };
  delivery_date: string;
  cutoff_at: string;
  line_count: number;
  total_quantity: number;
  total_amount: string;
  review: 'ok' | 'adjusted' | 'needs_attention' | 'not_reviewed' | null;
  notes: string[];
  result: { status: 'CONFIRMED' | 'STALE' | 'FAILED'; code?: string; message?: string } | null;
}

export interface BatchSummary {
  count: number;
  total_quantity: number;
  total_amount: string;
  currency: string;
  delivery_dates: string[];
  earliest_cutoff_at: string;
  needs_attention: number;
}

export interface ProposalSummary {
  order_number: string;
  order_status: string;
  location: { code: string; name: string };
  delivery_date: string;
  cutoff_at: string;
  rationale: string;
  diff: { sku: string; name: string; from: number; to: number }[];
  manual: boolean;
  total_before: string;
  total_after: string;
}

export interface PendingAction {
  id: string;
  action_type: 'PLACE_ORDER' | 'CANCEL_ORDER' | 'PLACE_ORDERS' | 'UPDATE_DRAFT';
  status: 'PENDING' | 'CONFIRMED' | 'REJECTED' | 'EXPIRED' | 'STALE' | 'FAILED' | 'PARTIAL';
  /** ActionSummary for single-order actions; BatchSummary for PLACE_ORDERS. */
  summary: ActionSummary;
  expires_at: string;
  result: {
    code?: string;
    message?: string;
    order_number?: string;
    status?: string;
    placed?: number;
    not_placed?: number;
  } | null;
  created_at: string;
  order_id: string | null;
  items?: BatchItem[] | null;
  created_by_trigger?: string | null;
}

export interface ConversationSummary {
  id: string;
  title: string;
  kind?: 'chat' | 'autopilot';
  created_at: string;
  updated_at: string;
}

export interface AssistantStatus {
  enabled: boolean;
  model: string | null;
  daily_limit: number;
  used_today: number;
}

export type TurnStatus =
  'RUNNING' | 'COMPLETED' | 'STEP_LIMIT' | 'FAILED' | 'CANCELLED' | 'BUDGET_EXCEEDED';

/** Admin → Assistant Turns list row. */
export interface AdminTurnRow {
  id: string;
  conversation_id: string;
  user: { id: number; full_name: string; email: string } | null;
  status: TurnStatus;
  error_code: string | null;
  steps: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  model: string;
  prompt_version: string;
  toolset_version: string | null;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  question: string;
  feedback: { up: number; down: number; comment: string | null };
}

export interface TimelineToolCall {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  error_code: string | null;
  result: Record<string, unknown> | null;
  label: string | null;
  duration_ms: number | null;
}

export interface TimelineStep {
  step: number | null;
  message_id: number;
  started_at: string | null;
  duration_ms: number | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  text: string | null;
  tool_calls: TimelineToolCall[];
  synthetic: boolean;
}

export interface TurnTimeline extends AdminTurnRow {
  conversation_title: string | null;
  cancel_requested_at: string | null;
  user_message: string;
  final_reply: string | null;
  timeline: TimelineStep[];
  pending_actions: PendingAction[];
  ratings: {
    message_id: number;
    rating: 'up' | 'down';
    comment: string | null;
    user: { id: number; full_name: string };
    created_at: string;
  }[];
}

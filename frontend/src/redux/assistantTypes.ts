export interface Ref {
  type: 'order' | 'location' | 'product' | 'pending_action';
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

export interface PendingAction {
  id: string;
  action_type: 'PLACE_ORDER' | 'CANCEL_ORDER';
  status: 'PENDING' | 'CONFIRMED' | 'REJECTED' | 'EXPIRED' | 'STALE' | 'FAILED';
  summary: ActionSummary;
  expires_at: string;
  result: { code?: string; message?: string; order_number?: string; status?: string } | null;
  created_at: string;
  order_id: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface AssistantStatus {
  enabled: boolean;
  model: string | null;
  daily_limit: number;
  used_today: number;
}

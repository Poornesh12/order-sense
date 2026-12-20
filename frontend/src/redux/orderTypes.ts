export interface Ref {
  id: number;
  code: string;
  name: string;
}

export type OrderStatus = 'DRAFT' | 'PLACED' | 'CANCELLED';
export type PublishStatus = 'NOT_APPLICABLE' | 'PENDING' | 'PUBLISHED' | 'FAILED';

export interface Location {
  id: number;
  code: string;
  name: string;
  address: string;
  delivery_notes: string;
  route: Ref;
  account: Ref;
  menu: Ref;
  delivery_weekdays: number[];
  cutoff_days_before: number;
  cutoff_time: string;
}

export interface DeliveryDate {
  delivery_date: string;
  weekday: string;
  cutoff_at: string;
  cutoff_passed: boolean;
  order: { id: string; order_number: string; status: OrderStatus } | null;
}

export interface MenuItem {
  product_id: number;
  sku: string;
  name: string;
  description: string;
  category: string;
  unit: string;
  allergens: string[];
  unit_price: string;
  min_qty: number | null;
  max_qty: number | null;
  par_qty: number | null;
  is_available: boolean;
}

export interface Menu {
  location: { id: number; code: string; name: string };
  categories: string[];
  items: MenuItem[];
}

export interface SuggestionItem {
  product_id: number;
  sku: string;
  name: string;
  quantity: number;
  basis: 'history' | 'par' | 'none';
  history: number[];
}

export interface OrderLine {
  product_id: number;
  sku: string;
  name: string;
  category: string;
  unit: string;
  quantity: number;
  unit_price: string;
  line_amount: string;
  suggested_qty: number | null;
}

export interface OrderSummary {
  id: string;
  order_number: string;
  status: OrderStatus;
  delivery_date: string;
  delivery_location: { id: number; code: string; name: string };
  route: Ref;
  total_quantity: number;
  total_amount: string;
  line_count: number;
  version: number;
  cutoff_at: string;
  cutoff_passed: boolean;
  publish_status: PublishStatus;
  created_by: string;
  created_source: string;
  updated_at: string;
  placed_at: string | null;
}

export interface Order extends OrderSummary {
  notes: string | null;
  currency: string;
  account: Ref;
  lines: OrderLine[];
  placed_by: string | null;
  placed_source: string | null;
  published_at: string | null;
  cancelled_at: string | null;
  cancelled_by: string | null;
  cancel_reason: string | null;
  created_at: string;
  allowed_actions: {
    can_edit: boolean;
    can_place: boolean;
    can_cancel: boolean;
    can_delete: boolean;
  };
}

export interface TimelineItem {
  at: string;
  kind: string;
  label: string;
  user: string | null;
  source: string;
  details: Record<string, unknown>;
}

export interface MissingOrder {
  delivery_location: { id: number; code: string; name: string };
  route: Ref;
  cutoff_at: string;
  seconds_left: number;
  draft: { id: string; order_number: string; total_quantity: number } | null;
}

export interface Alert {
  id: number;
  type: string;
  severity: 'low' | 'medium' | 'high';
  title: string;
  message: string;
  entity_type: string;
  entity_id: string;
  created_at: string;
  resolved_at: string | null;
}

export interface OutboxEventRow {
  id: string;
  event_type: string;
  status: 'PENDING' | 'PUBLISHED' | 'FAILED';
  attempts: number;
  last_error: string | null;
  order_id: string;
  order_number: string | null;
  location: string | null;
  created_at: string;
  next_attempt_at: string;
  published_at: string | null;
  payload?: Record<string, unknown>;
}

/** What a tool chip says while the tool runs (the server sends the finished label). */
const RUNNING: Record<string, string> = {
  list_delivery_locations: 'Looking up locations',
  get_delivery_dates: 'Checking delivery dates',
  get_location_menu: 'Reading the menu',
  search_products: 'Searching products',
  get_suggestions: 'Checking suggestions',
  list_orders: 'Listing orders',
  get_order: 'Opening order',
  get_missing_orders: 'Checking missing orders',
  get_order_insights: 'Looking at insights',
  search_knowledge_base: 'Searching policies',
  create_draft_order: 'Creating draft',
  update_draft_lines: 'Updating draft',
  copy_previous_order: 'Copying previous order',
  request_place_order: 'Preparing confirmation',
  request_cancel_order: 'Preparing confirmation',
  build_route_drafts: 'Building route drafts',
  request_place_orders: 'Preparing batch confirmation',
  propose_draft_update: 'Proposing draft changes',
  save_memory: 'Saving preference',
  forget_memory: 'Forgetting preference',
};

export function runningLabel(tool: string): string {
  return `${RUNNING[tool] ?? tool.replace(/_/g, ' ')}…`;
}

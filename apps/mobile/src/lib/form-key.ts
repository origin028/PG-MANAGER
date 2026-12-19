/** One per opened money form, sent as idempotency_key: a double tap or a retry is then recorded once. */
export const newFormKey = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

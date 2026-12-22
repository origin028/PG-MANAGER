/** Version of the Privacy Policy and Terms. The app sends it with ID photos and the server stores it
 * with the time the resident agreed. Keep it equal to POLICY_VERSION in apps/mobile/src/lib/legal.ts,
 * and bump both whenever either page changes. */
export const POLICY_VERSION = "2026-12-draft";
export const POLICY_UPDATED = "December 2026";

/** Placeholders a lawyer and the business must fill in before launch. Shown highlighted on the pages. */
export const PLACEHOLDER = {
  company: "[COMPANY LEGAL NAME]",
  address: "[REGISTERED ADDRESS]",
  email: "[CONTACT EMAIL]",
  phone: "[CONTACT PHONE]",
  officer: "[GRIEVANCE OFFICER NAME]",
  retention: "[RETENTION PERIOD]",
  city: "[CITY FOR COURTS]",
} as const;

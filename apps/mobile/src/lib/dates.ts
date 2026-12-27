export const DAYS = ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"] as const;
export const todayKey = () => DAYS[new Date().getDay()];
/** The business runs on India time: a payment at 00:57 on 27 Dec is dated 27 Dec, wherever the phone is. */
export const TZ = "Asia/Kolkata";
/** A plain date ("YYYY-MM-DD") as it is; a timestamp as its day in India. Returns "YYYY-MM-DD" or null. */
export const indiaDay = (d?: string | null): string | null => {
  if (!d) return null;
  const s = String(d);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const dt = new Date(s);
  if (Number.isNaN(dt.getTime())) return /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(0, 10) : null;
  // en-CA formats as YYYY-MM-DD.
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(dt);
};
export const fmtDate = (d?: string | null) => {
  const day = indiaDay(d);
  return day ? new Date(`${day}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "-";
};
/** Formats an ISO date ("YYYY-MM-DD" or ISO timestamp) as "DD/MM/YYYY", timestamps in India time. */
export const fmtDateDMY = (d?: string | null) => {
  const m = indiaDay(d)?.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  return m ? `${m[3]}/${m[2]}/${m[1]}` : "-";
};
export const greeting = () => {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
};
export const monthName = (ym?: string) => (ym ? new Date(`${ym}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" }) : "");
/** Today on the phone's own clock, "YYYY-MM-DD". (toISOString gives yesterday until 5:30 am in India.) */
export const localToday = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

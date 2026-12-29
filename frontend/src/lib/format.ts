const DEFAULT_ZONE = "Asia/Dubai";
let zone = DEFAULT_ZONE;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/**
 * The signed-in person's time zone, set from GET /auth/me before any data is asked for, so no time is ever shown in
 * another zone first. None sent, or one this browser does not know: Dubai.
 */
export function setTimeZone(name: string | undefined) {
  zone = DEFAULT_ZONE;
  if (!name) return;
  try {
    new Intl.DateTimeFormat("en-GB", { timeZone: name });
    zone = name;
  } catch {
    /* a name only the server knows */
  }
}

export const browserTimeZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

/** "Dubai time", "Buenos Aires time": how the person's zone is named in running text. */
export const zoneLabel = () => `${zone.split("/").pop()!.replaceAll("_", " ")} time`;

/** Time of day as said in a sentence, "12:00 PM". */
export function clockTime(ts: string): string {
  return new Intl.DateTimeFormat("en-US", { timeZone: zone, hour: "numeric", minute: "2-digit" }).format(new Date(ts));
}

/** "2026-11-10" -> "10 Nov 2026" (no timezone shift for plain dates). */
export function formatDate(d: string | null | undefined): string {
  if (!d) return "—";
  const [y, m, day] = d.slice(0, 10).split("-").map(Number);
  return `${day} ${MONTHS[m - 1]} ${y}`;
}

/** ISO timestamp -> "25 Nov 2026, 14:27" in the person's zone. */
export function formatDateTime(ts: string | null | undefined): string {
  if (!ts) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: zone,
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(ts));
}

// Same cleanup as backend textclean.tidy: invisible padding and separator rows out, for display only.
const INVISIBLE = /[\p{Cf}͏­ᅟᅠㅤﾠ]/gu;
const SEPARATORS = /[-=_*~#]{3,}/g;

/** Stored text made presentable (the database value is not changed). */
export function tidy(text: string | null | undefined): string {
  if (!text) return "";
  return text
    .replace(INVISIBLE, "")
    .replace(SEPARATORS, " ")
    .replace(/\s+/g, " ")
    .replace(/^[\s\-–—·|]+|[\s\-–—·|]+$/g, "");
}

/** Today's date (YYYY-MM-DD) where the person is. */
export function todayLocal(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: zone }).format(new Date());
}

/** "just now", "5 min ago", "3 h ago", "2 d ago", then a date. For timestamps already in the past. */
export function relativeTime(ts: string, now: number = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(ts).getTime()) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  if (d < 7) return `${d} d ago`;
  return formatDate(dayKey(ts));
}

/** Local day key "YYYY-MM-DD" and a friendly heading for it. */
export function dayKey(ts: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: zone }).format(new Date(ts));
}

export function dayHeading(key: string, todayKey: string = todayLocal()): string {
  if (key === todayKey) return "Today";
  const y = new Date(`${todayKey}T00:00:00Z`);
  y.setUTCDate(y.getUTCDate() - 1);
  if (key === y.toISOString().slice(0, 10)) return "Yesterday";
  const d = new Date(`${key}T00:00:00Z`);
  return new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "short", timeZone: "UTC" }).format(d);
}

/** Time of day, "14:27". */
export function timeOfDay(ts: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(ts));
}

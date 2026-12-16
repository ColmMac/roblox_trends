const DASH = "–";
const MINUS = "−";

const compactFormat = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

export function compact(n: number | null): string {
  return n === null ? DASH : compactFormat.format(n);
}

/** `n` is already a percentage. With `signed`, a direction is always shown as + or −. */
export function pct(n: number | null, signed = false): string {
  if (n === null) return DASH;
  const magnitude = Math.abs(n).toFixed(1);
  const isZero = Number(magnitude) === 0;
  let sign = "";
  if (!isZero && n < 0) sign = MINUS;
  else if (!isZero && signed) sign = "+";
  return `${sign}${magnitude}%`;
}

/** `n` is a raw fraction, shown as a percentage with enough digits for tiny values. */
export function ratio(n: number | null): string {
  if (n === null) return DASH;
  if (n === 0) return "0%";
  const percent = n * 100;
  if (percent < 0.0001) return "<0.0001%";
  return `${percent.toFixed(percent >= 1 ? 2 : 4)}%`;
}

/** Time elapsed since `iso` as a single unit, e.g. "12m". */
export function age(iso: string | null, now: number = Date.now()): string {
  if (iso === null) return DASH;
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return DASH;
  const seconds = Math.max(0, Math.floor((now - then) / 1000));
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h`;
  const days = Math.floor(seconds / 86_400);
  if (days < 30) return `${days}d`;
  if (days < 365) return `${Math.floor(days / 30)}mo`;
  return `${Math.floor(days / 365)}y`;
}

export function relativeTime(iso: string | null, now: number = Date.now()): string {
  const elapsed = age(iso, now);
  if (elapsed === DASH) return DASH;
  return elapsed.endsWith("s") ? "just now" : `${elapsed} ago`;
}

/** Local clock time, with the weekday when it is not today. */
export function clockTime(iso: string, now: number = Date.now()): string {
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date(now).toDateString();
  return date.toLocaleTimeString([], { weekday: sameDay ? undefined : "short", hour: "2-digit", minute: "2-digit" });
}

export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString();
}

export function integer(n: number): string {
  return n.toLocaleString("en-US");
}

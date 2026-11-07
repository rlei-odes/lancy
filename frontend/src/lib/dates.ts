/** Dates in the Swiss format (31.12.2026, 14:05) whatever the UI language: one
 *  format for the whole deployment, set here. */

const DATE_LOCALE = "de-CH";

const DAY = { day: "2-digit", month: "2-digit", year: "numeric" } as const;
const date = new Intl.DateTimeFormat(DATE_LOCALE, DAY);
const seconds = new Intl.DateTimeFormat(DATE_LOCALE, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const time = new Intl.DateTimeFormat(DATE_LOCALE, { hour: "2-digit", minute: "2-digit" });
const dayMonth = new Intl.DateTimeFormat(DATE_LOCALE, { day: "2-digit", month: "2-digit" });

/** A timestamp, or a calendar day (YYYY-MM-DD, taken as local, not UTC). */
const parse = (iso: string) => new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T00:00:00` : iso);

export const formatDate = (iso: string) => date.format(parse(iso));
/** 31.12.2026 14:05:09, without the comma Intl puts between date and time. */
export const formatDateTime = (iso: string) => `${date.format(parse(iso))} ${seconds.format(parse(iso))}`;

/** Time of day for today, day and month for this year, the full date before. */
export function formatWhen(iso: string, now: Date = new Date()): string {
    const d = parse(iso);
    if (d.toDateString() === now.toDateString()) return time.format(d);
    return d.getFullYear() === now.getFullYear() ? dayMonth.format(d) : date.format(d);
}

/** A typed date (31.12.2026, also 1.2.2026) as YYYY-MM-DD; null when it is no valid day. */
export function parseDate(text: string): string | null {
    const m = text.trim().match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/);
    if (!m) return null;
    const [day, month, year] = [Number(m[1]), Number(m[2]), Number(m[3])];
    const d = new Date(year, month - 1, day);
    if (d.getFullYear() !== year || d.getMonth() !== month - 1 || d.getDate() !== day) return null;
    return `${m[3]}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

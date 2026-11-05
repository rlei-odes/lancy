import { Conversation } from "@/lib/api";

export type PeriodLabels = { today: string; yesterday: string; previous7Days: string; previous30Days: string };

const DAY_MS = 24 * 60 * 60 * 1000;

/** Groups conversations by their last turn into today, yesterday, the
 *  previous 7 and 30 days, then months of this year, then years; newest
 *  group first, empty groups left out. Days are calendar days in local time. */
export function groupByPeriod(
    conversations: Conversation[],
    labels: PeriodLabels,
    locale: string,
    now: Date = new Date(),
): { label: string; conversations: Conversation[] }[] {
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const monthName = new Intl.DateTimeFormat(locale, { month: "long" });

    const periodOf = (date: Date): string => {
        const startOfDay = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
        const daysAgo = Math.round((startOfToday - startOfDay) / DAY_MS);
        if (daysAgo <= 0) return labels.today;
        if (daysAgo === 1) return labels.yesterday;
        if (daysAgo <= 7) return labels.previous7Days;
        if (daysAgo <= 30) return labels.previous30Days;
        if (date.getFullYear() === now.getFullYear()) return monthName.format(date);
        return String(date.getFullYear());
    };

    const groups = new Map<string, Conversation[]>();
    for (const c of [...conversations].sort((a, b) => b.updated_at.localeCompare(a.updated_at))) {
        const label = periodOf(new Date(c.updated_at));
        groups.set(label, [...(groups.get(label) ?? []), c]);
    }
    return [...groups.entries()].map(([label, items]) => ({ label, conversations: items }));
}

/** Time of day for today's conversations, the date for older ones (the year only when it differs). */
export function formatWhen(iso: string, locale: string, now: Date = new Date()): string {
    const date = new Date(iso);
    if (date.toDateString() === now.toDateString()) return date.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
    return date.toLocaleDateString(locale, {
        day: "numeric",
        month: "short",
        ...(date.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}),
    });
}

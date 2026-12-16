export type PeriodLabels = { today: string; yesterday: string; previous7Days: string; previous30Days: string };

const DAY_MS = 24 * 60 * 60 * 1000;

/** Groups conversations (and saved searches) by their last use into today, yesterday, the
 *  previous 7 and 30 days, then months of this year, then years; newest
 *  group first, empty groups left out. Days are calendar days in local time. */
export function groupByPeriod<T extends { updated_at: string }>(
    conversations: T[],
    labels: PeriodLabels,
    locale: string,
    now: Date = new Date(),
): { label: string; conversations: T[] }[] {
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

    const groups = new Map<string, T[]>();
    for (const c of [...conversations].sort((a, b) => b.updated_at.localeCompare(a.updated_at))) {
        const label = periodOf(new Date(c.updated_at));
        groups.set(label, [...(groups.get(label) ?? []), c]);
    }
    return [...groups.entries()].map(([label, items]) => ({ label, conversations: items }));
}

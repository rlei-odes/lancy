import { EntityTimelineEvent } from "@/lib/api";

/** Numbers in the Swiss format (88’000), as the dates are. */
const number = new Intl.NumberFormat("de-CH", { maximumFractionDigits: 2 });

export const formatQuantity = (quantity: number, unit: string | null) =>
    unit ? `${number.format(quantity)} ${unit}` : number.format(quantity);
export const formatMoney = (value: number, currency: string) => `${currency} ${number.format(value)}`;

/** The sales order each ERP event belongs to, by event ID: the one it references, or the one of an event it shares a
 *  reference with (a replacement batch names the return, the return names the order). */
export function eventOrders(events: EntityTimelineEvent[]): Map<number, string> {
    const orders = new Map<number, string>();
    const byRef = new Map<string, string>();
    const assign = (event: EntityTimelineEvent, order: string) => {
        orders.set(event.id, order);
        // The event's own number leads to its order; what it merely refers to may serve several.
        if (event.external_id && !byRef.has(event.external_id)) byRef.set(event.external_id, order);
    };
    for (const event of events) {
        const order = event.references.find((r) => r.ref_type === "sales_order")?.ref;
        if (order) assign(event, order);
        else if (event.category === "sales_order" && event.external_id) assign(event, event.external_id);
    }
    for (let found = true; found;) {
        found = false;
        for (const event of events) {
            if (orders.has(event.id)) continue;
            const order = event.references.map((r) => byRef.get(r.ref)).find(Boolean);
            if (order) {
                assign(event, order);
                found = true;
            }
        }
    }
    return orders;
}

/** Marks closer together than `gap` as one, so none covers another; `items` with their place, in any order. */
export function clusters<T extends { at: number }>(items: T[], gap: number): { at: number; items: T[] }[] {
    const out: { at: number; items: T[] }[] = [];
    for (const item of [...items].sort((a, b) => a.at - b.at)) {
        const last = out.at(-1);
        if (last && item.at - last.at < gap) last.items.push(item);
        else out.push({ at: item.at, items: [item] });
    }
    return out;
}

/** Every year from `last` down to the first one with an entry, the empty ones included. */
export function yearSpan(years: number[], last: number): number[] {
    if (years.length === 0) return [];
    const [from, to] = [Math.min(...years), Math.max(...years, last)];
    return Array.from({ length: to - from + 1 }, (_, i) => to - i);
}

import { describe, expect, it } from "vitest";
import { EntityTimelineEvent } from "@/lib/api";
import { clusters, eventOrders, formatMoney, formatQuantity, yearSpan } from "@/lib/timeline";

const event = (id: number, external_id: string, category: string, ...refs: [string, string][]) =>
    ({
        id,
        external_id,
        category,
        references: refs.map(([ref, ref_type]) => ({ ref, ref_type, match_mode: "any" })),
    }) as EntityTimelineEvent;

describe("eventOrders", () => {
    it("follows references from a replacement batch over the return to the order", () => {
        const orders = eventOrders([
            event(1, "B-8", "production_batch", ["RMA-1", "rma"]),
            event(2, "RMA-1", "rma", ["SO-1", "sales_order"]),
            event(3, "SO-1", "sales_order"),
            event(4, "SO-2", "sales_order", ["SO-2", "sales_order"]),
            event(5, "DN-9", "delivery", ["LS-1", "delivery"]),
        ]);
        expect([...orders].sort()).toEqual([
            [1, "SO-1"],
            [2, "SO-1"],
            [3, "SO-1"],
            [4, "SO-2"],
        ]);
    });
});

describe("clusters", () => {
    it("joins marks that would cover each other", () => {
        const found = clusters([{ at: 50 }, { at: 1 }, { at: 3 }, { at: 5 }], 3);
        expect(found.map((c) => [c.at, c.items.length])).toEqual([
            [1, 2],
            [5, 1],
            [50, 1],
        ]);
    });
});

describe("yearSpan", () => {
    it("keeps the empty years up to this one", () => {
        expect(yearSpan([2021, 2023], 2025)).toEqual([2025, 2024, 2023, 2022, 2021]);
        expect(yearSpan([2027], 2026)).toEqual([2027]);
        expect(yearSpan([], 2026)).toEqual([]);
    });
});

it("formats amounts the Swiss way", () => {
    // ICU versions differ in which apostrophe they group with.
    expect(formatMoney(88000, "CHF")).toMatch(/^CHF 88['’]000$/);
    expect(formatQuantity(1200.5, "kg")).toMatch(/^1['’]200\.5 kg$/);
    expect(formatQuantity(3, null)).toBe("3");
});

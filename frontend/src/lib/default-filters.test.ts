import { expect, test } from "vitest";
import type { Kb } from "@/lib/api";
import { startFilters } from "@/lib/default-filters";

const kbs: Kb[] = [
    { name: "a", title: "A", default_filters: { document_released_at: { from: "2020-12-26" } } },
    { name: "b", title: "B", default_filters: {} },
];

test("a new inquiry starts with the KB's default period", () => {
    expect(startFilters(kbs, "a")).toEqual({ document_released_at: { from: "2020-12-26" } });
    expect(startFilters(kbs, "b")).toEqual({});
    expect(startFilters(kbs, "gone")).toEqual({});
});

test("the default replaces the period of the inquiry before, and keeps its other filters", () => {
    const kept = { document_type: ["SOP"], document_released_at: { years: [2012] } };
    expect(startFilters(kbs, "a", kept)).toEqual({ document_type: ["SOP"], document_released_at: { from: "2020-12-26" } });
    expect(startFilters(kbs, "b", kept)).toEqual(kept);
});

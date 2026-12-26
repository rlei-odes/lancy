import type { Filters, Kb } from "@/lib/api";

/** The filter a new inquiry in a KB starts with: what its admin chose, on top of `kept` (the filter of the inquiry
 *  before, in the same KB). */
export const startFilters = (kbs: Kb[], kb: string, kept: Filters = {}): Filters => ({
    ...kept,
    ...kbs.find((k) => k.name === kb)?.default_filters,
});

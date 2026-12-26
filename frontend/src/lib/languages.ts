import type { Facet } from "@/lib/api";

type Values = (Facet & { kind: "keyword" })["values"];

/** A detected language is offered by name from this share of a KB's documents on. */
const MIN_SHARE = 0.01;

/** The detected languages to offer by name, the most frequent first, and the rest, offered together: a handful of
 *  documents in each, mostly tables, codes or a few words whose language the detection got wrong. */
export function groupLanguages(values: Values): { named: Values; others: Values } {
    const byCount = [...values].sort((a, b) => b.documents - a.documents);
    const least = byCount.reduce((n, v) => n + v.documents, 0) * MIN_SHARE;
    return { named: byCount.filter((v) => v.documents >= least), others: byCount.filter((v) => v.documents < least) };
}

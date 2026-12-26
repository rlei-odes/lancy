import { expect, test } from "vitest";
import { groupLanguages } from "@/lib/languages";

const values = (counts: Record<string, number>) => Object.entries(counts).map(([value, documents]) => ({ value, documents }));
const codes = (list: { value: string }[]) => list.map((v) => v.value);

test("languages of a few documents in a large KB go together", () => {
    const { named, others } = groupLanguages(values({ af: 1, de: 4832, en: 1556, fr: 100, gcf: 11, gcr: 3, gd: 1, la: 1, lb: 8 }));
    expect(codes(named)).toEqual(["de", "en", "fr"]);
    expect(codes(others)).toEqual(["gcf", "lb", "gcr", "af", "gd", "la"]);
});

test("a small KB keeps every language", () => {
    const { named, others } = groupLanguages(values({ de: 47, en: 17, fr: 6, it: 2 }));
    expect(codes(named)).toEqual(["de", "en", "fr", "it"]);
    expect(others).toEqual([]);
    expect(groupLanguages([])).toEqual({ named: [], others: [] });
});

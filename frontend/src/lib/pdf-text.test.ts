import { describe, expect, it } from "vitest";
import { locate, normalize, overlap, PageText } from "@/lib/pdf-text";

describe("normalize", () => {
    it("keeps letters and digits, case-folded, NFKC, ß as ss", () => {
        expect(normalize("Gemäß ECN-2026/014 ﬁx")).toBe("gemässecn2026014fix");
    });
});

/** A page of 100×100 units where each run is one line, 10 units high. */
const page = (n: number, lines: string[]): PageText => ({
    page: n,
    runs: lines.map((str, i) => ({ str, transform: [1, 0, 0, 1, 0, 90 - i * 20], width: str.length, height: 10 })),
    toPage: (x, y) => [x / 100, 1 - y / 100],
});

describe("locate", () => {
    it("finds every match, also one running onto the next page", () => {
        const pages = [page(1, ["Drehzahl 3000", "Drehzahl"]), page(2, ["3000 min"])];
        const found = locate("Drehzahl 3000", pages);
        expect(found).toHaveLength(2);
        expect([...found[0].keys()]).toEqual([1]);
        expect([...found[1].keys()]).toEqual([1, 2]);
    });
    it("covers only the matched characters' share of a run", () => {
        const [match] = locate("3000", [page(1, ["Drehzahl 3000"])]);
        const [[left, , right]] = match.get(1)!;
        expect(left).toBeGreaterThan(0.08);
        expect(right).toBeLessThanOrEqual(0.14);
    });
    it("ignores quotes shorter than four characters", () => {
        expect(locate("300", [page(1, ["3000"])])).toEqual([]);
    });
});

describe("overlap", () => {
    it("is the area of a match inside the chunk's boxes on the same page", () => {
        const match = new Map([[1, [[0, 0, 0.5, 0.5] as [number, number, number, number]]]]);
        expect(overlap(match, [{ page: 1, box: [0.25, 0.25, 1, 1] }])).toBeCloseTo(0.0625);
        expect(overlap(match, [{ page: 2, box: [0, 0, 1, 1] }])).toBe(0);
    });
});

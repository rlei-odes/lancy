import { describe, expect, it } from "vitest";
import { cut, findSpans } from "@/lib/text-marks";

describe("findSpans", () => {
    it("matches across units, ignoring punctuation, case and ß", () => {
        const units = ["Auslöser:", "8D-2026-007, gemäß ECN"];
        const spans = findSpans("auslöser 8D 2026 007 gemäss", units);
        expect(spans).toEqual(
            new Map([
                [0, [[0, 8]]],
                [1, [[0, 18]]],
            ]),
        );
    });
    it("finds nothing for a short or absent quote", () => {
        expect(findSpans("abc", ["abc"])).toBeNull();
        expect(findSpans("Zahnriemen", ["Keilriemen"])).toBeNull();
    });
    it("counts characters outside the basic plane as two, as String.slice does", () => {
        const spans = findSpans("Härte", ["𝐱 Härte"]);
        expect(spans?.get(0)).toEqual([[3, 8]]);
    });
});

describe("cut", () => {
    it("cuts a text into marked and unmarked pieces, dropping overlaps", () => {
        expect(
            cut("abcdefgh", [
                [4, 6],
                [1, 3],
                [2, 5],
            ]),
        ).toEqual([
            { text: "a", mark: false },
            { text: "bc", mark: true },
            { text: "d", mark: false },
            { text: "ef", mark: true },
            { text: "gh", mark: false },
        ]);
    });
});

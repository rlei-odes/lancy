import { describe, expect, it } from "vitest";
import type { Answer } from "@/lib/api";
import { documents, fileName, marked, pages } from "@/lib/sources";

describe("fileName", () => {
    it("decodes a pushed document's URL-encoded file name", () => {
        expect(fileName("SPEC-1/C/1/Spec%20Rev%C3%A4.pdf")).toBe("Spec Revä.pdf");
    });
    it("keeps a corpus file name with a bare % as it is", () => {
        expect(fileName("sds/de/SDS_NaOH_50%.pdf")).toBe("SDS_NaOH_50%.pdf");
    });
});

describe("pages", () => {
    it("names one page, a range, or none", () => {
        expect(pages({ page_start: 3, page_end: 3 })).toBe("3");
        expect(pages({ page_start: 3, page_end: 5 })).toBe("3–5");
        expect(pages({ page_start: null, page_end: null })).toBeNull();
    });
});

describe("documents", () => {
    it("groups passages by document in first-shown order and counts the cited ones", () => {
        const source = (handle: string, doc: string) => ({ handle, doc }) as Answer["sources"][number];
        const answer = {
            claims: [{ citations: [{ source: "S2", quote: "" }, { source: "S3", quote: "x" }] }],
            sources: [source("S1", "b.pdf"), source("S2", "a.pdf"), source("S3", "b.pdf")],
        } as unknown as Answer;
        expect(documents(answer).map((g) => [g.doc, g.passages.length, g.cited])).toEqual([
            ["b.pdf", 2, 1],
            ["a.pdf", 1, 1],
        ]);
    });
});

describe("marked", () => {
    it("marks verbatim quotes and skips overlapping and too short ones", () => {
        expect(marked("Riemen KS 350 gerissen", ["KS 350", "350 ger", "KS"])).toEqual([
            { text: "Riemen ", quote: false },
            { text: "KS 350", quote: true },
            { text: " gerissen", quote: false },
        ]);
    });
});

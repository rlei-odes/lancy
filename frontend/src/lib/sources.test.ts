import { describe, expect, it } from "vitest";
import type { Answer } from "@/lib/api";
import {
    alsoIn,
    citations,
    citedHandles,
    dmsLinkTarget,
    dmsUrl,
    documents,
    fileName,
    linkHandles,
    marked,
    markedWords,
    missingQuotes,
    pages,
    snippet,
} from "@/lib/sources";

describe("fileName", () => {
    it("decodes a pushed document's URL-encoded file name", () => {
        expect(fileName("SPEC-1/C/1/Spec%20Rev%C3%A4.pdf")).toBe("Spec Revä.pdf");
    });
    it("keeps a corpus file name with a bare % as it is", () => {
        expect(fileName("sds/de/SDS_NaOH_50%.pdf")).toBe("SDS_NaOH_50%.pdf");
    });
});

describe("missingQuotes", () => {
    it("names the quotes not found, by source; an unchecked one is not missing", () => {
        const found = missingQuotes([
            { source: "S1", quote: "a", quote_found: true },
            { source: "S1", quote: "b", quote_found: false },
            { source: "S2", quote: "c", quote_found: true },
            { source: "S3", quote: "d" },
        ]);
        expect([...found]).toEqual([["S1", ["b"]]]);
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
            claims: [
                {
                    citations: [
                        { source: "S2", quote: "" },
                        { source: "S3", quote: "x" },
                    ],
                },
            ],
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

describe("dmsUrl", () => {
    it("links http(s) and a DMS's own scheme, never script", () => {
        expect(dmsUrl({ external_url: "https://dms.corp/doc/4711" })).toBe("https://dms.corp/doc/4711");
        expect(dmsUrl({ external_url: "kdms://doc/4711" })).toBe("kdms://doc/4711");
        for (const bad of ["javascript:alert(1)", "JavaScript:alert(1)", "java\tscript:alert(1)", "data:text/html,x", "https://a b"]) {
            expect(dmsUrl({ external_url: bad })).toBeNull();
        }
        expect(dmsUrl({ external_url: null })).toBeNull();
        expect(dmsUrl({})).toBeNull();
    });

    it("opens http(s) in a new tab, a custom scheme in place", () => {
        expect(dmsLinkTarget("https://dms/x")).toEqual({ target: "_blank", rel: "noopener noreferrer" });
        expect(dmsLinkTarget("kdms://doc/1")).toEqual({});
    });
});

describe("alsoIn", () => {
    it("names each other document once, by title, else by file name", () => {
        expect(
            alsoIn([
                { also_in: [{ doc: "CERT-2/A/1/cert.pdf", doc_title: "Zertifikat KM 200" }, { doc: "x/y/z/other_file.pdf" }] },
                { also_in: [{ doc: "CERT-2/A/1/cert.pdf", doc_title: "Zertifikat KM 200" }] },
                {},
            ]),
        ).toEqual(["Zertifikat KM 200", "other_file.pdf"]);
    });
});

describe("markedWords", () => {
    it("marks whole words in any case, not inside other words", () => {
        expect(markedWords("Flash point: flash-tested, Flashpoint, Härte", ["Flash", "härte"])).toEqual([
            { text: "Flash", quote: true },
            { text: " point: ", quote: false },
            { text: "flash", quote: true },
            { text: "-tested, Flashpoint, ", quote: false },
            { text: "Härte", quote: true },
        ]);
    });
    it("leaves the text alone without words, and escapes them", () => {
        expect(markedWords("a+b", [])).toEqual([{ text: "a+b", quote: false }]);
        expect(markedWords("x a+b y", ["a+b"])).toEqual([
            { text: "x ", quote: false },
            { text: "a+b", quote: true },
            { text: " y", quote: false },
        ]);
    });
});

describe("snippet", () => {
    it("drops the heading lines it starts with, table rules and marks", () => {
        const text = "## Arbeitsanweisung KS 350\n3 Ablauf\n| Teil | Neu |\n|---|---|\n| **Riemen** | 3502-2211 |";
        expect(snippet(text, ["Arbeitsanweisung KS 350", "3 Ablauf"])).toBe("Teil Neu Riemen 3502-2211");
    });
    it("keeps a passage that is only its heading", () => {
        expect(snippet("3 Ablauf", ["3 Ablauf"])).toBe("3 Ablauf");
    });
});

describe("open answer handles", () => {
    it("finds the cited handles once each, in order", () => {
        expect(citedHandles("Neu [S2]. Alt [S1, S2]; [Rev. B] [S10]")).toEqual(["S2", "S1", "S10"]);
    });
    it("links each handle for the renderer, other brackets untouched", () => {
        expect(linkHandles("85 Hz [S2]. Beide [S1, S3]. [Rev. B]")).toBe(
            "85 Hz [S2](#cite-S2). Beide [S1](#cite-S1) [S3](#cite-S3). [Rev. B]",
        );
    });
    it("counts an open answer's handles as citations, without quotes", () => {
        expect([...citations({ claims: [], markdown: "a [S2] b [S1]" }).entries()]).toEqual([
            ["S2", []],
            ["S1", []],
        ]);
    });
});

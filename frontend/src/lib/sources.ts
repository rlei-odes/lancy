import { Answer, Source } from "@/lib/api";

/** A document's file name: `doc` is a corpus path, or DMS ID/revision/version/file for a pushed one.
 *  A pushed one's is URL-encoded; a corpus one's is not and may hold a bare "%" ("NaOH_50%.pdf"). */
export function fileName(doc: string): string {
    const last = doc.split("/").pop() ?? doc;
    try {
        return decodeURIComponent(last);
    } catch {
        return last;
    }
}

export const pages = (s: Pick<Source, "page_start" | "page_end">): string | null =>
    s.page_start == null ? null : s.page_end != null && s.page_end !== s.page_start ? `${s.page_start}–${s.page_end}` : `${s.page_start}`;

/** The handles the answer cites, and the quotes cited from each. */
export function citations(answer: Pick<Answer, "claims"> & { markdown?: string | null }): Map<string, string[]> {
    const out = new Map<string, string[]>();
    for (const claim of answer.claims)
        for (const c of claim.citations) out.set(c.source, [...(out.get(c.source) ?? []), ...(c.quote ? [c.quote] : [])]);
    // An open answer cites by handle in its text, without quotes.
    for (const handle of citedHandles(answer.markdown ?? "")) if (!out.has(handle)) out.set(handle, []);
    return out;
}

// Square brackets that hold source handles only: [S3], [S1, S4] (as lancy.open_answer reads them).
const HANDLES = /\[(S\d+(?:\s*[,;]\s*S\d+)*)\]/g;

/** The handles an open answer's Markdown cites, in order, each once. */
export function citedHandles(markdown: string): string[] {
    const out: string[] = [];
    for (const m of markdown.matchAll(HANDLES)) for (const h of m[1].split(/\s*[,;]\s*/)) if (!out.includes(h)) out.push(h);
    return out;
}

/** A claim's quotes that do not occur in the passage cited for them, by handle; none while the answer is written, as the
 *  quotes are checked when it is complete. */
export function missingQuotes(citations: { source: string; quote?: string; quote_found?: boolean }[]): Map<string, string[]> {
    const out = new Map<string, string[]>();
    for (const c of citations) if (c.quote_found === false) out.set(c.source, [...(out.get(c.source) ?? []), c.quote ?? ""]);
    return out;
}

/** An open answer's Markdown with each cited handle as a link to `#cite-S3`, which the renderer turns into a chip. */
export function linkHandles(markdown: string): string {
    return markdown.replace(HANDLES, (_, group: string) =>
        group
            .split(/\s*[,;]\s*/)
            .map((h) => `[${h}](#cite-${h})`)
            .join(" "),
    );
}

export type DocumentGroup = { doc: string; passages: Source[]; cited: number };

/** The answer's passages by document, in the order their first passage was shown. */
/** A passage's link into the DMS, if it has one: http(s) or the DMS's own scheme (the intake checks it against
 *  EXTERNAL_URL_SCHEMES); never one that runs script, nor one with whitespace or control characters. */
export function dmsUrl(s: { external_url?: string | null }): string | null {
    const url = s.external_url;
    const scheme = url && /^([a-z][a-z0-9+.-]*):[^\s\x00-\x1f\x7f]+$/i.exec(url)?.[1].toLowerCase();
    return scheme && !["javascript", "data", "vbscript"].includes(scheme) ? url : null;
}

/** Link attributes for a DMS link: http(s) in a new tab; a custom scheme in place, so the browser hands it to the
 *  registered handler without leaving an empty tab. */
export function dmsLinkTarget(url: string): { target?: string; rel?: string } {
    return /^https?:/i.test(url) ? { target: "_blank", rel: "noopener noreferrer" } : {};
}

/** The other documents a group's passages are also in (the same file under other document IDs), by name, once each. */
export function alsoIn(passages: { also_in?: { doc: string; doc_title?: string | null }[] }[]): string[] {
    const names = new Map<string, string>();
    for (const p of passages) for (const o of p.also_in ?? []) names.set(o.doc, o.doc_title || fileName(o.doc));
    return [...names.values()];
}

export function documents(answer: Pick<Answer, "sources" | "claims"> & { markdown?: string | null }): DocumentGroup[] {
    const cited = citations(answer);
    const groups = new Map<string, DocumentGroup>();
    for (const s of answer.sources) {
        const g = groups.get(s.doc) ?? { doc: s.doc, passages: [], cited: 0 };
        g.passages.push(s);
        if (cited.has(s.handle)) g.cited += 1;
        groups.set(s.doc, g);
    }
    return [...groups.values()];
}

/** The text cut at the cited quotes, for highlighting; quotes the model
 *  re-punctuated are not found verbatim and stay unmarked. */
export function marked(text: string, quotes: string[]): { text: string; quote: boolean }[] {
    const spans: [number, number][] = [];
    for (const q of quotes) {
        const at = q.length > 3 ? text.indexOf(q) : -1;
        if (at >= 0) spans.push([at, at + q.length]);
    }
    spans.sort((a, b) => a[0] - b[0]);
    const out: { text: string; quote: boolean }[] = [];
    let pos = 0;
    for (const [start, end] of spans) {
        if (start < pos) continue; // overlaps the previous quote
        if (start > pos) out.push({ text: text.slice(pos, start), quote: false });
        out.push({ text: text.slice(start, end), quote: true });
        pos = end;
    }
    if (pos < text.length) out.push({ text: text.slice(pos), quote: false });
    return out;
}

/** The text split around every whole-word occurrence of `words`, any case:
 *  the words the keyword search matched (the probe's `matched_terms`). */
export function markedWords(text: string, words: string[]): { text: string; quote: boolean }[] {
    if (words.length === 0) return [{ text, quote: false }];
    const escaped = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}_])(${escaped.join("|")})(?![\\p{L}\\p{N}_])`, "giu");
    return text
        .split(pattern)
        .map((part, i) => ({ text: part, quote: i % 2 === 1 }))
        .filter((part) => part.text);
}

/** A passage's text as one line of plain words: the title and heading lines it starts with (the card shows the heading),
 *  Markdown's table rules, marks and line breaks gone. */
export const snippet = (text: string, headings: string[]) => {
    const bare = (line: string) => line.replace(/[#*_`]/g, "").trim();
    const known = new Set(headings.map(bare));
    const lines = text.split("\n");
    while (lines.length > 1 && (!bare(lines[0]) || known.has(bare(lines[0])))) lines.shift();
    return lines
        .join("\n")
        .replace(/^\s*\|?[\s:|-]+\|?\s*$/gm, " ")
        .replace(/[|#*_`>]+/g, " ")
        .replace(/\s+/g, " ")
        .trim();
};

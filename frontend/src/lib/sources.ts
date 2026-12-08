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
export function citations(answer: Answer): Map<string, string[]> {
    const out = new Map<string, string[]>();
    for (const claim of answer.claims)
        for (const c of claim.citations) out.set(c.source, [...(out.get(c.source) ?? []), ...(c.quote ? [c.quote] : [])]);
    return out;
}

export type DocumentGroup = { doc: string; passages: Source[]; cited: number };

/** The answer's passages by document, in the order their first passage was shown. */
export function documents(answer: Answer): DocumentGroup[] {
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

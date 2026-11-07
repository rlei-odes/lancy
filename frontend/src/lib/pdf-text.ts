/** Finding a cited quote on rendered PDF pages, for the citation viewer.
 *
 *  Quotes are matched as the backend matches them (lancy.answer.quote_found):
 *  letters and digits only, NFKC, case-folded, ß as ss, so the model's
 *  re-punctuation and the PDF's spacing do not matter. Each normalized
 *  character keeps where it came from (text item, character), so a match
 *  maps back to rectangles on the page. */

/** A pdf.js text item, as far as it is needed here. */
export type TextRun = { str: string; transform: number[]; width: number; height: number };

/** A rectangle as fractions of the page: [left, top, right, bottom], origin top left. */
export type Rect = [number, number, number, number];

/** A page's text runs and a function from PDF user space to page fractions. */
export type PageText = { page: number; runs: TextRun[]; toPage: (x: number, y: number) => [number, number] };

type Origin = { page: number; run: number; char: number };

export function normalizeChar(c: string): string {
    return c
        .normalize("NFKC")
        .toLowerCase()
        .replaceAll("ß", "ss")
        .replace(/[^\p{L}\p{N}]/gu, "");
}

export const normalize = (text: string) => [...text].map(normalizeChar).join("");

/** All matches of `quote` across these pages (in order; a quote may run onto the next page), as rectangles per page. */
export function locate(quote: string, pages: PageText[]): Map<number, Rect[]>[] {
    const q = normalize(quote);
    if (q.length < 4) return [];
    let text = "";
    const origins: Origin[] = [];
    pages.forEach((p) =>
        p.runs.forEach((r, ri) =>
            [...r.str].forEach((c, ci) => {
                for (const n of normalizeChar(c)) {
                    text += n;
                    origins.push({ page: p.page, run: ri, char: ci });
                }
            }),
        ),
    );
    const matches: Map<number, Rect[]>[] = [];
    for (let at = text.indexOf(q); at >= 0; at = text.indexOf(q, at + q.length)) {
        matches.push(rects(origins.slice(at, at + q.length), pages));
    }
    return matches;
}

/** The rectangles covering these characters: one per run, cut to the characters' share of the run's width. */
function rects(chars: Origin[], pages: PageText[]): Map<number, Rect[]> {
    const spans = new Map<string, { page: number; run: number; first: number; last: number }>();
    for (const o of chars) {
        const key = `${o.page}:${o.run}`;
        const s = spans.get(key);
        if (s) s.last = o.char;
        else spans.set(key, { page: o.page, run: o.run, first: o.char, last: o.char });
    }
    const out = new Map<number, Rect[]>();
    let previous: { page: number; rect: Rect } | null = null;
    for (const s of spans.values()) {
        const p = pages.find((x) => x.page === s.page)!;
        const r = p.runs[s.run];
        const len = Math.max(1, [...r.str].length);
        const [x, y] = [r.transform[4], r.transform[5]];
        const x0 = x + (r.width * s.first) / len;
        const x1 = x + (r.width * (s.last + 1)) / len;
        // The run's box: from its baseline up by its height, a little below for descenders.
        // Half a character of slack on each side: the share of the width is an estimate (glyphs differ in width).
        const pad = r.width / len / 2;
        const [l, t] = p.toPage(x0 - pad, y + r.height);
        const [rr, b] = p.toPage(x1 + pad, y - r.height * 0.2);
        const rect: Rect = [Math.min(l, rr), Math.min(t, b), Math.max(l, rr), Math.max(t, b)];
        // Runs that follow each other on one line become one mark, across the gaps of justified text.
        const prev: { page: number; rect: Rect } | null = previous;
        if (prev && prev.page === s.page && sameLine(prev.rect, rect) && rect[0] >= prev.rect[0]) {
            prev.rect[2] = Math.max(prev.rect[2], rect[2]);
            prev.rect[1] = Math.min(prev.rect[1], rect[1]);
            prev.rect[3] = Math.max(prev.rect[3], rect[3]);
            continue;
        }
        out.set(s.page, [...(out.get(s.page) ?? []), rect]);
        previous = { page: s.page, rect };
    }
    return out;
}

/** Whether two rectangles overlap vertically by more than half the smaller one's height. */
function sameLine(a: Rect, b: Rect): boolean {
    const overlap = Math.min(a[3], b[3]) - Math.max(a[1], b[1]);
    return overlap > Math.min(a[3] - a[1], b[3] - b[1]) / 2;
}

/** How much of the match lies inside the chunk's boxes: picks the occurrence that belongs to the cited chunk. */
export function overlap(match: Map<number, Rect[]>, boxes: { page: number; box: Rect }[]): number {
    let area = 0;
    for (const [page, rs] of match)
        for (const r of rs)
            for (const b of boxes)
                if (b.page === page) {
                    const w = Math.min(r[2], b.box[2]) - Math.max(r[0], b.box[0]);
                    const h = Math.min(r[3], b.box[3]) - Math.max(r[1], b.box[1]);
                    if (w > 0 && h > 0) area += w * h;
                }
    return area;
}

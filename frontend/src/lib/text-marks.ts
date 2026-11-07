import { normalizeChar } from "@/lib/pdf-text";

/** A character range in one text unit: [start, end). */
export type Span = [number, number];

/** Where a quote occurs across text units in reading order (paragraphs, list
 *  items, table cells), matched as the backend matches quotes: letters and
 *  digits only, so punctuation and spacing between and within units do not
 *  matter. Returns the span per unit index of the first match, or null. */
export function findSpans(quote: string, units: string[]): Map<number, Span[]> | null {
    const q = [...quote].map(normalizeChar).join("");
    if (q.length < 4) return null;
    let text = "";
    const origins: { unit: number; char: number }[] = [];
    units.forEach((u, ui) => {
        let ci = 0;
        for (const c of u) {
            for (const n of normalizeChar(c)) {
                text += n;
                origins.push({ unit: ui, char: ci });
            }
            ci += c.length; // UTF-16 offset, as String.slice counts
        }
    });
    const at = text.indexOf(q);
    if (at < 0) return null;
    // The match is contiguous in the normalized text, so within one unit it
    // runs from its first character to its last, punctuation between included.
    const out = new Map<number, Span[]>();
    for (const o of origins.slice(at, at + q.length)) {
        const end = o.char + (units[o.unit].codePointAt(o.char)! > 0xffff ? 2 : 1);
        const span = out.get(o.unit)?.[0];
        if (span) span[1] = Math.max(span[1], end);
        else out.set(o.unit, [[o.char, end]]);
    }
    return out;
}

/** A text cut into marked and unmarked pieces. */
export function cut(text: string, spans: Span[]): { text: string; mark: boolean }[] {
    const out: { text: string; mark: boolean }[] = [];
    let pos = 0;
    for (const [s, e] of [...spans].sort((a, b) => a[0] - b[0])) {
        if (s < pos) continue;
        if (s > pos) out.push({ text: text.slice(pos, s), mark: false });
        out.push({ text: text.slice(s, e), mark: true });
        pos = e;
    }
    if (pos < text.length) out.push({ text: text.slice(pos), mark: false });
    return out;
}

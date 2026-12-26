/** Deterministic regex helper for industrial master-data keys (e.g. M47119, 123456_A_003, C-1040).
 *  Infers a clean, anchored regex from user-supplied example keys and tests candidate values live. */

type Segment =
    | { kind: "digits"; text: string }
    | { kind: "upper"; text: string }
    | { kind: "lower"; text: string }
    | { kind: "sep"; text: string }
    | { kind: "other"; text: string };

const ESCAPE_RE = /[.*+?^${}()|[\]\\]/g;
const escapeRegex = (s: string) => s.replace(ESCAPE_RE, "\\$&");

/** Split a textarea or comma-separated string of examples into unique, trimmed values. */
export function parseExamples(raw: string): string[] {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const part of raw.split(/[\n,;]+/)) {
        const v = part.trim();
        if (v && !seen.has(v)) {
            seen.add(v);
            out.push(v);
        }
    }
    return out;
}

function tokenize(sample: string): Segment[] {
    const out: Segment[] = [];
    let i = 0;
    while (i < sample.length) {
        const ch = sample[i];
        if (ch >= "0" && ch <= "9") {
            let j = i + 1;
            while (j < sample.length && sample[j] >= "0" && sample[j] <= "9") j++;
            out.push({ kind: "digits", text: sample.slice(i, j) });
            i = j;
        } else if (ch >= "A" && ch <= "Z") {
            let j = i + 1;
            while (j < sample.length && sample[j] >= "A" && sample[j] <= "Z") j++;
            out.push({ kind: "upper", text: sample.slice(i, j) });
            i = j;
        } else if (ch >= "a" && ch <= "z") {
            let j = i + 1;
            while (j < sample.length && sample[j] >= "a" && sample[j] <= "z") j++;
            out.push({ kind: "lower", text: sample.slice(i, j) });
            i = j;
        } else if (ch === "-" || ch === "_" || ch === "." || ch === "/") {
            out.push({ kind: "sep", text: ch });
            i++;
        } else {
            out.push({ kind: "other", text: ch });
            i++;
        }
    }
    return out;
}

function signature(segs: Segment[]): string {
    return segs.map((s) => (s.kind === "sep" || s.kind === "other" ? `${s.kind}:${s.text}` : s.kind)).join("|");
}

function quantifier(min: number, max: number): string {
    if (min === 1 && max === 1) return "";
    if (min === max) return `{${min}}`;
    return `{${min},${max}}`;
}

function inferGroup(group: Segment[][]): string {
    const count = group[0].length;
    const parts: string[] = [];
    for (let pos = 0; pos < count; pos++) {
        const col = group.map((segs) => segs[pos]);
        const kind = col[0].kind;
        if (kind === "sep" || kind === "other") {
            parts.push(escapeRegex(col[0].text));
            continue;
        }
        const lens = col.map((s) => s.text.length);
        const minLen = Math.min(...lens);
        const maxLen = Math.max(...lens);
        if (kind === "digits") {
            parts.push(`\\d${quantifier(minLen, maxLen)}`);
            continue;
        }
        const unique = [...new Set(col.map((s) => s.text))].sort();
        const cls = kind === "upper" ? "[A-Z]" : "[a-z]";
        const betweenSeps = pos > 0 && pos < count - 1 && group[0][pos - 1].kind === "sep" && group[0][pos + 1].kind === "sep";
        if (unique.length === 1) {
            // A single letter nestled between separators (e.g. 123456_A_003) is almost always a revision/variant code.
            if (minLen === 1 && betweenSeps) parts.push(cls);
            else parts.push(escapeRegex(unique[0]));
        } else if (minLen === 1 && maxLen === 1) {
            // Multiple distinct single letters: small set at prefix -> [KM], between separators or >=4 letters -> [A-Z].
            if (betweenSeps || unique.length >= 4) parts.push(cls);
            else parts.push(`[${unique.join("")}]`);
        } else {
            parts.push(`${cls}${quantifier(minLen, maxLen)}`);
        }
    }
    return parts.join("");
}

/** Infer an anchored regex (e.g. `^(M\d{5}|\d{6}_[A-Z]_\d{3})$`) from 1+ example keys. */
export function inferKeyPattern(examples: string[]): string | null {
    const cleaned = parseExamples(examples.join("\n"));
    if (cleaned.length === 0) return null;
    const groups = new Map<string, Segment[][]>();
    for (const ex of cleaned) {
        const segs = tokenize(ex);
        const sig = signature(segs);
        const list = groups.get(sig) ?? [];
        list.push(segs);
        groups.set(sig, list);
    }
    const branches = [...new Set([...groups.values()].map(inferGroup))];
    if (branches.length === 1) return `^${branches[0]}$`;
    return `^(${branches.join("|")})$`;
}

/** Validate a regex string and check whether it full-matches `sample` (matching Python `re.search` with anchored patterns). */
export function compileKeyPattern(pattern: string): { regex: RegExp | null; error: string | null } {
    const trimmed = pattern.trim();
    if (!trimmed) return { regex: null, error: null };
    try {
        return { regex: new RegExp(trimmed), error: null };
    } catch (e) {
        return { regex: null, error: e instanceof Error ? e.message : String(e) };
    }
}

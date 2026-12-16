import type { Answer } from "@/lib/api";

/** The options an answer is asked with: searching further, superseded versions, the thinking level (null: the
 *  deployment's default). */
export type AnswerOptions = { agent: boolean; includeSuperseded: boolean; thinking: string | null };

// Kept in this browser: a new inquiry starts with the options of the last question asked here.
const KEY = "lancy.answer-options";

/** The options of the last question asked in this browser; empty when there is none (or storage is off). */
export function lastOptions(): Partial<AnswerOptions> {
    try {
        const v = JSON.parse(localStorage.getItem(KEY) ?? "{}");
        return {
            ...(typeof v.agent === "boolean" ? { agent: v.agent } : {}),
            ...(typeof v.includeSuperseded === "boolean" ? { includeSuperseded: v.includeSuperseded } : {}),
            ...(typeof v.thinking === "string" || v.thinking === null ? { thinking: v.thinking } : {}),
        };
    } catch {
        return {}; // no storage, or a hand-edited value: the defaults stand
    }
}

/** Keeps the options a question was just asked with, for the next new inquiry. */
export function keepOptions(o: AnswerOptions): void {
    try {
        localStorage.setItem(KEY, JSON.stringify(o));
    } catch {
        // Storage off: a new inquiry starts with the defaults.
    }
}

/** The options a conversation ran with, from its answers: the thinking level and superseded versions of its last
 *  turn, searching further as its first question was asked (a follow-up always searches further). In a document
 *  scope only the thinking level: there superseded versions are always read, and searching further is decided by the
 *  scope's size. */
export function conversationOptions(answers: Answer[], scoped: boolean): Partial<AnswerOptions> {
    const asked = answers.filter((a) => a.status !== "failed");
    const last = asked.at(-1);
    if (!last) return {};
    if (scoped) return { thinking: last.thinking ?? null };
    return { thinking: last.thinking ?? null, includeSuperseded: !!last.include_superseded, agent: asked[0].agent !== null };
}

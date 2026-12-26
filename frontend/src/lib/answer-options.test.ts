import { afterEach, describe, expect, it, vi } from "vitest";
import type { Answer } from "@/lib/api";
import { conversationOptions, keepKb, keepOptions, lastKb, lastOptions, pickKb } from "@/lib/answer-options";

const answer = (over: Partial<Answer>): Answer =>
    ({ status: "answered", agent: null, thinking: null, include_superseded: false, ...over }) as Answer;
const agentRun = { exit_reason: "done", llm_steps: 1, tool_calls: {}, token_usage: {}, parts: [] };

describe("conversationOptions", () => {
    it("takes the last turn's level and superseded, the first question's searching further", () => {
        const answers = [answer({ agent: agentRun }), answer({ agent: agentRun, thinking: "high", include_superseded: true })];
        expect(conversationOptions(answers, false)).toEqual({ thinking: "high", includeSuperseded: true, agent: true });
        expect(conversationOptions([answer({})], false)).toEqual({ thinking: null, includeSuperseded: false, agent: false });
    });
    it("skips failed turns, and in a document scope takes the level alone", () => {
        const answers = [answer({ thinking: "off" }), answer({ status: "failed", thinking: "high" })];
        expect(conversationOptions(answers, false).thinking).toBe("off");
        expect(conversationOptions(answers, true)).toEqual({ thinking: "off" });
        expect(conversationOptions([], false)).toEqual({});
    });
});

describe("lastOptions", () => {
    afterEach(() => vi.unstubAllGlobals());
    it("returns what was kept, and nothing without storage or with a broken value", () => {
        expect(lastOptions()).toEqual({}); // no localStorage in node
        const store = new Map<string, string>();
        vi.stubGlobal("localStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) });
        keepOptions({ agent: false, includeSuperseded: true, thinking: "high" });
        expect(lastOptions()).toEqual({ agent: false, includeSuperseded: true, thinking: "high" });
        store.set("lancy.answer-options", "{not json");
        expect(lastOptions()).toEqual({});
    });
});

describe("lastKb / pickKb", () => {
    afterEach(() => vi.unstubAllGlobals());
    it("prefers explicit param, then remembered KB, then first readable KB", () => {
        const kbs = [{ name: "dms-intake" }, { name: "entities-dev" }];
        expect(lastKb()).toBeNull();
        expect(pickKb(kbs)).toBe("dms-intake");

        const store = new Map<string, string>();
        vi.stubGlobal("localStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) });

        keepKb("entities-dev");
        expect(lastKb()).toBe("entities-dev");
        expect(pickKb(kbs)).toBe("entities-dev");
        expect(pickKb(kbs, "dms-intake")).toBe("dms-intake");
        expect(pickKb(kbs, "missing-kb")).toBe("entities-dev");
        expect(pickKb([{ name: "dms-intake" }])).toBe("dms-intake");
    });
});

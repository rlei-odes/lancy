"use client";

import { AgentRun, AnswerEvent, LiveClaim, Source, Step } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Claims, StepLine } from "@/components/answer-view";

/** What a streamed answer has shown so far. */
export type Live = {
    steps: Step[];
    searching: { query: string; by: Step["by"] } | null;
    parts: AgentRun["parts"] | null;
    sources: Source[];
    claims: LiveClaim[];
};

export const emptyLive: Live = { steps: [], searching: null, parts: null, sources: [], claims: [] };

export function applyEvent(live: Live, e: AnswerEvent): Live {
    switch (e.event) {
        case "search":
            return { ...live, searching: e.data };
        case "step":
            return { ...live, searching: null, steps: [...live.steps, e.data] };
        case "parts":
            return { ...live, parts: e.data.parts };
        case "sources":
            return { ...live, sources: e.data.sources };
        case "claim":
            return { ...live, claims: [...live.claims, e.data] };
        default:
            return live;
    }
}

function Activity({ text }: { text: string }) {
    return (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <span className="h-2.5 w-2.5 shrink-0 animate-pulse rounded-full bg-foreground" />
            <span className="min-w-0 truncate">{text}</span>
        </p>
    );
}

/** An answer while it is worked on: the searches so far, what runs now, and the claims written so far. */
export function LiveAnswer({ live }: { live: Live }) {
    const { t } = useI18n();
    const activity = live.searching
        ? live.searching.by === "question"
            ? t("live.searching")
            : t("live.searchingFor", { query: live.searching.query })
        : live.claims.length
          ? null
          : live.sources.length
            ? t("live.writing")
            : live.steps.length
              ? t("live.checking")
              : t("chat.thinking");
    return (
        <div className="flex flex-col gap-3">
            {/* The question's own search only repeats the question; steps show once the agent or the chat adds some. */}
            {live.steps.some((step) => step.by !== "question") && (
                <ol className="flex flex-col gap-1.5 text-[13px]">
                    {live.steps.map((step, i) => (
                        <StepLine key={i} step={step} />
                    ))}
                </ol>
            )}
            {live.claims.length > 0 && <Claims claims={live.claims} sources={live.sources} onOpen={() => undefined} />}
            {activity && <Activity text={activity} />}
        </div>
    );
}

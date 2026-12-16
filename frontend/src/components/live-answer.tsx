"use client";

import { useState } from "react";
import { AgentRun, AnswerEvent, LiveClaim, Source, Step } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Claims, OpenMarkdown, StepLine } from "@/components/answer-view";
import { LoadingState } from "@/components/loading-state";
import { Trace, TraceCheck, TraceSpinner } from "@/components/thinking-trace";

/** What a streamed answer has shown so far. */
export type Live = {
    steps: Step[];
    searching: { query: string; by: Step["by"] } | null;
    parts: AgentRun["parts"] | null;
    sources: Source[];
    claims: LiveClaim[];
    // Once the model has the passages: none yet (it reads the prompt), thinking, or writing.
    phase: { phase: "thinking" | "writing"; tokens: number } | null;
    // An open follow-up's Markdown so far.
    text: string;
};

export const emptyLive: Live = { steps: [], searching: null, parts: null, sources: [], claims: [], phase: null, text: "" };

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
        case "phase":
            return { ...live, phase: e.data };
        case "text":
            return { ...live, text: live.text + e.data.text };
        default:
            return live;
    }
}

/** An answer while it is worked on: the searches so far and the one running, the claims written so far, and
 *  what runs now until the answer is complete. `startedAt` (performance.now() when the question was sent)
 *  runs the timer. */
export function LiveAnswer({ live, startedAt }: { live: Live; startedAt?: number }) {
    const { t } = useI18n();
    const [traceOpen, setTraceOpen] = useState(true);
    const activity = live.searching
        ? live.searching.by === "question"
            ? t("live.searching")
            : t("live.searchingFor", { query: live.searching.query })
        : live.sources.length
          ? live.phase?.phase === "writing"
              ? t("live.writing")
              : live.phase?.phase === "thinking"
                ? live.phase.tokens >= 10
                    ? t("live.thinking", { tokens: live.phase.tokens.toLocaleString("de-CH") })
                    : t("live.thinkingStart")
                : t(live.steps.some((step) => step.by === "documents") ? "live.reading" : "live.readingPrompt")
          : live.steps.some((step) => step.by === "documents")
            ? t("live.reading")
            : live.steps.length
              ? t("live.checking")
              : t("chat.thinking");
    const searches = live.steps.filter((step) => step.by !== "conversation" && step.by !== "documents").length + (live.searching ? 1 : 0);
    return (
        <div className="flex flex-col gap-3">
            {(live.steps.length > 0 || live.searching) && (
                // Folds away once the answer is being written, so the finished answer (its searches in its footer)
                // takes the place without the text jumping up.
                <div
                    className={cn(
                        "grid transition-[grid-template-rows,opacity,margin] duration-500 ease-out motion-reduce:transition-none",
                        // Folded, it also takes back the gap the column puts after it.
                        live.claims.length > 0 || live.text ? "-mb-3 grid-rows-[0fr] opacity-0" : "mb-0 grid-rows-[1fr] opacity-100",
                    )}
                >
                    <div className="min-h-0 overflow-hidden">
                        <Trace
                            label={
                                searches === 0
                                    ? t("answer.noSearch")
                                    : searches === 1
                                      ? t("answer.search")
                                      : t("answer.searches", { count: searches })
                            }
                            open={traceOpen}
                            onToggle={() => setTraceOpen((open) => !open)}
                        >
                            <ol className="flex flex-col gap-1.5 text-[13px]">
                                {live.steps.map((step, i) => (
                                    <StepLine key={i} step={step} icon={<TraceCheck />} className="trace-row" />
                                ))}
                                {live.searching && (
                                    <li className="trace-row flex items-baseline gap-2">
                                        <TraceSpinner />
                                        <span className="shrink-0 text-muted-foreground">
                                            {t(live.searching.by === "question" ? "answer.stepQuestion" : "answer.stepAgent")}
                                        </span>
                                        <span className="min-w-0 flex-1 font-medium">{live.searching.query}</span>
                                    </li>
                                )}
                            </ol>
                        </Trace>
                    </div>
                </div>
            )}
            {live.claims.length > 0 && <Claims claims={live.claims} sources={live.sources} onOpen={() => undefined} />}
            {live.text && <OpenMarkdown text={live.text} sources={live.sources} onOpen={() => undefined} />}
            <LoadingState text={activity} startedAt={startedAt} />
        </div>
    );
}

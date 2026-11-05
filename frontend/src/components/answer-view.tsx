"use client";

import { useState } from "react";
import { AlertTriangle, Check, ChevronDown, ChevronRight, Copy, FileText, Search } from "lucide-react";
import { Answer, Source } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { documents, fileName } from "@/lib/sources";

const iconButton = "flex h-8 items-center gap-1.5 rounded-lg px-2 text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground";

/** A citation in the answer: the document's name; opens the passage in the documents panel. */
function CitationChip({ source, onOpen }: { source: Source; onOpen: () => void }) {
    const { t } = useI18n();
    const old = source.superseded || source.invalid;
    return (
        <button
            type="button"
            onClick={onOpen}
            title={source.text.slice(0, 300)}
            className={cn(
                "mx-0.5 inline-flex max-w-[16rem] items-center gap-1 truncate rounded-md px-1.5 align-baseline text-[12px] font-medium leading-5",
                old ? "bg-warning-background text-warning" : "bg-primary/10 text-primary hover:bg-primary/20",
            )}
        >
            <span className="truncate">{fileName(source.doc)}</span>
            {old && <span className="shrink-0">· {t(source.invalid ? "docs.invalid" : "docs.superseded")}</span>}
        </button>
    );
}

/** The searches behind the answer (the question's own and the agent's), and the agent's check of the question's parts. */
function Steps({ answer, onOpen }: { answer: Answer; onOpen: (handle: string) => void }) {
    const { t } = useI18n();
    const byHandle = new Map(answer.sources.map((s) => [s.handle, s]));
    return (
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-card px-3 py-2.5 text-[13px]">
            <ol className="flex flex-col gap-1.5">
                {answer.steps.map((step, i) => (
                    <li key={i} className="flex items-baseline gap-2">
                        <Search className="h-3.5 w-3.5 shrink-0 translate-y-0.5 text-muted-foreground" />
                        <span className="shrink-0 text-muted-foreground">
                            {t(step.by === "question" ? "answer.stepQuestion" : step.by === "agent" ? "answer.stepAgent" : "answer.stepConversation")}
                        </span>
                        <span className="min-w-0 flex-1 font-medium">
                            {step.by === "conversation" ? t("answer.stepCarried", { count: step.passages.length }) : step.query}
                        </span>
                        <span className="shrink-0 font-mono text-[11px] text-muted-foreground">
                            {step.by === "agent" && step.passages.length === 0
                                ? t("answer.stepRepeat")
                                : step.by === "conversation"
                                  ? ""
                                  : t("answer.stepNew", { count: step.new })}
                        </span>
                    </li>
                ))}
            </ol>
            {answer.agent && answer.agent.parts.length > 0 && (
                <div className="flex flex-col gap-1 border-t border-border pt-2">
                    <div className="text-[12px] font-medium text-muted-foreground">{t("answer.parts")}</div>
                    {answer.agent.parts.map((p, i) => {
                        const source = p.source ? byHandle.get(p.source) : undefined;
                        return (
                            <div key={i} className="flex items-baseline gap-2">
                                {source ? (
                                    <Check className="h-3.5 w-3.5 shrink-0 translate-y-0.5 text-primary" />
                                ) : (
                                    <AlertTriangle className="h-3.5 w-3.5 shrink-0 translate-y-0.5 text-warning" />
                                )}
                                <span className="min-w-0 flex-1">{p.part}</span>
                                {source ? (
                                    <CitationChip source={source} onOpen={() => onOpen(source.handle)} />
                                ) : (
                                    <span className="text-[12px] text-warning">{t("answer.partMissing")}</span>
                                )}
                            </div>
                        );
                    })}
                </div>
            )}
            {answer.agent?.exit_reason === "max_agent_steps" && <div className="text-[12px] text-warning">{t("answer.stoppedAtLimit")}</div>}
        </div>
    );
}

export function AnswerView({
    answer,
    kbTitle,
    seconds,
    active,
    onOpen,
}: {
    answer: Answer;
    kbTitle: string;
    seconds?: number; // undefined for a stored answer from before total times were recorded
    active: boolean;
    onOpen: (handle?: string) => void;
}) {
    const { t } = useI18n();
    const [showSteps, setShowSteps] = useState(false);
    const [copied, setCopied] = useState(false);
    const byHandle = new Map(answer.sources.map((s) => [s.handle, s]));
    const docs = documents(answer);
    const searches = answer.steps.filter((step) => step.by !== "conversation").length;
    const text = answer.claims.map((c) => c.text).join(" ");

    const copy = () =>
        navigator.clipboard
            .writeText(text)
            .then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => undefined);

    return (
        <div className="flex flex-col gap-2">
            {answer.claims.length > 0 && (
                <p className="leading-relaxed">
                    {answer.claims.map((claim, i) => {
                        const handles = [...new Set(claim.citations.map((c) => c.source))];
                        return (
                            <span key={i}>
                                {claim.text}
                                {handles.map((h) => {
                                    const source = byHandle.get(h);
                                    return source ? <CitationChip key={h} source={source} onOpen={() => onOpen(h)} /> : null;
                                })}{" "}
                            </span>
                        );
                    })}
                </p>
            )}
            {answer.status === "partial" && answer.missing && (
                <p className="rounded-lg bg-warning-background px-3 py-2 text-[13px] text-warning">{t("answer.partial", { missing: answer.missing })}</p>
            )}
            {answer.status === "insufficient_evidence" && (
                <p className="rounded-lg bg-muted px-3 py-2 text-[13px] text-muted-foreground">
                    {t("answer.insufficient")}
                    {answer.missing ? ` ${answer.missing}` : ""}
                </p>
            )}

            <div className="flex flex-wrap items-center gap-1">
                {docs.length > 0 && (
                    <button type="button" onClick={() => onOpen()} className={cn(iconButton, "font-medium", active && "bg-primary/10 text-primary")}>
                        <FileText className="h-4 w-4" />
                        {t("answer.documents", { count: docs.length, cited: docs.filter((d) => d.cited > 0).length })}
                    </button>
                )}
                <button type="button" onClick={() => setShowSteps((v) => !v)} className={iconButton}>
                    {showSteps ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                    {searches === 0 ? t("answer.noSearch") : searches === 1 ? t("answer.search") : t("answer.searches", { count: searches })}
                </button>
                <button type="button" onClick={copy} className={iconButton} aria-label={copied ? t("answer.copied") : t("answer.copy")}>
                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                </button>
            </div>
            {showSteps && <Steps answer={answer} onOpen={onOpen} />}

            <div className="select-none font-mono text-[11px] text-muted-foreground">
                {[kbTitle, t("docs.passages", { count: answer.sources.length }), answer.model, seconds !== undefined && `${seconds.toFixed(1)} s`]
                    .filter(Boolean)
                    .join(" · ")}
            </div>
        </div>
    );
}

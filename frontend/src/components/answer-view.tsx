"use client";

import { Fragment, useState } from "react";
import { AlertTriangle, Check, ChevronDown, ChevronRight, Copy, FileText, Search } from "lucide-react";
import { Answer, Layout, Source, Step } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { documents, fileName } from "@/lib/sources";
import { InlineMarkdown } from "@/components/markdown";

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
                "inline-flex max-w-[16rem] items-center gap-1 truncate rounded-md px-1.5 align-baseline text-[13px] font-medium leading-5",
                old ? "bg-warning-background text-warning" : "bg-primary/10 text-primary hover:bg-primary/20",
            )}
        >
            <span className="truncate">{fileName(source.doc)}</span>
            {old && <span className="shrink-0">· {t(source.invalid ? "docs.invalid" : "docs.superseded")}</span>}
        </button>
    );
}

/** A claim as the answer sets it: its layout, its text (Markdown emphasis) and the handles it cites. */
export type ClaimLike = { layout?: Layout; text: string; citations: { source: string }[] };

type Block = { kind: "p" | "ul" | "ol"; claims: ClaimLike[] };

/** Consecutive claims of one kind form a block; "paragraph" starts a new one.
 *  A claim ending with a colon introduces what follows, so it is set as the
 *  start of a paragraph even when the model marked it as a list item. */
function blocks(claims: ClaimLike[]): Block[] {
    const out: Block[] = [];
    for (const claim of claims) {
        const intro = claim.text.trim().endsWith(":");
        const kind = intro ? "p" : claim.layout === "bullet" ? "ul" : claim.layout === "step" ? "ol" : "p";
        const last = out.at(-1);
        if (last && last.kind === kind && claim.layout !== "paragraph" && !intro) last.claims.push(claim);
        else out.push({ kind, claims: [claim] });
    }
    return out;
}

/** The text before its last word, and the last word; a **bold** run the
 *  last word ends stays whole, so its emphasis is not cut. */
function splitLastWord(text: string): [string, string] {
    let at = text.search(/\s\S*$/);
    if (at < 0) return ["", text];
    if ((text.slice(0, at).match(/\*\*/g)?.length ?? 0) % 2 === 1) at = text.slice(0, at).lastIndexOf("**");
    return [text.slice(0, at), text.slice(at).trimStart()];
}

/** One claim: its text, then its citation chips. The last word and the
 *  first chip do not break apart, so a chip never wraps onto a line alone. */
function ClaimText({ claim, byHandle, onOpen }: { claim: ClaimLike; byHandle: Map<string, Source>; onOpen: (handle: string) => void }) {
    const handles = [...new Set(claim.citations.map((c) => c.source))].filter((h) => byHandle.has(h));
    const text = claim.text.trim();
    if (!handles.length) return <InlineMarkdown text={text} />;
    const [head, last] = splitLastWord(text);
    const chip = (h: string) => <CitationChip key={h} source={byHandle.get(h)!} onOpen={() => onOpen(h)} />;
    return (
        <>
            {head && <InlineMarkdown text={head} />}
            {/\s/.test(text.slice(head.length - 1, head.length + 1)) && " "}
            <span className="whitespace-nowrap">
                <InlineMarkdown text={last} /> {chip(handles[0])}
            </span>
            {handles.slice(1).map((h) => (
                <Fragment key={h}> {chip(h)}</Fragment>
            ))}
        </>
    );
}

/** The claims as formatted text: paragraphs, bulleted lists, numbered steps. */
export function Claims({ claims, sources, onOpen }: { claims: ClaimLike[]; sources: Source[]; onOpen: (handle: string) => void }) {
    const byHandle = new Map(sources.map((s) => [s.handle, s]));
    return (
        <div className="flex flex-col gap-3 leading-relaxed">
            {blocks(claims).map((block, i) => {
                const items = block.claims.map((claim, j) => (
                    <ClaimText key={j} claim={claim} byHandle={byHandle} onOpen={onOpen} />
                ));
                if (block.kind === "p")
                    return (
                        <p key={i}>
                            {items.map((item, j) => (
                                <Fragment key={j}>
                                    {j > 0 && " "}
                                    {item}
                                </Fragment>
                            ))}
                        </p>
                    );
                const List = block.kind === "ul" ? "ul" : "ol";
                return (
                    <List key={i} className={cn("flex flex-col gap-1 pl-6", block.kind === "ul" ? "list-disc" : "list-decimal")}>
                        {items.map((item, j) => (
                            <li key={j} className="pl-1">
                                {item}
                            </li>
                        ))}
                    </List>
                );
            })}
        </div>
    );
}

/** One search of an answer: the question's own, the agent's, or the passages carried from the chat. */
export function StepLine({ step }: { step: Step }) {
    const { t } = useI18n();
    return (
        <li className="flex items-baseline gap-2">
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
                    <StepLine key={i} step={step} />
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
    const docs = documents(answer);
    const searches = answer.steps.filter((step) => step.by !== "conversation").length;
    // Copied as Markdown: lists as lists, emphasis kept.
    const text = blocks(answer.claims)
        .map((block) =>
            block.kind === "p"
                ? block.claims.map((c) => c.text.trim()).join(" ")
                : block.claims.map((c, i) => `${block.kind === "ul" ? "-" : `${i + 1}.`} ${c.text.trim()}`).join("\n"),
        )
        .join("\n\n");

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
            {answer.claims.length > 0 && <Claims claims={answer.claims} sources={answer.sources} onOpen={onOpen} />}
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

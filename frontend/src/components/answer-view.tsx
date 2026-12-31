"use client";

import { Fragment, ReactNode, useEffect, useState } from "react";
import { AlertTriangle, Bug, Check, ChevronDown, ChevronRight, Copy, Download, FileText, Search } from "lucide-react";
import { Answer, api, Layout, LlmIo, LlmMessage, Source, Step } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { documents, fileName, linkHandles, missingQuotes } from "@/lib/sources";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Handle } from "@/components/handle";
import { InlineMarkdown } from "@/components/markdown";

/** Why the agent stopped searching before it was done, by exit reason. */
const ENDED_EARLY: Record<string, Key> = {
    max_agent_steps: "answer.stoppedAtLimit",
    user: "answer.endedByUser",
    timeout: "answer.endedByTimeout",
};

const iconButton = "flex h-8 items-center gap-1.5 rounded-lg px-2 text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground";

/** A citation in the answer: its handle as in the documents panel (S1), or the document's name, as chosen in the user
 *  menu (useCitationStyle); the name, page and the passage's beginning on hover. Opens the passage in the panel. Red
 *  with an exclamation mark when a quote given for it (`missing`) does not occur in the passage. */
function CitationChip({ source, missing = [], onOpen }: { source: Source; missing?: string[]; onOpen: () => void }) {
    const { t } = useI18n();
    const old = source.superseded || source.invalid;
    const name = fileName(source.doc);
    const page = source.page_start ? ` · ${t("docs.pages", { pages: source.page_start })}` : "";
    return (
        <button
            type="button"
            onClick={onOpen}
            title={`${name}${page}\n\n${
                missing.length ? `${t("answer.quoteNotFound")}\n${missing.map((q) => `«${q}»`).join("\n")}` : source.text.slice(0, 300)
            }`}
            aria-label={`${source.handle}: ${name}${missing.length ? `. ${t("answer.quoteNotFound")}` : ""}`}
            className={cn(
                "cite-chip inline-flex max-w-[16rem] items-center gap-1 truncate rounded-full px-1.5 align-baseline text-[11px] font-medium leading-4",
                "in-data-[citations=names]:rounded-md in-data-[citations=names]:text-[13px] in-data-[citations=names]:leading-5",
                missing.length
                    ? "bg-destructive/15 text-destructive hover:bg-destructive/25"
                    : old
                      ? "bg-warning-background text-warning"
                      : "cite-chip-plain bg-primary/10 text-primary hover:bg-primary/20",
            )}
        >
            <span className="in-data-[citations=names]:hidden">
                <Handle handle={source.handle} />
            </span>
            <span className="hidden truncate in-data-[citations=names]:inline">{name}</span>
            {missing.length > 0 && <span className="shrink-0 font-bold">!</span>}
            {old && <span className="shrink-0">· {t(source.invalid ? "docs.invalid" : "docs.superseded")}</span>}
        </button>
    );
}

/** A claim as the answer sets it: its layout, its text (Markdown emphasis) and what it cites; whether the quotes were
 *  found is known once the answer is complete. */
export type ClaimLike = { layout?: Layout; text: string; citations: { source: string; quote?: string; quote_found?: boolean }[] };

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
    const missing = missingQuotes(claim.citations);
    const chip = (h: string) => <CitationChip key={h} source={byHandle.get(h)!} missing={missing.get(h)} onOpen={() => onOpen(h)} />;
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
                const items = block.claims.map((claim, j) => <ClaimText key={j} claim={claim} byHandle={byHandle} onOpen={onOpen} />);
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

/** An open follow-up's Markdown: tables, lists, headings; its handles ([S3]) as citation chips that open the passage,
 *  one it was not given (already taken out by the server) shown as plain text. Raw HTML stays text. */
export function OpenMarkdown({ text, sources, onOpen }: { text: string; sources: Source[]; onOpen: (handle: string) => void }) {
    const byHandle = new Map(sources.map((s) => [s.handle, s]));
    return (
        <div className="markdown leading-relaxed">
            <Markdown
                remarkPlugins={[remarkGfm]}
                components={{
                    a: ({ href, children }) => {
                        const source = href?.startsWith("#cite-") ? byHandle.get(href.slice("#cite-".length)) : undefined;
                        if (source) return <CitationChip source={source} onOpen={() => onOpen(source.handle)} />;
                        if (href?.startsWith("#cite-")) return <>{children}</>;
                        return (
                            <a href={href} target="_blank" rel="noopener noreferrer">
                                {children}
                            </a>
                        );
                    },
                }}
            >
                {linkHandles(text)}
            </Markdown>
        </div>
    );
}

/** One search of an answer: the question's own, the agent's, or the passages carried from the chat.
 *  `icon` replaces the search glyph (the live trace's check). */
export function StepLine({ step, icon, className }: { step: Step; icon?: ReactNode; className?: string }) {
    const { t } = useI18n();
    return (
        <li className={cn("flex items-baseline gap-2", className)}>
            {icon ?? <Search className="h-3.5 w-3.5 shrink-0 translate-y-0.5 text-muted-foreground" />}
            <span className="shrink-0 text-muted-foreground">
                {t(
                    step.by === "question"
                        ? "answer.stepQuestion"
                        : step.by === "agent"
                          ? "answer.stepAgent"
                          : step.by === "documents"
                            ? "answer.stepDocuments"
                            : "answer.stepConversation",
                )}
            </span>
            <span className="min-w-0 flex-1 font-medium">
                {step.by === "conversation"
                    ? t("answer.stepCarried", { count: step.passages.length })
                    : step.by === "documents"
                      ? t("answer.stepRead", { count: step.passages.length })
                      : step.query}
            </span>
            <span className="shrink-0 font-mono text-[11px] text-muted-foreground">
                {step.by === "agent" && step.passages.length === 0
                    ? t("answer.stepRepeat")
                    : step.by === "conversation" || step.by === "documents"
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
            {answer.agent?.exit_reason && ENDED_EARLY[answer.agent.exit_reason] && (
                <div className="text-[12px] text-warning">{t(ENDED_EARLY[answer.agent.exit_reason])}</div>
            )}
        </div>
    );
}

/** The raw exchange with the LLM for one answer, as its record keeps it while LLM debug is on (admins). */
function LlmExchange({ answerId }: { answerId: string }) {
    const { t } = useI18n();
    const [io, setIo] = useState<LlmIo | null | undefined>(undefined);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        api.answerRecord(answerId)
            .then((r) => setIo(r.llm_io))
            .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    }, [answerId]);
    if (error) return <p className="text-[13px] text-destructive">{error}</p>;
    if (io === undefined) return null;
    if (io === null) return <p className="text-[13px] text-muted-foreground">{t("answer.noExchange")}</p>;
    const part = (title: string, messages: LlmMessage[]) => (
        <div className="flex flex-col gap-1.5">
            <div className="text-[12px] font-medium text-muted-foreground">{title}</div>
            {messages.map((m, i) => (
                <div key={i} className="rounded-md border border-border px-2.5 py-1.5">
                    <div className="font-mono text-[11px] text-muted-foreground">{m.role}</div>
                    {m.text && <pre className="whitespace-pre-wrap break-words font-mono text-[12px]">{m.text}</pre>}
                    {m.tool_calls?.map((c, j) => (
                        <pre key={j} className="whitespace-pre-wrap break-words font-mono text-[12px] text-primary">
                            {c.tool}({JSON.stringify(c.arguments)})
                        </pre>
                    ))}
                    {m.tool_results?.map((r, j) => (
                        <pre key={j} className="whitespace-pre-wrap break-words font-mono text-[12px]">
                            {r}
                        </pre>
                    ))}
                </div>
            ))}
        </div>
    );
    return (
        <div className="flex max-h-[32rem] flex-col gap-3 overflow-y-auto rounded-lg border border-border bg-card px-3 py-2.5">
            {io.agent && part(t("answer.exchangeAgent"), io.agent)}
            {part(t("answer.exchangeAnswer"), [...io.answer, { role: "assistant", text: io.reply }])}
        </div>
    );
}

export function AnswerView({
    answer,
    kbTitle,
    seconds,
    active,
    admin = false,
    onOpen,
}: {
    answer: Answer;
    kbTitle: string;
    seconds?: number; // undefined for a stored answer from before total times were recorded
    active: boolean;
    admin?: boolean; // offers the raw LLM exchange
    onOpen: (handle?: string) => void;
}) {
    const { t } = useI18n();
    const [showSteps, setShowSteps] = useState(false);
    const [showExchange, setShowExchange] = useState(false);
    // The answer's own writing speed: its output tokens over its generation time.
    const speed =
        answer.usage.answer_completion_tokens && answer.timings_ms.generate
            ? Math.round(answer.usage.answer_completion_tokens / (answer.timings_ms.generate / 1000))
            : null;
    const [copied, setCopied] = useState(false);
    const docs = documents(answer);
    const searches = answer.steps.filter((step) => step.by !== "conversation" && step.by !== "documents").length;
    // The passages the searches ranked theirs among (the reranker's pools); 0 in records from before it was kept.
    const candidates = answer.steps.reduce((n, step) => n + (step.candidates ?? 0), 0);
    // Where the time went: finding (embedding and search), reranking, the agent's own turns, writing.
    const ms = answer.timings_ms;
    const found = (ms.embed ?? 0) + (ms.search ?? 0);
    const split = [
        [t("answer.timeSearch"), found],
        [t("answer.timeRerank"), ms.rerank ?? 0],
        [t("answer.timeRead"), ms.read ?? 0],
        [t("answer.timeAgent"), Math.max(0, (ms.agent ?? 0) - found - (ms.rerank ?? 0))],
        // A streamed answer's generation in its phases: the model reading the prompt, thinking, writing.
        [t("answer.timePrompt"), ms.prompt ?? 0],
        [t("answer.timeThinking"), ms.thinking ?? 0],
        [t("answer.timeWriting"), Math.max(0, (ms.generate ?? 0) - (ms.prompt ?? 0) - (ms.thinking ?? 0))],
    ] as const;
    const parts = split.filter(([, v]) => v >= 50).map(([label, v]) => `${label} ${(v / 1000).toFixed(1)}`);
    // Copied as Markdown: lists as lists, emphasis kept.
    const open = answer.form === "open";
    // Copied as Markdown: lists as lists, emphasis kept; an open answer as written.
    const text = open
        ? (answer.markdown ?? "")
        : blocks(answer.claims)
              .map((block) =>
                  block.kind === "p"
                      ? block.claims.map((c) => c.text.trim()).join(" ")
                      : block.claims.map((c, i) => `${block.kind === "ul" ? "-" : `${i + 1}.`} ${c.text.trim()}`).join("\n"),
              )
              .join("\n\n");
    // An open answer downloaded as a Markdown file, named after its question.
    const download = () => {
        const name =
            answer.question
                .replace(/[^\p{L}\p{N}]+/gu, "-")
                .replace(/^-|-$/g, "")
                .slice(0, 60) || "answer";
        const url = URL.createObjectURL(new Blob([text + "\n"], { type: "text/markdown;charset=utf-8" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = `${name}.md`;
        a.click();
        URL.revokeObjectURL(url);
    };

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
            {answer.reading === "passages" && <p className="text-[13px] text-warning">{t("answer.scopeTooLong")}</p>}
            {open && (
                <p className="flex flex-wrap items-baseline gap-x-2 text-[12px] text-muted-foreground">
                    <span className="rounded-md bg-muted px-1.5 py-px font-medium text-foreground/80">{t("open.label")}</span>
                    {t("open.note")}
                    {!!answer.removed_handles && <span>{t("open.removed", { count: answer.removed_handles })}</span>}
                </p>
            )}
            {open && answer.markdown && <OpenMarkdown text={answer.markdown} sources={answer.sources} onOpen={onOpen} />}
            {answer.claims.length > 0 && <Claims claims={answer.claims} sources={answer.sources} onOpen={onOpen} />}
            {answer.status === "partial" && answer.missing && (
                <p className="rounded-lg bg-warning-background px-3 py-2 text-[13px] text-warning">
                    {t("answer.partial", { missing: answer.missing })}
                </p>
            )}
            {answer.status === "stopped" && (
                <p className="rounded-lg bg-muted px-3 py-2 text-[13px] text-muted-foreground">{t("answer.stopped")}</p>
            )}
            {answer.status === "insufficient_evidence" && (
                <p className="rounded-lg bg-muted px-3 py-2 text-[13px] text-muted-foreground">
                    {t("answer.insufficient")}
                    {answer.missing ? ` ${answer.missing}` : ""}
                </p>
            )}

            <div className="flex flex-wrap items-center gap-1">
                {docs.length > 0 && (
                    <button
                        type="button"
                        onClick={() => onOpen()}
                        className={cn(iconButton, "font-medium", active && "bg-primary/10 text-primary")}
                    >
                        <FileText className="h-4 w-4" />
                        {t("answer.documents", { count: docs.length, cited: docs.filter((d) => d.cited > 0).length })}
                    </button>
                )}
                <button type="button" onClick={() => setShowSteps((v) => !v)} className={iconButton}>
                    {showSteps ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                    {answer.reading === "full"
                        ? t("answer.stepDocuments")
                        : searches === 0
                          ? t("answer.noSearch")
                          : searches === 1
                            ? t("answer.search")
                            : t("answer.searches", { count: searches })}
                </button>
                <button type="button" onClick={copy} className={iconButton} aria-label={copied ? t("answer.copied") : t("answer.copy")}>
                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                </button>
                {open && (
                    <button
                        type="button"
                        onClick={download}
                        className={iconButton}
                        title={t("open.download")}
                        aria-label={t("open.download")}
                    >
                        <Download className="h-4 w-4" />
                    </button>
                )}
                {admin && (
                    <button type="button" onClick={() => setShowExchange((v) => !v)} className={iconButton}>
                        <Bug className="h-4 w-4" />
                        {t("answer.exchange")}
                    </button>
                )}
            </div>
            {showSteps && <Steps answer={answer} onOpen={onOpen} />}
            {showExchange && <LlmExchange answerId={answer.answer_id} />}

            <div className="select-none font-mono text-[11px] text-muted-foreground">
                {[
                    kbTitle,
                    answer.reading === "full"
                        ? t(docs.length === 1 ? "answer.readInFullOne" : "answer.readInFull", {
                              count: docs.length,
                              tokens: Math.max(1, Math.round((answer.usage.prompt_tokens ?? 0) / 1000)),
                          })
                        : candidates > 0
                          ? t("answer.passagesOf", { count: answer.sources.length, candidates })
                          : t("docs.passages", { count: answer.sources.length }),
                    answer.model,
                    seconds !== undefined && `${seconds.toFixed(1)} s${parts.length > 1 ? ` (${parts.join(" · ")})` : ""}`,
                    speed !== null && t("answer.speed", { speed }),
                ]
                    .filter(Boolean)
                    .join(" · ")}
            </div>
        </div>
    );
}

"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Check, ChevronDown, ChevronRight, Copy, Download, Square, Play } from "lucide-react";
import { api, BatchAnswer, BatchItem, BatchItemStatus, BatchJob, DirectAnswer, QuestionType } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { fileName } from "@/lib/sources";
import { Button, errorText, input } from "@/components/admin-ui";
import { LoadingState, PixelGrid } from "@/components/loading-state";
import { DocumentMarkdown } from "@/components/markdown";

export const TONE: Record<BatchItemStatus, string> = {
    pending: "bg-muted text-muted-foreground",
    ok: "bg-primary/10 text-primary",
    too_long: "bg-warning-background text-warning",
    not_found: "bg-warning-background text-warning",
    error: "bg-destructive/10 text-destructive",
};

export const done = (j: BatchJob) => Object.entries(j.counts).reduce((n, [k, v]) => n + (k === "pending" ? 0 : (v ?? 0)), 0);
export const total = (j: BatchJob) => Object.values(j.counts).reduce((n, v) => n + (v ?? 0), 0);

/** Finished documents by status, then the one under way, pulsing. */
export function Progress({ job }: { job: BatchJob }) {
    const t = total(job) || 1;
    const parts: [BatchItemStatus, string][] = [
        ["ok", "bg-primary"],
        ["too_long", "bg-warning"],
        ["not_found", "bg-warning"],
        ["error", "bg-destructive"],
    ];
    return (
        <div className="flex h-1.5 w-full gap-px overflow-hidden rounded-full bg-muted">
            {parts.map(([k, tone]) =>
                job.counts[k] ? (
                    <svg
                        key={k}
                        viewBox="0 0 1 1"
                        preserveAspectRatio="none"
                        className={cn("h-full", tone)}
                        width={`${((job.counts[k] ?? 0) / t) * 100}%`}
                    >
                        <rect width={1} height={1} className="fill-transparent" />
                    </svg>
                ) : null,
            )}
            {job.status === "running" && job.current && (
                <svg
                    viewBox="0 0 1 1"
                    preserveAspectRatio="none"
                    className="h-full animate-pulse bg-primary/40 motion-reduce:animate-none"
                    width={`${100 / t}%`}
                >
                    <rect width={1} height={1} className="fill-transparent" />
                </svg>
            )}
        </div>
    );
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

/** A document's status; the one under way with the loader, a finished one with its time. */
function ItemStatus({ it, reading }: { it: BatchItem; reading: boolean }) {
    const { t } = useI18n();
    if (reading)
        return (
            <span className="flex items-center gap-1.5 text-[12px] font-medium text-muted-foreground">
                <PixelGrid />
                {t("batch.item.reading")}
            </span>
        );
    return (
        <span className="flex items-center gap-2">
            <span className={cn("rounded px-1.5 py-0.5 text-[12px] font-medium", TONE[it.status])} title={it.error ?? undefined}>
                {t(`batch.item.${it.status}` as Key)}
            </span>
            {it.ms !== null && it.status !== "pending" && (
                <span className="font-mono text-[12px] tabular-nums text-muted-foreground">{seconds(it.ms)}</span>
            )}
        </span>
    );
}

/** A direct job's reply for one document: shown as Markdown when opened, copied as its source. */
function DirectResult({ it, reading }: { it: BatchItem; reading: boolean }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const [copied, setCopied] = useState(false);
    const text = (it.answers as DirectAnswer[] | null)?.[0]?.answer;
    const copy = () =>
        text !== undefined &&
        navigator.clipboard
            .writeText(text)
            .then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => undefined);
    return (
        <div className="px-3 py-2">
            <div className="flex items-center gap-3">
                <button
                    type="button"
                    disabled={text === undefined}
                    onClick={() => setOpen(!open)}
                    aria-expanded={open}
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left font-medium disabled:cursor-default"
                >
                    {text !== undefined ? (
                        open ? (
                            <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                        ) : (
                            <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                        )
                    ) : (
                        <span className="w-4 shrink-0" />
                    )}
                    <span className="break-all">{fileName(it.doc)}</span>
                </button>
                <ItemStatus it={it} reading={reading} />
                {text !== undefined && (
                    <button
                        type="button"
                        onClick={copy}
                        className="flex h-8 items-center gap-1.5 rounded-lg px-2 text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                        {copied ? t("answer.copied") : t("answer.copy")}
                    </button>
                )}
            </div>
            {open && text !== undefined && (
                <div className="ml-5.5 mt-2 border-l border-border pl-4 text-sm">
                    <DocumentMarkdown text={text} />
                </div>
            )}
        </div>
    );
}

function AnswerCell({ a, type }: { a: BatchAnswer; type: QuestionType }) {
    const { t } = useI18n();
    if (a.answer === null) return <span className="text-muted-foreground">{t("batch.notStated")}</span>;
    const value = type === "boolean" ? t(a.answer ? "batch.yes" : "batch.no") : String(a.answer);
    return (
        <div className="flex flex-col gap-0.5">
            <span className={cn(type !== "text" && "font-medium")}>{value}</span>
            {a.quote && (
                <span className="flex items-start gap-1 text-[12px] italic text-muted-foreground">
                    {!a.quote_found && (
                        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 not-italic text-warning" aria-label={t("batch.quoteNotFound")}>
                            <title>{t("batch.quoteNotFound")}</title>
                        </AlertTriangle>
                    )}
                    «{a.quote}»
                </span>
            )}
        </div>
    );
}

/** Saves a job's questions (or instruction) as a set, under a name that starts as the job's title. */
function SaveAsSet({ job }: { job: BatchJob }) {
    const { t } = useI18n();
    const [name, setName] = useState<string | null>(null); // null: closed
    const [saved, setSaved] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);
    const save = async () => {
        if (!name?.trim()) return;
        try {
            await api.saveQuestionSet(
                name.trim(),
                job.instruction !== null ? { questions: [], instruction: job.instruction } : { questions: job.questions },
            );
            setSaved(name.trim());
            setName(null);
            setError(null);
        } catch (e) {
            setError(errorText(e));
        }
    };
    if (name === null)
        return (
            <span className="flex items-center gap-2">
                <Button
                    variant="secondary"
                    onClick={() => {
                        setName(job.title);
                        setSaved(null);
                    }}
                >
                    {t("batch.saveSet")}
                </Button>
                {saved && <span className="text-sm text-muted-foreground">{t("batch.setSaved", { name: saved })}</span>}
            </span>
        );
    return (
        <span className="flex items-center gap-2">
            <input
                className={cn(input, "w-48")}
                value={name}
                autoFocus
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && save()}
                placeholder={t("batch.setName")}
                aria-label={t("batch.setName")}
                maxLength={100}
            />
            <Button onClick={save} disabled={!name.trim()}>
                {t("batch.save")}
            </Button>
            <Button variant="secondary" onClick={() => setName(null)}>
                {t("chat.cancel")}
            </Button>
            {error && <span className="text-sm text-destructive">{error}</span>}
        </span>
    );
}

export function JobView({
    id,
    kbTitle,
    onChanged,
    onDeleted,
}: {
    id: string;
    kbTitle: (kb: string) => string;
    onChanged: () => void;
    onDeleted: () => void;
}) {
    const { t } = useI18n();
    const [job, setJob] = useState<BatchJob | null>(null);
    // When the document under way was started, on this page's clock: set from
    // the server's count when it changes, so the timer does not jump at each poll.
    const [started, setStarted] = useState<{ doc: string; at: number } | null>(null);
    const [confirm, setConfirm] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        () =>
            api
                .batchJob(id)
                .then((j) => {
                    setJob(j);
                    setStarted((prev) =>
                        j.status === "running" && j.current && j.current_ms !== null
                            ? prev?.doc === j.current
                                ? prev
                                : { doc: j.current, at: performance.now() - j.current_ms }
                            : null,
                    );
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [id],
    );
    useEffect(() => {
        setJob(null);
        setConfirm(false);
        load();
    }, [load]);
    // Followed while it runs.
    useEffect(() => {
        if (job?.status !== "running") return;
        const timer = setInterval(load, 3000);
        return () => clearInterval(timer);
    }, [job?.status, load]);

    const act = async (fn: () => Promise<unknown>) => {
        try {
            await fn();
            await load();
            onChanged();
        } catch (e) {
            setError(errorText(e));
        }
    };

    if (error && !job) return <p className="text-sm text-destructive">{error}</p>;
    if (!job) return null;
    const items = job.items ?? [];
    const retry = (job.counts.error ?? 0) + (job.counts.pending ?? 0) > 0;
    const direct = job.instruction !== null;
    const reading = (it: BatchItem) => job.status === "running" && it.doc === job.current;

    return (
        <>
            <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-0 flex-1">
                    <h1 className="text-xl font-semibold">{job.title || t("batch.untitled", { date: formatDate(job.created_at) })}</h1>
                    <p className="mt-1 text-sm text-muted-foreground">
                        {kbTitle(job.kb)} · {formatDateTime(job.created_at)} · {t(`batch.status.${job.status}` as Key)}
                    </p>
                </div>
                {job.status === "running" ? (
                    <Button variant="secondary" onClick={() => act(() => api.stopBatch(id))} className="flex items-center gap-1.5">
                        <Square className="h-3.5 w-3.5" />
                        {t("batch.stop")}
                    </Button>
                ) : (
                    retry && (
                        <Button variant="secondary" onClick={() => act(() => api.resumeBatch(id))} className="flex items-center gap-1.5">
                            <Play className="h-3.5 w-3.5" />
                            {t("batch.continue")}
                        </Button>
                    )
                )}
                {(direct ? (["zip", "json"] as const) : (["csv", "json"] as const)).map((f) => (
                    <a
                        key={f}
                        href={api.batchExportUrl(id, f)}
                        className="flex items-center gap-1.5 rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-medium hover:bg-muted"
                    >
                        <Download className="h-4 w-4" />
                        {f.toUpperCase()}
                    </a>
                ))}
                <SaveAsSet job={job} />
                {confirm ? (
                    <span className="flex items-center gap-2">
                        <span className="text-sm text-destructive">{t("batch.confirmDelete")}</span>
                        <Button variant="danger" onClick={() => api.deleteBatch(id).then(onDeleted, (e) => setError(errorText(e)))}>
                            {t("batch.delete")}
                        </Button>
                        <Button variant="secondary" onClick={() => setConfirm(false)}>
                            {t("chat.cancel")}
                        </Button>
                    </span>
                ) : (
                    <Button variant="danger" onClick={() => setConfirm(true)}>
                        {t("batch.delete")}
                    </Button>
                )}
            </div>
            <div className="flex flex-col gap-1.5">
                <Progress job={job} />
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
                    <span className="font-medium text-foreground">{t("batch.progress", { done: done(job), total: total(job) })}</span>
                    {(Object.keys(TONE) as BatchItemStatus[])
                        .filter((k) => k !== "pending" && job.counts[k])
                        .map((k) => (
                            <span key={k}>
                                {t(`batch.item.${k}` as Key)}: {job.counts[k]}
                            </span>
                        ))}
                </div>
                {started && <LoadingState text={t("batch.current", { doc: fileName(started.doc) })} startedAt={started.at} />}
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {direct ? (
                <>
                    <div className="rounded-xl border border-border bg-card px-4 py-3">
                        <div className="text-[12px] font-medium text-muted-foreground">{t("batch.instruction")}</div>
                        <p className="mt-1 whitespace-pre-wrap text-sm">{job.instruction}</p>
                    </div>
                    <div className="divide-y divide-border rounded-xl border border-border bg-card text-sm">
                        {items.map((it) => (
                            <DirectResult key={it.position} it={it} reading={reading(it)} />
                        ))}
                    </div>
                </>
            ) : (
                <div className="overflow-x-auto rounded-xl border border-border bg-card">
                    <table className="w-full text-sm">
                        <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
                            <tr>
                                <th className="px-3 py-2 font-medium">{t("batch.document")}</th>
                                <th className="px-3 py-2 font-medium">{t("batch.status")}</th>
                                {job.questions.map((q, i) => (
                                    <th key={i} className="min-w-48 px-3 py-2 font-medium">
                                        {q.question}
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border align-top">
                            {items.map((it) => (
                                <tr key={it.position}>
                                    <td className="max-w-64 px-3 py-2">
                                        <div className="break-all font-medium">{fileName(it.doc)}</div>
                                        {it.parts && it.parts > 1 && (
                                            <div className="text-[12px] text-muted-foreground">{t("batch.parts", { count: it.parts })}</div>
                                        )}
                                    </td>
                                    <td className="whitespace-nowrap px-3 py-2">
                                        <ItemStatus it={it} reading={reading(it)} />
                                    </td>
                                    {job.questions.map((q, i) => (
                                        <td key={i} className="px-3 py-2">
                                            {it.answers ? <AnswerCell a={(it.answers as BatchAnswer[])[i]} type={q.type} /> : null}
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </>
    );
}

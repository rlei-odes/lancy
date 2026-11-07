"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Download, Square, Play } from "lucide-react";
import { api, BatchAnswer, BatchItemStatus, BatchJob, QuestionType } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { fileName } from "@/lib/sources";
import { Button, errorText } from "@/components/admin-ui";

export const TONE: Record<BatchItemStatus, string> = {
    pending: "bg-muted text-muted-foreground",
    ok: "bg-primary/10 text-primary",
    too_long: "bg-warning-background text-warning",
    not_found: "bg-warning-background text-warning",
    error: "bg-destructive/10 text-destructive",
};

export const done = (j: BatchJob) => Object.entries(j.counts).reduce((n, [k, v]) => n + (k === "pending" ? 0 : (v ?? 0)), 0);
export const total = (j: BatchJob) => Object.values(j.counts).reduce((n, v) => n + (v ?? 0), 0);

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
                    <svg key={k} viewBox="0 0 1 1" preserveAspectRatio="none" className={cn("h-full", tone)} width={`${((job.counts[k] ?? 0) / t) * 100}%`}>
                        <rect width={1} height={1} className="fill-transparent" />
                    </svg>
                ) : null,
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

export function JobView({ id, kbTitle, onChanged, onDeleted }: { id: string; kbTitle: (kb: string) => string; onChanged: () => void; onDeleted: () => void }) {
    const { t } = useI18n();
    const [job, setJob] = useState<BatchJob | null>(null);
    const [confirm, setConfirm] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        () =>
            api
                .batchJob(id)
                .then((j) => {
                    setJob(j);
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
                {(["csv", "json"] as const).map((f) => (
                    <a
                        key={f}
                        href={api.batchExportUrl(id, f)}
                        className="flex items-center gap-1.5 rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-medium hover:bg-muted"
                    >
                        <Download className="h-4 w-4" />
                        {f.toUpperCase()}
                    </a>
                ))}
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
                    {job.status === "running" && job.current && <span className="truncate">{t("batch.current", { doc: fileName(job.current) })}</span>}
                </div>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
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
                                    <span className={cn("rounded px-1.5 py-0.5 text-[12px] font-medium", TONE[it.status])} title={it.error ?? undefined}>
                                        {t(`batch.item.${it.status}` as Key)}
                                    </span>
                                </td>
                                {job.questions.map((q, i) => (
                                    <td key={i} className="px-3 py-2">
                                        {it.answers ? <AnswerCell a={it.answers[i]} type={q.type} /> : null}
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </>
    );
}

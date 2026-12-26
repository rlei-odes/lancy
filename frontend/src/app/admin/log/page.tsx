"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import Link from "next/link";
import { AdminKb, api, LogEvent, LogKind, type LogPage, Queue } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { useLatest } from "@/lib/latest";
import { cn } from "@/lib/cn";
import { errorText, PageTitle } from "@/components/admin-ui";
import { duration, JobStep, seconds } from "@/components/job-progress";
import { Select } from "@/components/select";

const PAGE_SIZE = 50;
/** How often the running job is asked for again. */
const QUEUE_REFRESH_MS = 5000;
/** Every kind the backend logs (a new one fails the typecheck until it is listed here). */
const OUTCOMES: Record<LogKind, string[]> = {
    login: ["success", "failed", "blocked", "error"],
    ingest: ["indexed", "metadata_updated", "reindex_queued", "duplicate_file", "failed", "cancelled", "invalid", "valid", "deleted"],
    retention: ["success", "error"],
    admin: [
        "kb_deleted",
        "password_set",
        "document_source_set",
        "originals_cleared",
        "ingest_stopped",
        "ingest_started",
        "documents_deleted",
    ],
    original: ["changed", "refused", "unreachable", "not_found", "too_large"],
};
const RETENTION_COUNTS = ["conversations", "answer_records", "llm_exchanges", "events", "batch_jobs"] as const;

function Outcome({ outcome }: { outcome: string }) {
    const { t } = useI18n();
    const tone = ["success", "indexed", "valid"].includes(outcome)
        ? "bg-primary/10 text-primary"
        : ["failed", "error", "kb_deleted", "documents_deleted"].includes(outcome)
          ? "bg-destructive/10 text-destructive"
          : ["blocked", "cancelled", "invalid", "changed", "refused", "unreachable", "not_found", "too_large", "ingest_stopped"].includes(
                  outcome,
              )
            ? "bg-warning-background text-warning"
            : "bg-muted text-muted-foreground";
    return (
        <span className={cn("rounded px-1.5 py-0.5 font-mono text-[12px] font-medium", tone)}>{t(`log.outcome.${outcome}` as Key)}</span>
    );
}

const size = (bytes: number) =>
    bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
const took = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

/** What the event is about, and its details, in one line each. */
function describe(e: LogEvent, t: (key: Key, vars?: Record<string, string | number>) => string): [string, string] {
    if (e.kind === "login") return [e.username ?? "—", e.address ?? ""];
    if (e.kind === "retention")
        return [
            e.username ?? t("retention.automatic"),
            RETENTION_COUNTS.filter((k) => e.detail[k])
                .map((k) => t(`retention.count.${k}`, { count: e.detail[k]! }))
                .join(" · "),
        ];
    const d = e.detail;
    if (e.kind === "admin")
        return [
            e.username ?? "—",
            e.outcome === "kb_deleted"
                ? [
                      e.kb,
                      t("log.chunks", { count: d.chunks ?? 0 }),
                      t("log.versions", { count: d.versions ?? 0 }),
                      t("retention.count.batch_jobs", { count: d.batch_jobs ?? 0 }),
                  ].join(" · ")
                : e.outcome === "documents_deleted"
                  ? [
                        e.kb,
                        t("log.versions", { count: d.versions ?? 0 }),
                        ...(d.corpus_documents ? [t("log.corpusDocuments", { count: d.corpus_documents })] : []),
                        t("log.chunks", { count: d.chunks ?? 0 }),
                    ].join(" · ")
                  : e.outcome === "originals_cleared"
                    ? size(d.bytes ?? 0)
                    : [e.kb, e.subject].filter(Boolean).join(" · "),
        ];
    const what = [e.kb, e.subject, d.filename].filter(Boolean).join(" · ");
    const facts = [
        d.chunks !== undefined && t("log.chunks", { count: d.chunks }),
        d.versions !== undefined && t("log.versions", { count: d.versions }),
        d.bytes !== undefined && size(d.bytes),
        d.duration_ms !== undefined && took(d.duration_ms),
        d.same_file_as?.length && t("log.sameFileAs", { versions: d.same_file_as.join(", ") }),
        d.error,
    ].filter(Boolean);
    return [what, facts.join(" · ")];
}

/** The job being indexed now: the log lists only finished ones, so a long one would read as a halt. */
function RunningJobs() {
    const { t } = useI18n();
    const [queue, setQueue] = useState<Queue | null>(null);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        const load = () =>
            api
                .queue("", 1)
                .then((q) => {
                    setQueue(q);
                    setError(null);
                })
                .catch((e) => setError(errorText(e)));
        load();
        const timer = setInterval(() => {
            if (!document.hidden) load();
        }, QUEUE_REFRESH_MS);
        return () => clearInterval(timer);
    }, []);
    if (error) return <p className="text-sm text-destructive">{error}</p>;
    if (!queue || (queue.running.length === 0 && !queue.stopped)) return null;
    return (
        <Link
            href="/admin/queue"
            className="flex flex-col gap-1 rounded-xl border border-border bg-card px-4 py-3 text-sm hover:border-primary/40"
        >
            {queue.stopped && (
                <span className="font-medium text-warning">
                    {t("log.ingestStopped")} · {t("log.queued", { count: queue.queued.total })}
                </span>
            )}
            {queue.running.map((job) => (
                <span key={job.id} className="flex flex-wrap items-baseline gap-x-3">
                    <span className="font-medium text-primary">{t("log.running")}</span>
                    <span className="min-w-0 break-all">{job.filename ?? job.doc_id}</span>
                    <span className="tabular-nums text-muted-foreground">
                        <JobStep job={job} />
                        {job.started_at && ` · ${duration(seconds(job.started_at, queue.now))}`}
                        {` · ${t("log.queued", { count: queue.queued.total })}`}
                    </span>
                </span>
            ))}
        </Link>
    );
}

/** The event log: logins, ingestion results and retention runs, newest first. */
export default function LogPage() {
    const { t } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [kind, setKind] = useState<LogKind | "">("");
    const [outcome, setOutcome] = useState("");
    const [kb, setKb] = useState("");
    const [days, setDays] = useState("7");
    const [offset, setOffset] = useState(0);
    const [page, setPage] = useState<LogPage | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [debug, setDebug] = useState<boolean | null>(null);

    useEffect(() => {
        api.llmDebug()
            .then((r) => setDebug(r.on))
            .catch((e) => setError(errorText(e)));
    }, []);

    useEffect(() => {
        api.adminKbs()
            .then(setKbs)
            .catch((e) => setError(errorText(e)));
    }, []);

    const begin = useLatest();
    const load = useCallback(
        (at: number) => {
            const isLatest = begin();
            return api
                .events({ kind: kind || undefined, outcome, kb, days: days ? Number(days) : undefined, limit: PAGE_SIZE, offset: at })
                .then((p) => {
                    if (!isLatest()) return;
                    setPage(p);
                    setOffset(at);
                    setError(null);
                })
                .catch((e) => isLatest() && setError(errorText(e)));
        },
        [kind, outcome, kb, days, begin],
    );
    useEffect(() => {
        load(0);
    }, [load]);

    const outcomes = kind ? OUTCOMES[kind] : [...new Set(Object.values(OUTCOMES).flat())];

    const toggleDebug = () =>
        api
            .setLlmDebug(!debug)
            .then((r) => setDebug(r.on))
            .catch((e) => setError(errorText(e)));

    return (
        <>
            <PageTitle title={t("admin.log")} hint={t("log.hint")} />
            {debug !== null && (
                <div className="flex items-start gap-4 rounded-xl border border-border bg-card px-4 py-3">
                    <div className="min-w-0 flex-1">
                        <div className="font-medium">{t("log.debug")}</div>
                        <p className="text-[13px] text-muted-foreground">{t("log.debugHint")}</p>
                    </div>
                    <button
                        type="button"
                        role="switch"
                        aria-checked={debug}
                        aria-label={t("log.debug")}
                        onClick={toggleDebug}
                        className={cn(
                            "flex h-8 shrink-0 items-center gap-2 rounded-lg border px-3 text-sm font-medium",
                            debug
                                ? "border-warning bg-warning-background text-warning"
                                : "border-border text-muted-foreground hover:bg-muted",
                        )}
                    >
                        <span className={cn("h-2 w-2 rounded-full", debug ? "bg-warning" : "bg-muted-foreground/50")} />
                        {t(debug ? "log.debugOn" : "log.debugOff")}
                    </button>
                </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
                <Select
                    className="w-44"
                    value={kind}
                    label={t("log.kind")}
                    onChange={(v) => {
                        setKind(v as LogKind | "");
                        setOutcome("");
                    }}
                    options={[
                        { value: "", label: t("log.allKinds") },
                        ...(Object.keys(OUTCOMES) as LogKind[]).map((k) => ({ value: k, label: t(`log.kind.${k}`) })),
                    ]}
                />
                <Select
                    className="w-40"
                    value={outcome}
                    label={t("log.outcome")}
                    onChange={setOutcome}
                    options={[
                        { value: "", label: t("log.allOutcomes") },
                        ...outcomes.map((o) => ({ value: o, label: t(`log.outcome.${o}` as Key) })),
                    ]}
                />
                <Select
                    className="w-52"
                    value={kb}
                    label={t("chat.kb")}
                    onChange={setKb}
                    options={[{ value: "", label: t("log.allKbs") }, ...kbs.map((k) => ({ value: k.name, label: k.title }))]}
                />
                <Select
                    className="w-40"
                    value={days}
                    label={t("log.period")}
                    onChange={setDays}
                    options={[
                        { value: "1", label: t("log.days1") },
                        ...[7, 30, 90].map((n) => ({ value: String(n), label: t("log.days", { count: n }) })),
                        { value: "", label: t("log.allTime") },
                    ]}
                />
                <button
                    type="button"
                    onClick={() => load(offset)}
                    aria-label={t("log.refresh")}
                    className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                    <RefreshCw className="h-4 w-4" />
                </button>
            </div>
            <RunningJobs />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {page && page.events.length === 0 && <p className="text-sm text-muted-foreground">{t("log.none")}</p>}
            {page && page.events.length > 0 && (
                <div className="overflow-x-auto rounded-xl border border-border bg-card">
                    <table className="w-full text-left text-sm">
                        <thead className="border-b border-border text-[12px] text-muted-foreground">
                            <tr>
                                <th className="px-3 py-2 font-medium">{t("log.time")}</th>
                                <th className="px-3 py-2 font-medium">{t("log.kind")}</th>
                                <th className="px-3 py-2 font-medium">{t("log.outcome")}</th>
                                <th className="px-3 py-2 font-medium">{t("log.what")}</th>
                                <th className="px-3 py-2 font-medium">{t("log.detail")}</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {page.events.map((e) => {
                                const [what, detail] = describe(e, t);
                                return (
                                    <tr key={e.id} className="align-top">
                                        <td className="whitespace-nowrap px-3 py-2 text-[13px] text-muted-foreground">
                                            {formatDateTime(e.created_at)}
                                        </td>
                                        <td className="px-3 py-2 text-[13px]">{t(`log.kind.${e.kind}` as Key)}</td>
                                        <td className="px-3 py-2">
                                            <Outcome outcome={e.outcome} />
                                        </td>
                                        <td className="break-all px-3 py-2 text-[13px]">{what}</td>
                                        <td className="break-words px-3 py-2 text-[13px] text-muted-foreground">{detail}</td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}
            {page && page.total > PAGE_SIZE && (
                <div className="flex items-center justify-end gap-2 text-sm text-muted-foreground">
                    {t("log.range", { from: offset + 1, to: Math.min(offset + PAGE_SIZE, page.total), total: page.total })}
                    <button
                        type="button"
                        aria-label={t("log.previous")}
                        disabled={offset === 0}
                        onClick={() => load(Math.max(0, offset - PAGE_SIZE))}
                        className="rounded-lg p-1.5 hover:bg-muted disabled:opacity-40"
                    >
                        <ChevronLeft className="h-4 w-4" />
                    </button>
                    <button
                        type="button"
                        aria-label={t("log.next")}
                        disabled={offset + PAGE_SIZE >= page.total}
                        onClick={() => load(offset + PAGE_SIZE)}
                        className="rounded-lg p-1.5 hover:bg-muted disabled:opacity-40"
                    >
                        <ChevronRight className="h-4 w-4" />
                    </button>
                </div>
            )}
        </>
    );
}

"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { AdminKb, api, LogEvent, LogPage } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { errorText, formatDateTime, PageTitle } from "@/components/admin-ui";

const PAGE_SIZE = 50;
const OUTCOMES: Record<string, string[]> = {
    login: ["success", "failed", "blocked", "error"],
    ingest: ["indexed", "failed", "cancelled", "invalid", "valid", "deleted"],
    retention: ["success", "error"],
};
const RETENTION_COUNTS = ["conversations", "answer_records", "llm_exchanges", "events"] as const;
const select = "rounded-lg border border-border bg-card px-2 py-1.5 text-sm outline-none focus:border-primary";

function Outcome({ outcome }: { outcome: string }) {
    const { t } = useI18n();
    const tone = ["success", "indexed", "valid"].includes(outcome)
        ? "bg-primary/10 text-primary"
        : ["failed", "error"].includes(outcome)
          ? "bg-destructive/10 text-destructive"
          : ["blocked", "cancelled", "invalid"].includes(outcome)
            ? "bg-warning-background text-warning"
            : "bg-muted text-muted-foreground";
    return <span className={cn("rounded px-1.5 py-0.5 font-mono text-[12px] font-medium", tone)}>{t(`log.outcome.${outcome}` as Key)}</span>;
}

const size = (bytes: number) => (bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);
const duration = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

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
    const what = [e.kb, e.subject, d.filename].filter(Boolean).join(" · ");
    const facts = [
        d.chunks !== undefined && t("log.chunks", { count: d.chunks }),
        d.versions !== undefined && t("log.versions", { count: d.versions }),
        d.bytes !== undefined && size(d.bytes),
        d.duration_ms !== undefined && duration(d.duration_ms),
        d.error,
    ].filter(Boolean);
    return [what, facts.join(" · ")];
}

/** The event log: logins, ingestion results and retention runs, newest first. */
export default function LogPage() {
    const { t, locale } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [kind, setKind] = useState("");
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

    const load = useCallback(
        (at: number) =>
            api
                .events({ kind, outcome, kb, days: days ? Number(days) : undefined, limit: PAGE_SIZE, offset: at })
                .then((p) => {
                    setPage(p);
                    setOffset(at);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [kind, outcome, kb, days],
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
                            debug ? "border-warning bg-warning-background text-warning" : "border-border text-muted-foreground hover:bg-muted",
                        )}
                    >
                        <span className={cn("h-2 w-2 rounded-full", debug ? "bg-warning" : "bg-muted-foreground/50")} />
                        {t(debug ? "log.debugOn" : "log.debugOff")}
                    </button>
                </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
                <select
                    className={select}
                    value={kind}
                    aria-label={t("log.kind")}
                    onChange={(e) => {
                        setKind(e.target.value);
                        setOutcome("");
                    }}
                >
                    <option value="">{t("log.allKinds")}</option>
                    <option value="login">{t("log.kind.login")}</option>
                    <option value="ingest">{t("log.kind.ingest")}</option>
                    <option value="retention">{t("log.kind.retention")}</option>
                </select>
                <select className={select} value={outcome} aria-label={t("log.outcome")} onChange={(e) => setOutcome(e.target.value)}>
                    <option value="">{t("log.allOutcomes")}</option>
                    {outcomes.map((o) => (
                        <option key={o} value={o}>
                            {t(`log.outcome.${o}` as Key)}
                        </option>
                    ))}
                </select>
                <select className={select} value={kb} aria-label={t("chat.kb")} onChange={(e) => setKb(e.target.value)}>
                    <option value="">{t("log.allKbs")}</option>
                    {kbs.map((k) => (
                        <option key={k.name} value={k.name}>
                            {k.title}
                        </option>
                    ))}
                </select>
                <select className={select} value={days} aria-label={t("log.period")} onChange={(e) => setDays(e.target.value)}>
                    <option value="1">{t("log.days1")}</option>
                    <option value="7">{t("log.days", { count: 7 })}</option>
                    <option value="30">{t("log.days", { count: 30 })}</option>
                    <option value="90">{t("log.days", { count: 90 })}</option>
                    <option value="">{t("log.allTime")}</option>
                </select>
                <button
                    type="button"
                    onClick={() => load(offset)}
                    aria-label={t("log.refresh")}
                    className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                    <RefreshCw className="h-4 w-4" />
                </button>
            </div>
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
                                            {formatDateTime(e.created_at, locale)}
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

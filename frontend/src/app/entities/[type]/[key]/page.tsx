"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { AtSign, Calendar, ExternalLink, FileText, GitBranch, MessageSquarePlus, Sparkles } from "lucide-react";
import { api, ApiError, EntityTimeline, EntityTimelineDocument, EntityTimelineEvent } from "@/lib/api";
import { keepKb, pickKb } from "@/lib/answer-options";
import { formatDate, formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { Button, Card, errorText } from "@/components/admin-ui";
import { AppFrame, BackToChat, FrameContent, Sidebar } from "@/components/app-frame";
import { LoadingState } from "@/components/loading-state";
import { DocumentMarkdown } from "@/components/markdown";
import { Select } from "@/components/select";

type KindFilter = "all" | "erp" | "docs";

type TimelineEntry =
    | { kind: "event"; date: string; key: string; event: EntityTimelineEvent }
    | { kind: "doc"; date: string; key: string; doc: EntityTimelineDocument };

function EntityTimelineContent() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const params = useParams<{ type: string; key: string }>();
    const searchParams = useSearchParams();
    const router = useRouter();

    const entityType = decodeURIComponent(params.type);
    const entityKey = decodeURIComponent(params.key);
    const paramKb = searchParams.get("kb") ?? "";

    const [kb, setKb] = useState(paramKb);
    const [includeMentions, setIncludeMentions] = useState(true);
    const [kindFilter, setKindFilter] = useState<KindFilter>("all");
    const [data, setData] = useState<EntityTimeline | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (!me || me.kbs.length === 0) return;
        if (!kb || !me.kbs.some((k) => k.name === kb)) {
            const next = pickKb(me.kbs, paramKb);
            setKb(next);
            if (paramKb && next === paramKb) keepKb(next);
        }
    }, [me, kb, paramKb]);

    const load = useCallback(() => {
        if (!kb) return;
        setLoading(true);
        setError(null);
        api.entityTimeline(kb, entityType, entityKey, includeMentions)
            .then((res) => setData(res))
            .catch((e) => setError(e instanceof ApiError && e.status === 404 ? t("entity.notFound") : errorText(e)))
            .finally(() => setLoading(false));
    }, [kb, entityType, entityKey, includeMentions, t]);

    useEffect(() => {
        load();
    }, [load]);

    const timelineEntries = useMemo<TimelineEntry[]>(() => {
        if (!data) return [];
        const items: TimelineEntry[] = [];
        if (kindFilter === "all" || kindFilter === "erp") {
            for (const ev of data.events) {
                items.push({ kind: "event", date: ev.event_date || "", key: `ev:${ev.id}`, event: ev });
            }
        }
        if (kindFilter === "all" || kindFilter === "docs") {
            for (const doc of data.documents) {
                items.push({ kind: "doc", date: doc.doc_date || "", key: `doc:${doc.doc}`, doc });
            }
        }
        items.sort((a, b) => {
            if (a.date !== b.date) return b.date.localeCompare(a.date);
            return a.key.localeCompare(b.key);
        });
        return items;
    }, [data, kindFilter]);

    if (!me) return null;

    const askHref = data
        ? `/?${new URLSearchParams({
              kb,
              entity: `${data.entity.type}:${data.entity.key}`,
              ...(data.entity.label ? { entity_label: data.entity.label } : {}),
          })}`
        : "/";

    return (
        <AppFrame
            sidebar={
                <Sidebar title={t("entity.timelineTitle")} action={<BackToChat />} me={me} onLogout={logout} here="chat">
                    <div className="flex flex-col gap-4 px-2 py-2">
                        {me.kbs.length > 1 && (
                            <Select
                                label={t("chat.kb")}
                                value={kb}
                                onChange={(nextKb) => {
                                    keepKb(nextKb);
                                    setKb(nextKb);
                                    router.replace(
                                        `/entities/${encodeURIComponent(entityType)}/${encodeURIComponent(entityKey)}?kb=${encodeURIComponent(nextKb)}`,
                                    );
                                }}
                                options={me.kbs.map((item) => ({ value: item.name, label: item.title }))}
                            />
                        )}
                        {data && (
                            <div className="flex flex-col gap-2 rounded-lg border border-border bg-background/60 p-3 text-xs">
                                <div className="flex items-center justify-between text-muted-foreground">
                                    <span>{t("entity.role.subject")}</span>
                                    <span className="font-mono font-medium text-foreground">{data.counts.documents_subject}</span>
                                </div>
                                <div className="flex items-center justify-between text-muted-foreground">
                                    <span>{t("entity.role.mention")}</span>
                                    <span className="font-mono font-medium text-foreground">{data.counts.documents_mention}</span>
                                </div>
                                <div className="flex items-center justify-between text-muted-foreground">
                                    <span>{t("entity.filterErp")}</span>
                                    <span className="font-mono font-medium text-foreground">{data.counts.erp_events}</span>
                                </div>
                                {data.counts.per_year.length > 0 && (
                                    <div className="mt-1 border-t border-border pt-2">
                                        {data.counts.per_year.map((y) => (
                                            <div key={y.year} className="flex items-center justify-between py-0.5 text-muted-foreground">
                                                <span>{y.year}</span>
                                                <span className="font-mono">{y.count}</span>
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </div>
                        )}
                    </div>
                </Sidebar>
            }
        >
            <FrameContent className="max-w-[960px] gap-4">
                {loading && !data ? (
                    <LoadingState text={t("entity.timelineTitle")} />
                ) : error ? (
                    <Card>
                        <p className="text-sm text-destructive">{error}</p>
                    </Card>
                ) : data ? (
                    <>
                        <Card>
                            <div className="flex flex-wrap items-start justify-between gap-3">
                                <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <span className="rounded bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                                            {data.entity.type_label}
                                        </span>
                                        <h1 className="flex items-center gap-1 font-mono text-2xl font-semibold">
                                            <AtSign className="h-5 w-5 text-primary" aria-hidden />
                                            {data.entity.key}
                                        </h1>
                                        {data.entity.status && (
                                            <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
                                                {data.entity.status}
                                            </span>
                                        )}
                                        {!data.entity.active && (
                                            <span className="rounded-full bg-warning-background px-2.5 py-0.5 text-xs font-medium text-warning">
                                                {t("entity.inactive")}
                                            </span>
                                        )}
                                    </div>
                                    {data.entity.label && <p className="mt-1 text-base text-muted-foreground">{data.entity.label}</p>}
                                </div>
                                <Link href={askHref}>
                                    <Button>
                                        <MessageSquarePlus className="h-4 w-4" />
                                        {t("entity.askAbout", { key: data.entity.key })}
                                    </Button>
                                </Link>
                            </div>

                            {data.entity.aliases.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                                    <span className="font-medium text-muted-foreground">{t("entity.aliases")}:</span>
                                    {data.entity.aliases.map((a) => (
                                        <span key={a.alias} className="rounded bg-muted px-2 py-0.5 font-mono text-foreground">
                                            {a.alias}
                                            {a.kind && <span className="ml-1 font-sans text-muted-foreground">({a.kind})</span>}
                                        </span>
                                    ))}
                                </div>
                            )}

                            {Object.keys(data.entity.attributes).length > 0 && (
                                <dl className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
                                    {Object.entries(data.entity.attributes).map(([k, v]) => (
                                        <div key={k} className="flex items-center gap-1.5">
                                            <dt className="text-muted-foreground">{k}:</dt>
                                            <dd className="font-medium">{String(v)}</dd>
                                        </div>
                                    ))}
                                </dl>
                            )}

                            {data.entity.relations.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                                    <GitBranch className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                                    <span className="font-medium text-muted-foreground">{t("entity.relations")}:</span>
                                    {data.entity.relations.map((rel, i) => (
                                        <Link
                                            key={`${rel.direction}:${rel.rel}:${rel.target_type}:${rel.target_key}:${i}`}
                                            href={`/entities/${encodeURIComponent(rel.target_type)}/${encodeURIComponent(rel.target_key)}?kb=${encodeURIComponent(kb)}`}
                                            className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-0.5 hover:border-primary hover:text-primary"
                                        >
                                            <span className="text-muted-foreground">{rel.rel}</span>
                                            <span className="font-mono font-medium">{rel.target_key}</span>
                                            {rel.target_label && <span className="text-muted-foreground">· {rel.target_label}</span>}
                                        </Link>
                                    ))}
                                </div>
                            )}
                        </Card>

                        <Card>
                            <div className="flex items-center justify-between gap-2">
                                <h2 className="flex items-center gap-2 font-semibold">
                                    <Sparkles className="h-4 w-4 text-primary" aria-hidden />
                                    {t("entity.brief")}
                                </h2>
                                {data.brief && (
                                    <span className="text-xs text-muted-foreground">
                                        {data.brief.model} · {formatDateTime(data.brief.updated_at)}
                                    </span>
                                )}
                            </div>
                            {data.brief ? (
                                <div className="text-sm leading-relaxed [&_li+li]:mt-1">
                                    <DocumentMarkdown text={data.brief.summary} />
                                </div>
                            ) : (
                                <p className="text-sm text-muted-foreground">{t("entity.briefPending")}</p>
                            )}
                        </Card>

                        <Card>
                            <div className="flex flex-wrap items-center justify-between gap-3">
                                <h2 className="flex items-center gap-2 font-semibold">
                                    <Calendar className="h-4 w-4 text-muted-foreground" aria-hidden />
                                    {t("entity.timelineTitle")}
                                </h2>
                                <div className="flex flex-wrap items-center gap-3">
                                    <div className="flex gap-1 rounded-lg bg-muted p-1 text-xs">
                                        {(
                                            [
                                                ["all", "entity.filterAll"],
                                                ["erp", "entity.filterErp"],
                                                ["docs", "entity.filterDocs"],
                                            ] as const
                                        ).map(([k, labelKey]) => (
                                            <button
                                                key={k}
                                                type="button"
                                                onClick={() => setKindFilter(k)}
                                                className={cn(
                                                    "rounded-md px-2.5 py-1",
                                                    kindFilter === k ? "bg-card font-medium shadow-sm" : "text-muted-foreground",
                                                )}
                                            >
                                                {t(labelKey)}
                                            </button>
                                        ))}
                                    </div>
                                    <label className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                                        <input
                                            type="checkbox"
                                            className="h-3.5 w-3.5 accent-primary"
                                            checked={includeMentions}
                                            onChange={(e) => setIncludeMentions(e.target.checked)}
                                        />
                                        {t("entity.includeMentions")}
                                    </label>
                                </div>
                            </div>

                            {timelineEntries.length === 0 ? (
                                <p className="text-sm text-muted-foreground">{t("entity.noTimelineItems")}</p>
                            ) : (
                                <ol className="flex flex-col divide-y divide-border">
                                    {timelineEntries.map((entry) =>
                                        entry.kind === "event" ? (
                                            <li key={entry.key} className="flex flex-col gap-1.5 py-3 sm:flex-row sm:items-start sm:gap-4">
                                                <div className="w-28 shrink-0 font-mono text-xs text-muted-foreground">
                                                    {entry.date ? formatDate(entry.date) : "—"}
                                                </div>
                                                <div className="min-w-0 flex-1">
                                                    <div className="flex flex-wrap items-center gap-1.5">
                                                        <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[11px] font-medium text-primary">
                                                            {t(`entity.origin.${entry.event.origin}` as Key)}
                                                        </span>
                                                        {entry.event.category && (
                                                            <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                                                {entry.event.category}
                                                            </span>
                                                        )}
                                                        {entry.event.references.map((ref) => (
                                                            <span
                                                                key={ref.ref}
                                                                className="rounded border border-border px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
                                                            >
                                                                {ref.ref}
                                                            </span>
                                                        ))}
                                                    </div>
                                                    <p className="mt-1 text-sm">{entry.event.summary}</p>
                                                </div>
                                            </li>
                                        ) : (
                                            <li key={entry.key} className="flex flex-col gap-1.5 py-3 sm:flex-row sm:items-start sm:gap-4">
                                                <div className="w-28 shrink-0 font-mono text-xs text-muted-foreground">
                                                    {entry.date ? formatDate(entry.date) : "—"}
                                                </div>
                                                <div className="min-w-0 flex-1">
                                                    <div className="flex flex-wrap items-center gap-1.5">
                                                        <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                                                        <span className="font-medium text-sm">{entry.doc.title || entry.doc.filename}</span>
                                                        <span
                                                            className={cn(
                                                                "rounded px-1.5 py-0.5 text-[11px] font-medium",
                                                                entry.doc.role === "subject"
                                                                    ? "bg-primary/10 text-primary"
                                                                    : "bg-muted text-muted-foreground",
                                                            )}
                                                        >
                                                            {t(`entity.role.${entry.doc.role}` as Key)}
                                                        </span>
                                                        <span className="text-[11px] text-muted-foreground">
                                                            {entry.doc.source} · {Math.round(entry.doc.confidence * 100)}%
                                                        </span>
                                                        {entry.doc.external_url && (
                                                            <a
                                                                href={entry.doc.external_url}
                                                                target="_blank"
                                                                rel="noreferrer"
                                                                className="ml-auto inline-flex items-center gap-1 text-xs text-primary hover:underline"
                                                            >
                                                                <ExternalLink className="h-3 w-3" />
                                                                DMS
                                                            </a>
                                                        )}
                                                    </div>
                                                    <div className="mt-0.5 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
                                                        {entry.doc.doc_id && <span className="font-mono">{entry.doc.doc_id}</span>}
                                                        {entry.doc.revision && <span>Rev {entry.doc.revision}</span>}
                                                        {entry.doc.document_type && <span>· {entry.doc.document_type}</span>}
                                                        {!entry.doc.current && (
                                                            <span className="text-warning">· {t("docs.superseded")}</span>
                                                        )}
                                                    </div>
                                                </div>
                                            </li>
                                        ),
                                    )}
                                </ol>
                            )}
                        </Card>
                    </>
                ) : null}
            </FrameContent>
        </AppFrame>
    );
}

export default function EntityTimelinePage() {
    return (
        <Suspense>
            <EntityTimelineContent />
        </Suspense>
    );
}

"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { MessageSquarePlus, Sparkles } from "lucide-react";
import { api, ApiError, EntityTimeline } from "@/lib/api";
import { keepKb, pickKb } from "@/lib/answer-options";
import { formatDateTime } from "@/lib/dates";
import { cn } from "@/lib/cn";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { Button, Card, errorText } from "@/components/admin-ui";
import { AppFrame, BackToChat, FrameContent, Sidebar } from "@/components/app-frame";
import { EntityIcon, entityHref } from "@/components/entity-icon";
import { Timeline } from "@/components/entity-timeline";
import { LoadingState } from "@/components/loading-state";
import { DocumentMarkdown } from "@/components/markdown";
import { Select } from "@/components/select";

/** The years shown in full: this one and the one before. */
const FIRST_YEAR = new Date().getFullYear() - 1;

/** The context brief, folded to its first lines so the timeline stays in sight. */
function Brief({ text }: { text: string }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const long = text.length > 500;
    return (
        <div className="flex flex-col items-start gap-2">
            <div
                className={cn(
                    "w-full text-sm leading-relaxed [&_li+li]:mt-1",
                    long && !open && "max-h-24 overflow-hidden [mask-image:linear-gradient(to_bottom,black_60%,transparent)]",
                )}
            >
                <DocumentMarkdown text={text} />
            </div>
            {long && (
                <button
                    type="button"
                    onClick={() => setOpen(!open)}
                    aria-expanded={open}
                    className="rounded-md text-[13px] font-medium text-primary hover:underline"
                >
                    {t(open ? "entity.briefLess" : "entity.briefMore")}
                </button>
            )}
        </div>
    );
}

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
        api.entityTimeline(kb, entityType, entityKey, includeMentions, { from: FIRST_YEAR })
            .then((res) => setData(res))
            .catch((e) => setError(e instanceof ApiError && e.status === 404 ? t("entity.notFound") : errorText(e)))
            .finally(() => setLoading(false));
    }, [kb, entityType, entityKey, includeMentions, t]);

    useEffect(() => {
        load();
    }, [load]);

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
                    <div className="flex flex-1 flex-col gap-4 px-2 py-2">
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
                            </div>
                        )}
                    </div>
                </Sidebar>
            }
        >
            <FrameContent className="max-w-[1080px] gap-4">
                {loading && !data ? (
                    <LoadingState text={t("entity.timelineTitle")} />
                ) : error ? (
                    <Card>
                        <p className="text-sm text-destructive">{error}</p>
                    </Card>
                ) : data ? (
                    <>
                        <header className="flex flex-wrap items-start gap-4">
                            <span className="flex h-13 w-13 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                                <EntityIcon type={data.entity.type} className="h-7 w-7" />
                            </span>
                            <div className="min-w-0 flex-1">
                                <h1 className="text-2xl font-semibold leading-tight">{data.entity.label || data.entity.key}</h1>
                                <dl className="mt-1.5 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-sm">
                                    <div className="flex gap-1.5">
                                        <dt className="text-muted-foreground">{data.entity.type_label}</dt>
                                        <dd className="font-mono">{data.entity.key}</dd>
                                    </div>
                                    {data.entity.status && data.entity.active && (
                                        <div className="flex gap-1.5">
                                            <dt className="text-muted-foreground">{t("entity.status")}</dt>
                                            <dd>{data.entity.status}</dd>
                                        </div>
                                    )}
                                    {Object.entries(data.entity.attributes).map(([k, v]) => (
                                        <div key={k} className="flex gap-1.5">
                                            <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
                                            <dd>{String(v)}</dd>
                                        </div>
                                    ))}
                                    {data.entity.aliases.length > 0 && (
                                        <div className="flex gap-1.5">
                                            <dt className="text-muted-foreground">{t("entity.aliases")}</dt>
                                            <dd>{data.entity.aliases.map((a) => a.alias).join(", ")}</dd>
                                        </div>
                                    )}
                                    {!data.entity.active && (
                                        <span className="rounded-full bg-warning-background px-2.5 text-xs font-medium text-warning">
                                            {t("entity.inactive")}
                                        </span>
                                    )}
                                </dl>
                                {data.entity.relations.length > 0 && (
                                    <ul aria-label={t("entity.relations")} className="mt-2.5 flex flex-wrap gap-1.5">
                                        {data.entity.relations.map((rel, i) => (
                                            <li key={`${rel.direction}:${rel.rel}:${rel.target_type}:${rel.target_key}:${i}`}>
                                                <Link
                                                    href={entityHref(kb, rel.target_type, rel.target_key)}
                                                    title={rel.rel}
                                                    className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-2 py-0.5 text-[13px] hover:border-primary/50"
                                                >
                                                    <EntityIcon type={rel.target_type} className="h-3.5 w-3.5 text-muted-foreground" />
                                                    {rel.target_label || rel.target_key}
                                                </Link>
                                            </li>
                                        ))}
                                    </ul>
                                )}
                            </div>
                            <Link href={askHref}>
                                <Button>
                                    <MessageSquarePlus className="h-4 w-4" />
                                    {t("entity.askAbout", { key: data.entity.key })}
                                </Button>
                            </Link>
                        </header>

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
                                <Brief key={`${data.kb}:${data.entity.id}`} text={data.brief.summary} />
                            ) : (
                                <p className="text-sm text-muted-foreground">{t("entity.briefPending")}</p>
                            )}
                        </Card>

                        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
                            <h2 className="text-lg font-semibold">{t("entity.timelineTitle")}</h2>
                            <label className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground">
                                <input
                                    type="checkbox"
                                    className="h-3.5 w-3.5 accent-primary"
                                    checked={includeMentions}
                                    onChange={(e) => setIncludeMentions(e.target.checked)}
                                />
                                {t("entity.includeMentions")}
                            </label>
                        </div>
                        <Timeline
                            key={`${data.kb}:${data.entity.id}`}
                            data={data}
                            kb={data.kb}
                            firstYear={FIRST_YEAR}
                            includeMentions={includeMentions}
                        />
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

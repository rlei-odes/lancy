"use client";

import { ReactNode, useEffect, useState } from "react";
import { AdminKb, api, UsageStats } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { errorText, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";

function Tile({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
    const { locale } = useI18n();
    return (
        <div className="flex flex-col gap-0.5 rounded-xl border border-border bg-card px-4 py-3">
            <span className="text-[12px] text-muted-foreground">{label}</span>
            <span className="text-2xl font-semibold tabular-nums">{typeof value === "number" ? value.toLocaleString(locale) : value}</span>
            {note && <span className="text-[12px] text-muted-foreground">{note}</span>}
        </div>
    );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
    return (
        <section className="flex flex-col gap-3">
            <h2 className="font-semibold">{title}</h2>
            {children}
        </section>
    );
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;
/** How long since `iso`, in the two largest units: 3 d 4 h, 5 h 12 min, 12 min. */
function uptime(iso: string, t: ReturnType<typeof useI18n>["t"]): string {
    const minutes = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60_000));
    const hours = Math.floor(minutes / 60);
    if (hours >= 24) return t("stats.uptimeDays", { days: Math.floor(hours / 24), hours: hours % 24 });
    if (hours >= 1) return t("stats.uptimeHours", { hours, minutes: minutes % 60 });
    return t("stats.uptimeMinutes", { minutes });
}

const bytes = (n: number) => (n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(0)} MB` : `${(n / 1024 ** 3).toFixed(1)} GB`);

/** Answers per day: one series, so one color and no legend (the title names
 *  it); thin bars rounded at the top and standing on the baseline, a 2px gap
 *  between them; the hovered day named above the chart; the counts also as
 *  a table. */
function PerDay({ days }: { days: [string, number][] }) {
    const { t } = useI18n();
    const [hover, setHover] = useState<number | null>(null);
    const max = Math.max(1, ...days.map(([, n]) => n));
    const W = 10; // per day, in viewBox units; the bar leaves a gap of 2
    const H = 100;
    const bar = (i: number, n: number) => {
        const h = Math.max(n ? 1.5 : 0, (n / max) * H);
        const x = i * W + 1;
        const w = W - 2;
        const r = Math.min(2, h, w / 2);
        return `M${x},${H} V${H - h + r} Q${x},${H - h} ${x + r},${H - h} H${x + w - r} Q${x + w},${H - h} ${x + w},${H - h + r} V${H} Z`;
    };
    return (
        <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-4 py-3">
            <div className="flex justify-between text-[12px] text-muted-foreground">
                <span>{t("stats.perDay")}</span>
                <span className="text-foreground">{hover !== null ? `${formatDate(days[hover][0])}: ${days[hover][1]}` : ""}</span>
            </div>
            <svg
                viewBox={`0 0 ${days.length * W} ${H}`}
                preserveAspectRatio="none"
                className="h-28 w-full"
                role="img"
                aria-label={t("stats.perDay")}
            >
                <line
                    x1={0}
                    y1={H}
                    x2={days.length * W}
                    y2={H}
                    className="stroke-border"
                    strokeWidth={1}
                    vectorEffect="non-scaling-stroke"
                />
                {days.map(([day, n], i) => (
                    <g key={day} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                        {/* The hit area is the whole column, wider than the bar. */}
                        <rect x={i * W} y={0} width={W} height={H} className="fill-transparent" />
                        {n > 0 && <path d={bar(i, n)} className={cn("fill-primary", hover === i && "opacity-80")} />}
                    </g>
                ))}
            </svg>
            <div className="flex justify-between text-[11px] text-muted-foreground">
                <span>{formatDate(days[0][0])}</span>
                <span>{t("stats.max", { count: max })}</span>
                <span>{formatDate(days[days.length - 1][0])}</span>
            </div>
            <details className="text-[12px] text-muted-foreground">
                <summary className="cursor-pointer">{t("stats.asTable")}</summary>
                <table className="mt-1">
                    <tbody>
                        {days
                            .filter(([, n]) => n > 0)
                            .map(([day, n]) => (
                                <tr key={day}>
                                    <td className="pr-4">{formatDate(day)}</td>
                                    <td className="text-right tabular-nums">{n}</td>
                                </tr>
                            ))}
                    </tbody>
                </table>
            </details>
        </div>
    );
}

function Counts({ counts, prefix }: { counts: Record<string, number>; prefix: string }) {
    const { t } = useI18n();
    const entries = Object.entries(counts).filter(([k]) => k !== "users");
    if (!entries.length) return <p className="text-sm text-muted-foreground">{t("stats.none")}</p>;
    return (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {entries.map(([k, n]) => (
                <Tile key={k} label={t(`${prefix}.${k}` as Key)} value={n} />
            ))}
        </div>
    );
}

/** Usage: answers, speed, logins, ingestion, and what the database and index hold. */
export default function StatsPage() {
    const { t, locale } = useI18n();
    const [days, setDays] = useState(30);
    const [stats, setStats] = useState<UsageStats | null>(null);
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        Promise.all([api.stats(days), api.adminKbs()])
            .then(([s, list]) => {
                setStats(s);
                setKbs(list);
                setError(null);
            })
            .catch((e) => setError(errorText(e)));
    }, [days]);

    const a = stats?.answers;
    const share = (n: number) => (a && a.total ? `${Math.round((n / a.total) * 100)} %` : "–");
    const title = (kb: string) => kbs.find((k) => k.name === kb)?.title;

    return (
        <>
            <PageTitle title={t("stats.title")} hint={t("stats.hint")} />
            <Select
                className="w-44"
                value={String(days)}
                label={t("log.period")}
                onChange={(v) => setDays(Number(v))}
                options={[7, 30, 90, 365].map((d) => ({ value: String(d), label: t("log.days", { count: d }) }))}
            />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {stats && a && (
                <>
                    <Section title={t("stats.answers")}>
                        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                            <Tile label={t("stats.answers")} value={a.total} />
                            <Tile label={t("stats.users")} value={a.users} />
                            <Tile
                                label={t("stats.followUps")}
                                value={a.follow_ups}
                                note={t("stats.inConversations", { count: a.in_conversations })}
                            />
                            <Tile label={t("stats.agent")} value={share(a.agent)} note={t("stats.agentCount", { count: a.agent })} />
                        </div>
                        <PerDay days={a.per_day} />
                        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                            {["answered", "partial", "insufficient_evidence", "failed", "stopped"].map((st) => (
                                <Tile
                                    key={st}
                                    label={t(`stats.status.${st}` as Key)}
                                    value={a.status[st] ?? 0}
                                    note={share(a.status[st] ?? 0)}
                                />
                            ))}
                        </div>
                        {Object.keys(a.per_kb).length > 0 && (
                            <table className="w-full max-w-md text-sm">
                                <tbody className="divide-y divide-border">
                                    {Object.entries(a.per_kb).map(([kb, n]) => (
                                        <tr key={kb}>
                                            <td className="py-1.5">
                                                {title(kb) ?? <span className="font-mono text-muted-foreground">{kb}</span>}
                                            </td>
                                            <td className="py-1.5 text-right tabular-nums">{n}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        )}
                    </Section>
                    <Section title={t("stats.speed")}>
                        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                            <Tile
                                label={t("stats.generate")}
                                value={a.generate_ms ? seconds(a.generate_ms.median) : "–"}
                                note={a.generate_ms ? t("stats.p95", { value: seconds(a.generate_ms.p95) }) : undefined}
                            />
                            <Tile
                                label={t("stats.total")}
                                value={a.total_ms ? seconds(a.total_ms.median) : "–"}
                                note={a.total_ms ? t("stats.p95", { value: seconds(a.total_ms.p95) }) : undefined}
                            />
                            <Tile
                                label={t("stats.tokensPerS")}
                                value={a.tokens_per_s ? Math.round(a.tokens_per_s.median) : "–"}
                                note={t("stats.tokens", {
                                    prompt: a.prompt_tokens.toLocaleString(locale),
                                    completion: a.completion_tokens.toLocaleString(locale),
                                })}
                            />
                        </div>
                    </Section>
                    <Section title={t("stats.logins")}>
                        <Counts counts={stats.logins} prefix="log.outcome" />
                    </Section>
                    <Section title={t("stats.ingest")}>
                        <Counts counts={stats.ingest} prefix="log.outcome" />
                    </Section>
                    <Section title={t("stats.database")}>
                        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                            {Object.entries(stats.database).map(([k, n]) => (
                                <Tile key={k} label={t(`stats.db.${k}` as Key)} value={n.toLocaleString(locale)} />
                            ))}
                            <Tile label={t("stats.indexSize")} value={bytes(stats.index.bytes)} />
                        </div>
                        <table className="w-full text-sm">
                            <thead className="text-[12px] text-muted-foreground">
                                <tr>
                                    <th className="py-1.5 text-left font-medium">{t("chat.kb")}</th>
                                    <th className="py-1.5 text-right font-medium">{t("documents.title")}</th>
                                    <th className="py-1.5 text-right font-medium">{t("documents.chunks")}</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {stats.index.kbs.map((k) => (
                                    <tr key={k.kb}>
                                        <td className="py-1.5">
                                            {title(k.kb) ?? (
                                                <span className="text-muted-foreground">
                                                    <span className="font-mono">{k.kb}</span> · {t("stats.unregistered")}
                                                </span>
                                            )}
                                        </td>
                                        <td className="py-1.5 text-right tabular-nums">{k.documents.toLocaleString(locale)}</td>
                                        <td className="py-1.5 text-right tabular-nums">{k.chunks.toLocaleString(locale)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </Section>
                    <Section title={t("stats.server")}>
                        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                            <Tile label={t("stats.version")} value={stats.server.version} />
                            <Tile
                                label={t("stats.uptime")}
                                value={uptime(stats.server.started_at, t)}
                                note={t("stats.since", { when: formatDateTime(stats.server.started_at) })}
                            />
                        </div>
                    </Section>
                </>
            )}
        </>
    );
}

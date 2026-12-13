"use client";

import { useEffect, useState } from "react";
import { api, KbStats } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { fileName } from "@/lib/sources";
import { errorText } from "@/components/admin-ui";

type Bar = { label: string; value: number };

/** A distribution as bars (one series: one colour, no legend), the hovered bar named above; the same numbers as a table on request. */
function Histogram({ title, bars, tip, unit }: { title: string; bars: Bar[]; tip: (b: Bar) => string; unit: string }) {
    const { t, locale } = useI18n();
    const [hover, setHover] = useState<number | null>(null);
    const [table, setTable] = useState(false);
    const max = Math.max(1, ...bars.map((b) => b.value));
    const W = 10; // per bar, in viewBox units; the bar leaves a gap of 2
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
            <div className="flex items-baseline justify-between gap-3 text-[12px] text-muted-foreground">
                <span className="font-medium text-foreground">{title}</span>
                <span className="ml-auto text-foreground">{hover !== null ? tip(bars[hover]) : ""}</span>
                <button type="button" onClick={() => setTable((v) => !v)} aria-pressed={table} className="text-primary hover:underline">
                    {t(table ? "kbstats.chart" : "kbstats.table")}
                </button>
            </div>
            {table ? (
                <table className="text-[13px]">
                    <thead className="text-left text-[12px] text-muted-foreground">
                        <tr>
                            <th className="py-1 font-medium">{unit}</th>
                            <th className="py-1 text-right font-medium">{t("kbstats.count")}</th>
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-border tabular-nums">
                        {bars.map((b) => (
                            <tr key={b.label}>
                                <td className="py-1">{b.label}</td>
                                <td className="py-1 text-right">{b.value.toLocaleString(locale)}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            ) : (
                <>
                    <svg
                        viewBox={`0 0 ${bars.length * W} ${H}`}
                        preserveAspectRatio="none"
                        className="h-32 w-full"
                        role="img"
                        aria-label={title}
                    >
                        <line
                            x1={0}
                            y1={H}
                            x2={bars.length * W}
                            y2={H}
                            className="stroke-border"
                            strokeWidth={1}
                            vectorEffect="non-scaling-stroke"
                        />
                        {bars.map((b, i) => (
                            <g key={b.label} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                                {/* The hit area is the whole column, wider than the bar. */}
                                <rect x={i * W} y={0} width={W} height={H} className="fill-transparent" />
                                <path d={bar(i, b.value)} className={cn("fill-primary", hover === i && "opacity-75")} />
                            </g>
                        ))}
                    </svg>
                    <div className="flex justify-between text-[11px] text-muted-foreground">
                        <span>{bars[0]?.label}</span>
                        <span>{t("stats.max", { count: max })}</span>
                        <span>{bars[bars.length - 1]?.label}</span>
                    </div>
                </>
            )}
        </div>
    );
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
    return (
        <div className="flex flex-col gap-0.5 rounded-xl border border-border bg-card px-4 py-3" title={hint}>
            <span className="text-[12px] text-muted-foreground">{label}</span>
            <span className="text-xl font-semibold tabular-nums">{value}</span>
        </div>
    );
}

/** A KB at a glance: its size, how big its chunks are, how many each document has, and the chunks to look at. */
export function KbStatsView({ kb }: { kb: string }) {
    const { t, locale } = useI18n();
    const [stats, setStats] = useState<KbStats | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        setStats(null);
        api.kbStats(kb)
            .then(setStats)
            .catch((e) => setError(errorText(e)));
    }, [kb]);

    if (error) return <p className="text-sm text-destructive">{error}</p>;
    if (!stats) return null;
    if (!stats.tokens || !stats.chunks_per_document) return <p className="text-sm text-muted-foreground">{t("kbstats.empty")}</p>;
    const n = (v: number) => v.toLocaleString(locale);
    const width = stats.tokens.histogram.length > 1 ? stats.tokens.histogram[1][0] - stats.tokens.histogram[0][0] : 1;
    const perDoc = stats.chunks_per_document.histogram;
    const docWidth = perDoc.length > 1 ? perDoc[1][0] - perDoc[0][0] : 1;
    const range = (low: number, w: number) => (w === 1 ? String(low) : `${low}–${low + w - 1}`);

    return (
        <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Tile label={t("kbstats.documents")} value={n(stats.documents)} />
                <Tile label={t("kbstats.chunks")} value={n(stats.chunks)} />
                <Tile label={t("kbstats.medianTokens")} value={n(Math.round(stats.tokens.percentiles["50.0"] ?? 0))} />
                <Tile label={t("kbstats.p95Tokens")} value={n(Math.round(stats.tokens.percentiles["95.0"] ?? 0))} />
                <Tile label={t("kbstats.short")} value={n(stats.flags.short)} hint={t("kbstats.shortHint")} />
                <Tile label={t("kbstats.overLimit")} value={n(stats.flags.over_chunk_limit)} hint={t("kbstats.overLimitHint")} />
                <Tile label={t("kbstats.overRerank")} value={n(stats.flags.over_rerank_budget)} hint={t("kbstats.overRerankHint")} />
                <Tile label={t("kbstats.perDocMedian")} value={n(stats.chunks_per_document.median)} />
            </div>
            <Histogram
                title={t("kbstats.sizes")}
                unit={t("kbstats.tokens")}
                bars={stats.tokens.histogram.map(([low, count]) => ({ label: range(low, width), value: count }))}
                tip={(b) => t("kbstats.sizeTip", { range: b.label, count: n(b.value) })}
            />
            <Histogram
                title={t("kbstats.perDocument")}
                unit={t("kbstats.chunksPerDoc")}
                bars={perDoc.map(([low, count]) => ({ label: range(low, docWidth), value: count }))}
                tip={(b) => t("kbstats.perDocTip", { range: b.label, count: n(b.value) })}
            />
            <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-4 py-3 text-sm">
                <span className="text-[12px] font-medium">{t("kbstats.longest")}</span>
                {stats.longest.map((c) => (
                    <div key={`${c.doc}|${c.part}|${c.chunk_index}`} className="flex items-baseline gap-2">
                        <span className="min-w-0 flex-1 truncate">
                            {fileName(c.doc)}
                            {c.part && <span className="text-muted-foreground"> · {c.part}</span>}
                        </span>
                        <span className="shrink-0 text-[12px] tabular-nums text-muted-foreground">
                            {t("explore.chunkHead", { index: c.chunk_index, tokens: n(c.tokens) })}
                        </span>
                    </div>
                ))}
            </div>
        </>
    );
}

"use client";

import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowUp, BarChart3, ChevronLeft, ChevronRight, ExternalLink, Layers, Search } from "lucide-react";
import { api, Chunk, ChunkDocument, ChunkPage, Filters, Me, Passage, ProbePassage, ProbeResult } from "@/lib/api";
import { keepKb, pickKb } from "@/lib/answer-options";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { fileName, pages } from "@/lib/sources";
import { Button, errorText, input, PageTitle } from "@/components/admin-ui";
import { PassageMarkdown } from "@/components/markdown";
import { AppFrame, BackToChat, FrameContent, navItem, Sidebar } from "@/components/app-frame";
import { Select } from "@/components/select";
import { FilterBar, useFacets } from "@/components/filter-bar";
import { KbStatsView } from "@/components/kb-stats";

const PAGE_SIZE = 20;

/** A passage or chunk: where it is from, its text as Markdown (long ones clamped). The probe adds
 *  a rank column (`rank`), badges, the words its keyword search matched, and dims the passages past top k. */
function PassageCard({
    p,
    head,
    rank,
    badges,
    words,
    dimmed = false,
}: {
    p: Pick<Passage, "doc" | "attachment" | "page_start" | "page_end" | "headings" | "text" | "superseded" | "invalid">;
    head?: string;
    rank?: ReactNode;
    badges?: ReactNode;
    words?: string[];
    dimmed?: boolean;
}) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const long = p.text.length > 600;
    const where = [pages(p) && t("docs.pages", { pages: pages(p)! }), p.attachment].filter(Boolean).join(" · ");
    const body = (
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className="flex flex-wrap items-baseline gap-2 text-[13px]">
                {head && <span className="font-mono text-muted-foreground">{head}</span>}
                <span className="break-all font-medium">{fileName(p.doc)}</span>
                {where && <span className="text-muted-foreground">{where}</span>}
                {(p.superseded || p.invalid) && (
                    <span className="rounded-full bg-warning-background px-2 text-[12px] text-warning">
                        {t(p.invalid ? "docs.invalid" : "docs.superseded")}
                    </span>
                )}
            </div>
            {p.headings.length > 0 && <div className="text-[12px] text-muted-foreground">{p.headings.join(" › ")}</div>}
            {badges && <div className="flex flex-wrap gap-1.5 py-0.5">{badges}</div>}
            <div
                className={cn(
                    "text-[14px] leading-relaxed [overflow-wrap:break-word]",
                    long && !open && "max-h-40 overflow-hidden [mask-image:linear-gradient(to_bottom,black_70%,transparent)]",
                )}
            >
                <PassageMarkdown text={p.text} quotes={[]} words={words} />
            </div>
            {long && (
                <button
                    type="button"
                    onClick={() => setOpen((v) => !v)}
                    className="self-start text-xs font-medium text-primary hover:underline"
                >
                    {open ? t("docs.showLess") : t("docs.showMore")}
                </button>
            )}
        </div>
    );
    return (
        <div
            className={cn(
                "flex gap-4 rounded-xl border border-border bg-card px-4 py-3 transition-opacity",
                dimmed && "opacity-55 hover:opacity-100",
            )}
        >
            {rank && <div className="flex w-10 shrink-0 flex-col items-center gap-1 pt-0.5">{rank}</div>}
            {body}
        </div>
    );
}

const TONES = {
    keyword: "border-keyword/30 bg-keyword/10 text-keyword",
    vector: "border-vector/30 bg-vector/10 text-vector",
    primary: "border-primary/30 bg-primary/10 text-primary",
    neutral: "border-border bg-muted text-muted-foreground",
    absent: "border-dashed border-border text-muted-foreground/70",
};

/** A score as a small labelled chip; its explanation as the tooltip. */
function Badge({ label, value, tone, title }: { label: string; value?: string; tone: keyof typeof TONES; title: string }) {
    return (
        <span
            title={title}
            className={cn(
                "inline-flex items-baseline gap-1.5 rounded-md border px-1.5 py-0.5 font-mono text-[11px] leading-4",
                TONES[tone],
            )}
        >
            <span className={cn(value !== undefined && "opacity-75")}>{label}</span>
            {value !== undefined && <span className="font-semibold tabular-nums">{value}</span>}
        </span>
    );
}

/** Scores have no common scale: BM25 runs into the tens, similarities and fused scores stay under 1 (RRF's near 0.01). */
const score = (v: number) => (Math.abs(v) >= 10 ? v.toFixed(1) : Math.abs(v) >= 0.1 ? v.toFixed(3) : v.toFixed(4));

/** The rank column: the final rank, and with reranking how far the passage moved from its fused rank. */
function Rank({ p, rank, reranked }: { p: ProbePassage; rank: number; reranked: boolean }) {
    const { t } = useI18n();
    const moved = p.fused_rank - rank;
    return (
        <>
            <span className="font-mono text-2xl font-semibold leading-none tabular-nums">{String(rank).padStart(2, "0")}</span>
            {reranked && (
                <span
                    title={t("explore.fusedRank", { rank: p.fused_rank })}
                    className="flex items-center font-mono text-[11px] tabular-nums text-muted-foreground"
                >
                    {moved > 0 && <ArrowUp className="h-3 w-3" aria-hidden />}
                    {moved < 0 && <ArrowDown className="h-3 w-3" aria-hidden />}
                    {moved === 0 ? "=" : Math.abs(moved)}
                </span>
            )}
        </>
    );
}

/** How the passage was found and scored: one badge per search (dashed where it did not find it), the fused score, the reranker's. */
function ProbeBadges({ p, reranked }: { p: ProbePassage; reranked: boolean }) {
    const { t } = useI18n();
    return (
        <>
            {(["keyword", "vector"] as const).map((by) => {
                const s = p.sub_scores[by];
                const label = t(by === "keyword" ? "explore.keyword" : "explore.vector");
                return s ? (
                    <Badge
                        key={by}
                        label={label}
                        value={score(s.raw)}
                        tone={by}
                        title={t(by === "keyword" ? "explore.keywordTip" : "explore.vectorTip", {
                            raw: score(s.raw),
                            fused: score(s.fused),
                        })}
                    />
                ) : (
                    <Badge key={by} label={label} tone="absent" title={t(by === "keyword" ? "explore.noKeyword" : "explore.noVector")} />
                );
            })}
            <Badge
                label={t("explore.fused")}
                value={score(p.fused_score)}
                tone="neutral"
                title={t("explore.fusedTip", { rank: p.fused_rank })}
            />
            {reranked && <Badge label={t("explore.reranker")} value={score(p.score)} tone="primary" title={t("explore.rerankerTip")} />}
        </>
    );
}

/** What the pool holds: how many passages each search found, and the words the keyword search matched, most frequent first. */
function ProbeSummary({ result }: { result: ProbeResult & { topK: number } }) {
    const { t } = useI18n();
    const ps = result.passages;
    const count = (f: (p: ProbePassage) => boolean) => ps.filter(f).length;
    const both = count((p) => p.found_by.length === 2);
    const keyword = count((p) => p.found_by.length === 1 && p.found_by[0] === "keyword");
    const vector = count((p) => p.found_by.length === 1 && p.found_by[0] === "vector");
    // Per word in any case: as first seen, and in how many passages.
    const terms = new Map<string, { word: string; count: number }>();
    for (const p of ps)
        for (const key of new Set(p.matched_terms.map((w) => w.toLowerCase()))) {
            const seen = terms.get(key);
            const word = seen?.word ?? p.matched_terms.find((w) => w.toLowerCase() === key)!;
            terms.set(key, { word, count: (seen?.count ?? 0) + 1 });
        }
    return (
        <div className="flex flex-col gap-2 rounded-xl border border-border bg-muted/40 px-4 py-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px]">
                <span className="font-medium">{t("explore.pool", { count: ps.length })}</span>
                <span className="flex items-center gap-1.5">
                    <span className="flex gap-0.5" aria-hidden>
                        <span className="h-2 w-2 rounded-full bg-keyword" />
                        <span className="h-2 w-2 rounded-full bg-vector" />
                    </span>
                    {t("explore.foundBoth", { count: both })}
                </span>
                <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-vector" aria-hidden />
                    {t("explore.foundVector", { count: vector })}
                </span>
                <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-keyword" aria-hidden />
                    {t("explore.foundKeyword", { count: keyword })}
                </span>
                <span className="ml-auto font-mono text-[12px] text-muted-foreground">
                    {Object.entries(result.timings_ms)
                        .map(([k, v]) => `${k} ${Math.round(v)} ms`)
                        .join(" · ")}
                </span>
            </div>
            {terms.size > 0 && (
                <div className="flex flex-wrap items-center gap-1.5" title={t("explore.termsHint")}>
                    <span className="text-[12px] text-muted-foreground">{t("explore.terms")}</span>
                    {[...terms.values()]
                        .sort((a, b) => b.count - a.count || a.word.localeCompare(b.word))
                        .map(({ word, count }) => (
                            <span key={word} className={cn("rounded-md border px-1.5 font-mono text-[11px] leading-5", TONES.keyword)}>
                                {word} <span className="opacity-70">×{count}</span>
                            </span>
                        ))}
                </div>
            )}
        </div>
    );
}

/** Marks the passages past top k: above it what an answer gets, below the rest of the reranker's pool. */
function Cutoff({ topK }: { topK: number }) {
    const { t } = useI18n();
    return (
        <div className="flex items-center gap-3 py-1" title={t("explore.cutoffHint")}>
            <div className="h-px flex-1 bg-border" />
            <span className="font-mono text-[11px] uppercase tracking-widest text-muted-foreground">
                {t("explore.cutoff", { count: topK })}
            </span>
            <div className="h-px flex-1 bg-border" />
        </div>
    );
}

/** The retrieval probe: what the search finds for a query under the filter, ranked, how each passage was found
 *  and scored, with each step's time; the reranker's whole pool, top k first. */
function Probe({ kb, filters }: { kb: string; filters: Filters }) {
    const { t } = useI18n();
    const [query, setQuery] = useState("");
    const [topK, setTopK] = useState(10);
    const [rerank, setRerank] = useState(true);
    const [superseded, setSuperseded] = useState(false);
    // The settings a result was asked with: the controls may change after the run.
    const [result, setResult] = useState<(ProbeResult & { topK: number; rerank: boolean }) | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const run = async (e: FormEvent) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
            setResult({ ...(await api.retrieve(query.trim(), kb, topK, rerank, superseded, filters)), topK, rerank });
        } catch (err) {
            setError(errorText(err));
        }
        setBusy(false);
    };

    return (
        <>
            <form onSubmit={run} className="flex flex-col gap-3">
                <input
                    className={input}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t("explore.query")}
                    autoFocus
                />
                <div className="flex flex-wrap items-center gap-3 text-sm">
                    <div className="flex items-center gap-2">
                        {t("explore.topK")}
                        <Select
                            className="w-20"
                            value={String(topK)}
                            onChange={(v) => setTopK(Number(v))}
                            label={t("explore.topK")}
                            options={[5, 10, 20, 50].map((n) => ({ value: String(n), label: String(n) }))}
                        />
                    </div>
                    <label className="flex items-center gap-2">
                        <input type="checkbox" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
                        {t("explore.rerank")}
                    </label>
                    <label className="flex items-center gap-2">
                        <input type="checkbox" checked={superseded} onChange={(e) => setSuperseded(e.target.checked)} />
                        {t("chat.superseded")}
                    </label>
                    <Button type="submit" busy={busy} disabled={!query.trim()} className="ml-auto">
                        {t("explore.search")}
                    </Button>
                </div>
            </form>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {result && (
                <>
                    {result.passages.length === 0 ? (
                        <p className="text-sm text-muted-foreground">{t("explore.nothing")}</p>
                    ) : (
                        <ProbeSummary result={result} />
                    )}
                    {result.passages.map((p, i) => (
                        <div key={p.id} className="flex flex-col gap-3">
                            {i === result.topK && <Cutoff topK={result.topK} />}
                            <PassageCard
                                p={p}
                                rank={<Rank p={p} rank={i + 1} reranked={result.rerank} />}
                                badges={<ProbeBadges p={p} reranked={result.rerank} />}
                                words={p.matched_terms}
                                dimmed={i >= result.topK}
                            />
                        </div>
                    ))}
                </>
            )}
        </>
    );
}

/** Chunk sizes in document order: one bar per chunk (one series, so one colour and no legend); the hovered chunk named above, a click opens its page of the list. */
function SizeStrip({ sizes, onPick }: { sizes: number[]; onPick: (index: number) => void }) {
    const { t } = useI18n();
    const [hover, setHover] = useState<number | null>(null);
    const max = Math.max(1, ...sizes);
    const H = 60;
    const W = 10; // per chunk, in viewBox units; the bar leaves a gap of 2
    return (
        <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-4 py-3">
            <div className="flex justify-between text-[12px] text-muted-foreground">
                <span>{t("explore.sizes")}</span>
                <span className="text-foreground">
                    {hover !== null ? t("explore.sizeTip", { index: hover, tokens: sizes[hover] }) : ""}
                </span>
            </div>
            <svg
                viewBox={`0 0 ${sizes.length * W} ${H}`}
                preserveAspectRatio="none"
                className="h-16 w-full"
                role="img"
                aria-label={t("explore.sizes")}
            >
                <line
                    x1={0}
                    y1={H}
                    x2={sizes.length * W}
                    y2={H}
                    className="stroke-border"
                    strokeWidth={1}
                    vectorEffect="non-scaling-stroke"
                />
                {sizes.map((n, i) => {
                    const h = Math.max(1.5, (n / max) * H);
                    return (
                        <g
                            key={i}
                            onMouseEnter={() => setHover(i)}
                            onMouseLeave={() => setHover(null)}
                            onClick={() => onPick(i)}
                            className="cursor-pointer"
                        >
                            <rect x={i * W} y={0} width={W} height={H} className="fill-transparent" />
                            <rect
                                x={i * W + 1}
                                y={H - h}
                                width={W - 2}
                                height={h}
                                className={cn("fill-primary", hover === i && "opacity-75")}
                            />
                        </g>
                    );
                })}
            </svg>
            <div className="flex justify-between text-[11px] text-muted-foreground">
                <span>0</span>
                <span>{t("stats.max", { count: max })}</span>
                <span>{sizes.length - 1}</span>
            </div>
        </div>
    );
}

/** One document's chunks: their sizes, then the chunks in order (optionally those holding some words). */
function DocumentChunks({ kb, doc, onBack }: { kb: string; doc: string; onBack: () => void }) {
    const { t } = useI18n();
    const [sizes, setSizes] = useState<number[]>([]);
    const [original, setOriginal] = useState(false);
    const [text, setText] = useState("");
    const [applied, setApplied] = useState("");
    const [offset, setOffset] = useState(0);
    const [page, setPage] = useState<ChunkPage | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        api.positions(kb, doc)
            .then((p) => {
                setSizes(p.chunks.map((c) => c.tokens ?? 0));
                setOriginal(p.original);
            })
            .catch((e) => setError(errorText(e)));
    }, [kb, doc]);

    const load = useCallback(
        (at: number) =>
            api
                .chunks(kb, { doc, text: applied, offset: at, limit: PAGE_SIZE })
                .then((p) => {
                    setPage(p);
                    setOffset(at);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [kb, doc, applied],
    );
    useEffect(() => {
        load(0);
    }, [load]);

    const dir = doc.split("/").slice(0, -1).join("/");
    return (
        <>
            <button
                type="button"
                onClick={onBack}
                className="flex w-fit items-center gap-1.5 text-sm font-medium text-primary hover:underline"
            >
                <ArrowLeft className="h-4 w-4" />
                {t("explore.backToDocuments")}
            </button>
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <h2 className="break-all text-lg font-semibold">{fileName(doc)}</h2>
                {dir && <span className="break-all font-mono text-[12px] text-muted-foreground">{dir}</span>}
                {original && (
                    <a
                        href={api.fileUrl(kb, doc)}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 text-sm text-primary hover:underline"
                    >
                        <ExternalLink className="h-3.5 w-3.5" />
                        {t("explore.openOriginal")}
                    </a>
                )}
            </div>
            {sizes.length > 0 && <SizeStrip sizes={sizes} onPick={(i) => !applied && load(Math.floor(i / PAGE_SIZE) * PAGE_SIZE)} />}
            <form
                onSubmit={(e) => {
                    e.preventDefault();
                    setApplied(text.trim());
                }}
                className="flex gap-2"
            >
                <div className="flex-1">
                    <input className={input} value={text} onChange={(e) => setText(e.target.value)} placeholder={t("explore.filter")} />
                </div>
                <Button type="submit" variant="secondary">
                    {t("explore.search")}
                </Button>
            </form>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {page && (
                <div className="flex items-center justify-between text-sm text-muted-foreground">
                    <span>{page.total === 1 ? t("explore.chunkOne") : t("explore.chunkCount", { count: page.total })}</span>
                    {page.total > PAGE_SIZE && (
                        <span className="flex items-center gap-2">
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
                        </span>
                    )}
                </div>
            )}
            {page?.chunks.map((c: Chunk) => (
                <PassageCard key={c.id} p={c} head={t("explore.chunkHead", { index: c.chunk_index ?? "–", tokens: c.tokens ?? "–" })} />
            ))}
        </>
    );
}

/** The chunk browser: find a document by part of its file name (under the filter), then see its chunks. */
function Chunks({ kb, filters }: { kb: string; filters: Filters }) {
    const { t } = useI18n();
    const [name, setName] = useState("");
    const [found, setFound] = useState<{ total: number; documents: ChunkDocument[] } | null>(null);
    const [doc, setDoc] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    // The list follows the typing, shortly after the last key; an answer to
    // an earlier key arriving late is dropped.
    useEffect(() => {
        let stale = false;
        const timer = setTimeout(
            () =>
                api
                    .chunkDocuments(kb, name, undefined, filters)
                    .then((r) => {
                        if (stale) return;
                        setFound(r);
                        setError(null);
                    })
                    .catch((e) => !stale && setError(errorText(e))),
            200,
        );
        return () => {
            stale = true;
            clearTimeout(timer);
        };
    }, [kb, name, filters]);

    if (doc) return <DocumentChunks kb={kb} doc={doc} onBack={() => setDoc(null)} />;

    return (
        <>
            <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <input
                    className={cn(input, "pl-9")}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder={t("explore.findDocument")}
                    autoFocus
                />
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {found && (
                <>
                    <p className="text-sm text-muted-foreground">
                        {found.total === 0
                            ? t("explore.noDocuments")
                            : found.total > found.documents.length
                              ? t("explore.firstOf", { shown: found.documents.length, total: found.total })
                              : found.total === 1
                                ? t("explore.documentFound")
                                : t("explore.documentsFound", { count: found.total })}
                    </p>
                    {found.documents.length > 0 && (
                        <div className="overflow-hidden rounded-xl border border-border bg-card">
                            <table className="w-full text-sm">
                                <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
                                    <tr>
                                        <th className="px-3 py-2 font-medium">{t("explore.document")}</th>
                                        <th className="px-3 py-2 text-right font-medium">{t("documents.chunks")}</th>
                                        <th className="px-3 py-2 text-right font-medium">{t("explore.tokens")}</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-border">
                                    {found.documents.map((d) => (
                                        <tr key={d.doc} onClick={() => setDoc(d.doc)} className="cursor-pointer hover:bg-muted">
                                            <td className="px-3 py-2">
                                                <button
                                                    type="button"
                                                    className="break-all text-left font-medium hover:underline"
                                                    onClick={() => setDoc(d.doc)}
                                                >
                                                    {fileName(d.doc)}
                                                </button>
                                                {(d.superseded || d.invalid) && (
                                                    <span className="ml-2 rounded-full bg-warning-background px-2 text-[12px] text-warning">
                                                        {t(d.invalid ? "docs.invalid" : "docs.superseded")}
                                                    </span>
                                                )}
                                                <div className="break-all font-mono text-[11px] text-muted-foreground">
                                                    {d.doc.split("/").slice(0, -1).join("/")}
                                                </div>
                                            </td>
                                            <td className="px-3 py-2 text-right tabular-nums">{d.chunks}</td>
                                            <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">
                                                {t("explore.tokenRange", { median: d.tokens.median, min: d.tokens.min, max: d.tokens.max })}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </>
            )}
        </>
    );
}

/** Explorer: look into a KB as the search sees it. Every user, on the KBs they read. */
export default function ExplorePage() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const [tab, setTab] = useState<"probe" | "chunks" | "stats">("probe");
    const [kb, setKb] = useState("");
    const [filters, setFilters] = useState<Filters>({});
    const { facets, error: facetsError } = useFacets(kb);

    useEffect(() => {
        if (me && !kb && me.kbs.length) setKb(pickKb(me.kbs));
    }, [me, kb]);

    if (!me) return null;
    const tabs = [
        { id: "probe", key: "explore.probe", icon: Search },
        { id: "chunks", key: "explore.chunks", icon: Layers },
        { id: "stats", key: "explore.stats", icon: BarChart3 },
    ] as const;
    const current = tabs.find((x) => x.id === tab)!;
    const hints = { probe: "explore.probeHint", chunks: "explore.chunksHint", stats: "explore.statsHint" } as const;

    return (
        <AppFrame
            sidebar={
                <Sidebar title={t("explore.title")} action={<BackToChat />} me={me as Me} onLogout={logout} here="explore">
                    <div className="flex flex-1 flex-col gap-0.5">
                        {tabs.map(({ id, key, icon: Icon }) => (
                            <button
                                key={id}
                                type="button"
                                onClick={() => setTab(id)}
                                aria-current={tab === id ? "page" : undefined}
                                className={navItem(tab === id)}
                            >
                                <Icon className="h-4 w-4 text-muted-foreground" />
                                {t(key)}
                            </button>
                        ))}
                    </div>
                </Sidebar>
            }
        >
            <FrameContent className="max-w-[880px] gap-4">
                <PageTitle title={t(current.key)} hint={t(hints[tab])} />
                {me.kbs.length === 0 ? (
                    <p className="text-muted-foreground">{t("chat.noKb")}</p>
                ) : (
                    <>
                        <Select
                            className="w-64"
                            value={kb}
                            onChange={(next) => {
                                keepKb(next);
                                setKb(next);
                                setFilters({});
                            }}
                            label={t("chat.kb")}
                            options={me.kbs.map((k) => ({ value: k.name, label: k.title }))}
                        />
                        {tab !== "stats" && <FilterBar facets={facets} value={filters} onChange={setFilters} />}
                        {tab !== "stats" && facetsError && (
                            <p className="text-sm text-destructive">{t("filter.loadError", { detail: facetsError })}</p>
                        )}
                        {kb && tab === "probe" && <Probe key={kb} kb={kb} filters={filters} />}
                        {kb && tab === "chunks" && <Chunks key={kb} kb={kb} filters={filters} />}
                        {kb && tab === "stats" && <KbStatsView kb={kb} />}
                    </>
                )}
            </FrameContent>
        </AppFrame>
    );
}

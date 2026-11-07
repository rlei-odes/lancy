"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Download, Plus, Square, Play, Trash, X } from "lucide-react";
import { api, BatchAnswer, BatchItemStatus, BatchJob, BatchQuestion, ChunkDocument, Filters, Me, QuestionSet, QuestionType } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { fileName } from "@/lib/sources";
import { Button, Card, errorText, formatDate, formatDateTime, input, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";
import { FilterBar, useFacets } from "@/components/filter-bar";
import { UserMenu } from "@/components/user-menu";

/** Documents listed for selection, at most; "select all" takes every match up to the job limit. */
const SHOWN = 200;
const MAX_DOCUMENTS = 5000;
const TYPES: QuestionType[] = ["text", "boolean", "number", "choice"];

const TONE: Record<BatchItemStatus, string> = {
    pending: "bg-muted text-muted-foreground",
    ok: "bg-primary/10 text-primary",
    too_long: "bg-warning-background text-warning",
    not_found: "bg-warning-background text-warning",
    error: "bg-destructive/10 text-destructive",
};

/** A question row as edited: the choices as typed. */
type Row = { question: string; type: QuestionType; choices: string };

const emptyRow = (): Row => ({ question: "", type: "text", choices: "" });
const toRow = (q: BatchQuestion): Row => ({ question: q.question, type: q.type, choices: q.choices.join(", ") });
const choicesOf = (raw: string) => [
    ...new Set(
        raw
            .split(",")
            .map((c) => c.trim())
            .filter(Boolean),
    ),
];
const toQuestion = (r: Row): BatchQuestion => ({ question: r.question.trim(), type: r.type, choices: r.type === "choice" ? choicesOf(r.choices) : [] });
const rowValid = (r: Row) => r.question.trim().length > 0 && (r.type !== "choice" || choicesOf(r.choices).length >= 2);

const done = (j: BatchJob) => Object.entries(j.counts).reduce((n, [k, v]) => n + (k === "pending" ? 0 : (v ?? 0)), 0);
const total = (j: BatchJob) => Object.values(j.counts).reduce((n, v) => n + (v ?? 0), 0);

function Progress({ job }: { job: BatchJob }) {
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

/** Documents named one per line (DMS numbers, paths, file names), added to the selection; the lines not found listed. */
function PastedDocuments({ kb, selected, onChange }: { kb: string; selected: Set<string>; onChange: (s: Set<string>) => void }) {
    const { t } = useI18n();
    const [text, setText] = useState("");
    const [result, setResult] = useState<{ added: number; missing: string[] } | null>(null);
    const [error, setError] = useState<string | null>(null);
    const lines = text.split("\n").filter((l) => l.trim());

    const add = async () => {
        try {
            const r = await api.matchDocuments(kb, lines);
            const next = new Set([...selected, ...r.found.map((f) => f.doc)].slice(0, MAX_DOCUMENTS));
            setResult({ added: next.size - selected.size, missing: r.missing });
            setError(null);
            onChange(next);
            setText(r.missing.join("\n"));
        } catch (e) {
            setError(errorText(e));
        }
    };

    return (
        <div className="flex flex-col gap-2">
            <textarea
                rows={4}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={t("batch.pastePlaceholder")}
                aria-label={t("batch.paste")}
                className={cn(input, "h-auto py-2 font-mono text-[13px]")}
            />
            <div className="flex flex-wrap items-center gap-3 text-sm">
                <Button type="button" variant="secondary" disabled={lines.length === 0} onClick={add}>
                    {t("batch.pasteAdd")}
                </Button>
                {result && <span className="text-muted-foreground">{t("batch.pasteAdded", { count: result.added })}</span>}
                {result && result.missing.length > 0 && <span className="text-warning">{t("batch.pasteMissing", { count: result.missing.length })}</span>}
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
        </div>
    );
}

/** The documents to analyse: found by part of their name under the KB's filters, picked one by one or all at
 *  once; or named in a pasted list. */
function DocumentPicker({ kb, selected, onChange }: { kb: string; selected: Set<string>; onChange: (s: Set<string>) => void }) {
    const { t } = useI18n();
    const [name, setName] = useState("");
    const [filters, setFilters] = useState<Filters>({});
    const [paste, setPaste] = useState(false);
    const { facets } = useFacets(kb);
    const [found, setFound] = useState<{ total: number; documents: ChunkDocument[] } | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        const timer = setTimeout(
            () =>
                api
                    .chunkDocuments(kb, name, SHOWN, filters)
                    .then((r) => {
                        setFound(r);
                        setError(null);
                    })
                    .catch((e) => setError(errorText(e))),
            200,
        );
        return () => clearTimeout(timer);
    }, [kb, name, filters]);

    const selectAll = async () => {
        try {
            const all = await api.chunkDocuments(kb, name, MAX_DOCUMENTS, filters);
            onChange(new Set([...selected, ...all.documents.map((d) => d.doc)].slice(0, MAX_DOCUMENTS)));
        } catch (e) {
            setError(errorText(e));
        }
    };
    const toggle = (doc: string) => {
        const next = new Set(selected);
        if (next.has(doc)) next.delete(doc);
        else next.add(doc);
        onChange(next);
    };

    return (
        <div className="flex flex-col gap-2">
            <div className="flex gap-1 text-sm" role="tablist">
                {([false, true] as const).map((p) => (
                    <button
                        key={String(p)}
                        type="button"
                        role="tab"
                        aria-selected={paste === p}
                        onClick={() => setPaste(p)}
                        className={cn("rounded-lg px-2.5 py-1", paste === p ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted")}
                    >
                        {t(p ? "batch.paste" : "batch.find")}
                    </button>
                ))}
            </div>
            {paste ? (
                <PastedDocuments kb={kb} selected={selected} onChange={onChange} />
            ) : (
                <>
                    <input className={input} value={name} onChange={(e) => setName(e.target.value)} placeholder={t("batch.findDocuments")} />
                    <FilterBar facets={facets} value={filters} onChange={setFilters} />
                </>
            )}
            {error && <p className="text-sm text-destructive">{error}</p>}
            {found && (
                <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
                    <span>{found.total === 1 ? t("batch.matchingOne") : t("batch.matching", { count: found.total })}</span>
                    {found.total > 0 && (
                        <button type="button" onClick={selectAll} className="font-medium text-primary hover:underline">
                            {t("batch.selectAll", { count: Math.min(found.total, MAX_DOCUMENTS) })}
                        </button>
                    )}
                    <span className="ml-auto font-medium text-foreground">{t("batch.selected", { count: selected.size })}</span>
                    {selected.size > 0 && (
                        <button type="button" onClick={() => onChange(new Set())} className="text-primary hover:underline">
                            {t("batch.clear")}
                        </button>
                    )}
                </div>
            )}
            {found && found.documents.length > 0 && (
                <ul className="max-h-64 overflow-y-auto rounded-lg border border-border">
                    {found.documents.map((d) => (
                        <li key={d.doc} className="border-b border-border last:border-b-0">
                            <label className="flex cursor-pointer items-center gap-2 px-3 py-1.5 text-sm hover:bg-muted">
                                <input type="checkbox" checked={selected.has(d.doc)} onChange={() => toggle(d.doc)} />
                                <span className="min-w-0 flex-1 truncate">{fileName(d.doc)}</span>
                                <span className="shrink-0 text-[12px] text-muted-foreground">{t("explore.chunkCount", { count: d.chunks })}</span>
                            </label>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

/** The questions: rows of text and answer type; saved and loaded as named sets. */
function QuestionEditor({ rows, onChange }: { rows: Row[]; onChange: (rows: Row[]) => void }) {
    const { t } = useI18n();
    const [sets, setSets] = useState<QuestionSet[]>([]);
    const [setName, setSetName] = useState("");
    const [loaded, setLoaded] = useState("");
    const [error, setError] = useState<string | null>(null);

    const loadSets = useCallback(
        () =>
            api
                .questionSets()
                .then(setSets)
                .catch((e) => setError(errorText(e))),
        [],
    );
    useEffect(() => {
        loadSets();
    }, [loadSets]);

    const set = (i: number, change: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...change } : r)));
    const valid = rows.length > 0 && rows.every(rowValid);

    const save = async () => {
        try {
            await api.saveQuestionSet(setName.trim(), rows.map(toQuestion));
            setLoaded(setName.trim());
            setSetName("");
            await loadSets();
        } catch (e) {
            setError(errorText(e));
        }
    };
    const remove = async (name: string) => {
        try {
            await api.deleteQuestionSet(name);
            if (loaded === name) setLoaded("");
            await loadSets();
        } catch (e) {
            setError(errorText(e));
        }
    };

    return (
        <div className="flex flex-col gap-3">
            {sets.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                    <Select
                        className="w-64"
                        value={loaded}
                        label={t("batch.loadSet")}
                        onChange={(name) => {
                            const s = sets.find((x) => x.name === name);
                            if (!s) return;
                            setLoaded(name);
                            onChange(s.questions.map(toRow));
                        }}
                        options={[{ value: "", label: t("batch.loadSet") }, ...sets.map((s) => ({ value: s.name, label: s.name }))]}
                    />
                    {loaded && (
                        <button
                            type="button"
                            aria-label={t("batch.deleteSet", { name: loaded })}
                            title={t("batch.deleteSet", { name: loaded })}
                            onClick={() => remove(loaded)}
                            className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                        >
                            <Trash className="h-4 w-4" />
                        </button>
                    )}
                </div>
            )}
            {rows.map((r, i) => {
                const fewChoices = r.type === "choice" && r.choices.trim() !== "" && choicesOf(r.choices).length < 2;
                return (
                    <div key={i} className="flex flex-col gap-2 rounded-lg border border-border p-3">
                        <div className="flex items-start gap-2">
                            <span className="mt-2 w-5 shrink-0 text-right font-mono text-[12px] text-muted-foreground">{i + 1}</span>
                            <div className="min-w-0 flex-1">
                                <input
                                    className={input}
                                    value={r.question}
                                    onChange={(e) => set(i, { question: e.target.value })}
                                    aria-label={t("batch.question", { n: i + 1 })}
                                    placeholder={t("batch.question", { n: i + 1 })}
                                />
                            </div>
                            <Select
                                className="w-36 shrink-0"
                                value={r.type}
                                label={t("batch.type")}
                                onChange={(v) => set(i, { type: v as QuestionType })}
                                options={TYPES.map((ty) => ({ value: ty, label: t(`batch.type.${ty}` as Key) }))}
                            />
                            <button
                                type="button"
                                aria-label={t("batch.removeQuestion", { n: i + 1 })}
                                disabled={rows.length === 1}
                                onClick={() => onChange(rows.filter((_, j) => j !== i))}
                                className="mt-1 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive disabled:opacity-30"
                            >
                                <X className="h-4 w-4" />
                            </button>
                        </div>
                        {r.type === "choice" && (
                            <div className="ml-7 mr-9 flex flex-col gap-1">
                                <input
                                    className={cn(input, fewChoices && "border-destructive")}
                                    value={r.choices}
                                    onChange={(e) => set(i, { choices: e.target.value })}
                                    placeholder={t("batch.choices")}
                                    aria-label={t("batch.choices")}
                                />
                                {fewChoices && <span className="text-[12px] text-destructive">{t("batch.choicesTooFew")}</span>}
                            </div>
                        )}
                    </div>
                );
            })}
            <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" onClick={() => onChange([...rows, emptyRow()])} className="flex items-center gap-1.5">
                    <Plus className="h-4 w-4" />
                    {t("batch.addQuestion")}
                </Button>
                <div className="ml-auto flex items-center gap-2">
                    <div className="w-48">
                        <input className={input} value={setName} onChange={(e) => setSetName(e.target.value)} placeholder={t("batch.setName")} />
                    </div>
                    <Button variant="secondary" disabled={!valid || !setName.trim()} onClick={save}>
                        {t("batch.saveSet")}
                    </Button>
                </div>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
        </div>
    );
}

function NewJob({ kbs, onStarted }: { kbs: Me["kbs"]; onStarted: (job: BatchJob) => void }) {
    const { t } = useI18n();
    const [kb, setKb] = useState(kbs[0]?.name ?? "");
    const [docs, setDocs] = useState<Set<string>>(new Set());
    const [rows, setRows] = useState<Row[]>([emptyRow()]);
    const [title, setTitle] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const valid = !!kb && docs.size > 0 && rows.every(rowValid);
    const start = async () => {
        setBusy(true);
        setError(null);
        try {
            onStarted(await api.startBatch({ kb, title: title.trim(), questions: rows.map(toQuestion), docs: [...docs] }));
        } catch (e) {
            setError(errorText(e));
        }
        setBusy(false);
    };

    return (
        <>
            <PageTitle title={t("batch.new")} hint={t("batch.hint")} />
            <Card>
                <h2 className="font-semibold">{t("batch.documents")}</h2>
                <Select
                    className="w-64"
                    value={kb}
                    label={t("chat.kb")}
                    onChange={(v) => {
                        setKb(v);
                        setDocs(new Set());
                    }}
                    options={kbs.map((k) => ({ value: k.name, label: k.title }))}
                />
                {kb && <DocumentPicker key={kb} kb={kb} selected={docs} onChange={setDocs} />}
            </Card>
            <Card>
                <div>
                    <h2 className="font-semibold">{t("batch.questions")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("batch.questionsHint")}</p>
                </div>
                <QuestionEditor rows={rows} onChange={setRows} />
            </Card>
            <Card>
                <label className="flex flex-col gap-1 text-sm">
                    <span className="font-medium">{t("batch.titleLabel")}</span>
                    <input
                        className={input}
                        value={title}
                        onChange={(e) => setTitle(e.target.value)}
                        placeholder={t("batch.titlePlaceholder")}
                        maxLength={200}
                    />
                </label>
                <div className="flex flex-wrap items-center gap-3">
                    <Button onClick={start} disabled={!valid || busy}>
                        {t("batch.start")}
                    </Button>
                    <span className="text-sm text-muted-foreground">{t("batch.size", { docs: docs.size, questions: rows.length })}</span>
                    {error && <span className="text-sm text-destructive">{error}</span>}
                </div>
            </Card>
        </>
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

function JobView({ id, kbTitle, onChanged, onDeleted }: { id: string; kbTitle: (kb: string) => string; onChanged: () => void; onDeleted: () => void }) {
    const { t, locale } = useI18n();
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
                    <h1 className="text-xl font-semibold">{job.title || t("batch.untitled", { date: formatDate(job.created_at, locale) })}</h1>
                    <p className="mt-1 text-sm text-muted-foreground">
                        {kbTitle(job.kb)} · {formatDateTime(job.created_at, locale)} · {t(`batch.status.${job.status}` as Key)}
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

function Batch() {
    const { t, locale } = useI18n();
    const { me, logout } = useSession();
    const params = useSearchParams();
    const router = useRouter();
    const selected = params.get("job");
    const [jobs, setJobs] = useState<BatchJob[]>([]);

    const loadJobs = useCallback(
        () =>
            api
                .batchJobs()
                .then(setJobs)
                .catch(() => {}),
        [],
    );
    useEffect(() => {
        loadJobs();
    }, [loadJobs]);
    const running = useMemo(() => jobs.some((j) => j.status === "running"), [jobs]);
    useEffect(() => {
        if (!running) return;
        const timer = setInterval(loadJobs, 5000);
        return () => clearInterval(timer);
    }, [running, loadJobs]);

    const open = (id: string | null) => router.replace(id ? `/batch?job=${encodeURIComponent(id)}` : "/batch", { scroll: false });

    if (!me) return null;
    return (
        <main className="flex h-dvh w-full overflow-hidden text-base">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("batch.title")}</span>
                </div>
                <Link
                    href="/"
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted"
                >
                    <ArrowLeft className="h-4 w-4" />
                    {t("admin.backToChat")}
                </Link>
                <button
                    type="button"
                    onClick={() => open(null)}
                    className={cn("flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-muted", !selected && "bg-muted font-medium")}
                >
                    <Plus className="h-4 w-4 text-muted-foreground" />
                    {t("batch.new")}
                </button>
                <div className="px-2.5 pt-2 text-[12px] font-medium text-muted-foreground">{t("batch.jobs")}</div>
                <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
                    {jobs.length === 0 && <p className="px-2.5 text-[13px] text-muted-foreground">{t("batch.noJobs")}</p>}
                    {jobs.map((j) => (
                        <button
                            key={j.id}
                            type="button"
                            onClick={() => open(j.id)}
                            aria-current={selected === j.id ? "page" : undefined}
                            className={cn("flex flex-col gap-1 rounded-lg px-2.5 py-2 text-left hover:bg-muted", selected === j.id && "bg-muted")}
                        >
                            <span className="truncate text-sm font-medium">{j.title || t("batch.untitled", { date: formatDate(j.created_at, locale) })}</span>
                            <Progress job={j} />
                            <span className="text-[12px] text-muted-foreground">
                                {t("batch.progress", { done: done(j), total: total(j) })} · {t(`batch.status.${j.status}` as Key)}
                            </span>
                        </button>
                    ))}
                </div>
                <UserMenu me={me} onLogout={logout} here="batch" />
            </nav>
            <section className="flex-1 overflow-y-auto px-6 py-8">
                <div className="mx-auto flex max-w-[1100px] flex-col gap-4">
                    {selected ? (
                        <JobView
                            key={selected}
                            id={selected}
                            kbTitle={(kb) => me.kbs.find((k) => k.name === kb)?.title ?? kb}
                            onChanged={loadJobs}
                            onDeleted={() => loadJobs().then(() => open(null))}
                        />
                    ) : me.kbs.length === 0 ? (
                        <p className="text-muted-foreground">{t("chat.noKb")}</p>
                    ) : (
                        <NewJob
                            kbs={me.kbs}
                            onStarted={(job) => {
                                loadJobs();
                                open(job.id);
                            }}
                        />
                    )}
                </div>
            </section>
        </main>
    );
}

/** Batch analysis: the same questions over many documents, as jobs on the server. */
export default function BatchPage() {
    return (
        <Suspense>
            <Batch />
        </Suspense>
    );
}

"use client";

import { ChangeEvent, useCallback, useEffect, useState } from "react";
import { RefreshCw, Trash2, Upload } from "lucide-react";
import { AdminKb, api, DocVersion, Facet, Filters, IntakeJob, QualityChecks, QualityWarning, ReindexOrigins } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Field, input, Notice, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";
import { FilterBar, useFacets, useFieldLabel } from "@/components/filter-bar";
import { DateInput } from "@/components/date-input";
import { LoadingState } from "@/components/loading-state";
import { useLatest } from "@/lib/latest";
import { fileName } from "@/lib/sources";

const ORIGINS = ["parsed", "file", "fetch", "missing"] as const;

/** The count each warning names. */
const WARNING_COUNT: Record<QualityWarning, (c: QualityChecks) => number> = {
    uncovered: (c) => c.uncovered_chars,
    cells_missing: (c) => c.cells_missing,
    single_char_items: (c) => c.single_char_items,
    glyphs_in_numbers: (c) => c.glyphs_in_numbers,
    damaged_chars: (c) => c.replacement_chars + c.private_use_in_words,
    empty_chunks: (c) => c.empty_chunks,
    oversized_chunks: (c) => c.oversized_chunks,
    dense_chunks: (c) => c.dense_chunks,
};

/** A version's quality warnings: their number, and on click what each found with a few samples. */
function Warnings({ checks }: { checks: QualityChecks }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    if (!checks.warnings.length) return null;
    return (
        <div className="mt-1">
            <button
                type="button"
                onClick={() => setOpen((o) => !o)}
                className="rounded bg-warning-background px-1.5 py-0.5 text-[12px] font-medium text-warning"
            >
                {t("documents.warnings", { count: checks.warnings.length })}
            </button>
            {open && (
                <ul className="mt-1.5 flex flex-col gap-1.5 text-[12px]">
                    {checks.warnings.map((w) => (
                        <li key={w}>
                            <div>{t(`documents.warning.${w}` as Key, { count: WARNING_COUNT[w](checks) })}</div>
                            {(checks.samples[w] ?? []).map((s, i) => (
                                <div key={i} className="break-all font-mono text-muted-foreground">
                                    {s}
                                </div>
                            ))}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

/** Index the KB's pushed versions again from what Lancy holds: the outdated and failed ones, or all after a
 *  confirmation; with what each version is indexed from. */
function ReindexCard({ kb, rows, onDone }: { kb: string; rows: Row[]; onDone: () => void }) {
    const { t } = useI18n();
    const [confirmAll, setConfirmAll] = useState(false);
    const [preview, setPreview] = useState<Record<"outdated" | "all", ReindexOrigins> | null>(null);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    // Asked again with each load of the list.
    useEffect(() => {
        api.reindexPreview(kb)
            .then(setPreview)
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, [kb, rows]);

    const run = async (everything: boolean) => {
        try {
            const r = await api.reindex(kb, everything);
            setNotice({ ok: true, text: t("documents.reindexQueued", { count: r.queued }) });
            setConfirmAll(false);
            onDone();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    const sum = (o: ReindexOrigins) => o.parsed + o.file + o.fetch + o.missing;
    return (
        <Card>
            <div>
                <span className="text-sm font-medium">{t("documents.reindex")}</span>
                <p className="mt-1 text-[12px] text-muted-foreground">{t("documents.reindexHint")}</p>
            </div>
            {preview && (
                <table className="w-full text-left text-sm">
                    <thead className="text-[12px] text-muted-foreground">
                        <tr>
                            <th />
                            <th className="py-1 pl-4 text-right font-medium">{t("documents.reindexVersions")}</th>
                            {ORIGINS.map((o) => (
                                <th key={o} className="py-1 pl-4 text-right font-medium" title={t(`documents.origin.${o}Hint` as Key)}>
                                    {t(`documents.origin.${o}` as Key)}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                        {(["outdated", "all"] as const).map((k) => (
                            <tr key={k}>
                                <td className="py-1.5">{t(`documents.reindexRow.${k}`)}</td>
                                <td className="py-1.5 pl-4 text-right tabular-nums">{sum(preview[k])}</td>
                                {ORIGINS.map((o) => (
                                    <td
                                        key={o}
                                        className={cn(
                                            "py-1.5 pl-4 text-right tabular-nums",
                                            o === "missing" && preview[k][o] > 0 ? "text-warning" : "text-muted-foreground",
                                        )}
                                    >
                                        {preview[k][o]}
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                </table>
            )}
            {preview && preview.all.missing > 0 && <p className="text-[12px] text-warning">{t("documents.reindexMissing")}</p>}
            <div className="flex flex-wrap items-center gap-2">
                <Button onClick={() => run(false)} disabled={!preview || sum(preview.outdated) === 0}>
                    {t("documents.reindexOutdated")}
                </Button>
                {confirmAll ? (
                    <>
                        <Button variant="danger" onClick={() => run(true)}>
                            {t("documents.reindexAllConfirm")}
                        </Button>
                        <Button variant="secondary" onClick={() => setConfirmAll(false)}>
                            {t("chat.cancel")}
                        </Button>
                    </>
                ) : (
                    <Button variant="secondary" onClick={() => setConfirmAll(true)}>
                        {t("documents.reindexAll")}
                    </Button>
                )}
                <Notice notice={notice} />
            </div>
        </Card>
    );
}

/** Delete the documents the list is narrowed to, once the KB's name is typed. */
function DeleteShown({ kb, rows, onDone }: { kb: string; rows: Row[]; onDone: (text: string) => void }) {
    const { t } = useI18n();
    // The documents as they were when the dialog opened: exactly those are deleted.
    const [chosen, setChosen] = useState<Row[] | null>(null);
    const [typed, setTyped] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const remove = async () => {
        if (!chosen) return;
        setBusy(true);
        setError(null);
        try {
            const r = await api.deleteDocuments(
                kb,
                chosen.map((row) => row.doc),
            );
            onDone(t("documents.deletedMany", { count: r.versions + r.corpus_documents, chunks: r.chunks }));
        } catch (e) {
            setError(errorText(e));
            setBusy(false);
        }
    };

    if (!chosen)
        return (
            <Button variant="danger" onClick={() => setChosen(rows)}>
                <Trash2 className="h-4 w-4" />
                {t("documents.deleteShown", { count: rows.length })}
            </Button>
        );
    return (
        <div className="flex w-full flex-col gap-3 rounded-lg border border-destructive/40 p-4">
            <div>
                <span className="text-sm font-medium text-destructive">
                    {t("documents.deleteShownTitle", {
                        count: chosen.length,
                        chunks: chosen.reduce((n, r) => n + (r.chunks ?? 0), 0),
                    })}
                </span>
                <p className="mt-1 text-[12px] text-muted-foreground">{t("documents.deleteShownHint")}</p>
                {chosen.some((r) => r.state === "corpus") && (
                    <p className="mt-1 text-[12px] text-warning">{t("documents.deleteCorpusHint")}</p>
                )}
            </div>
            <Field label={t("admin.deleteKbConfirm", { name: kb })}>
                <input className={`${input} max-w-xs font-mono`} value={typed} onChange={(e) => setTyped(e.target.value)} />
            </Field>
            <div className="flex items-center gap-2">
                <Button variant="danger" busy={busy} disabled={typed !== kb} onClick={remove}>
                    {t("chat.delete")}
                </Button>
                <Button variant="secondary" disabled={busy} onClick={() => setChosen(null)}>
                    {t("chat.cancel")}
                </Button>
                {error && <span className="text-sm text-destructive">{error}</span>}
            </div>
        </div>
    );
}

/** A row of the list: a pushed version, or a document the corpus ingest loaded (no intake record). */
type Row = { version: DocVersion | null; doc: string; chunks: number | null; state: State };
type State = "current" | "superseded" | "invalid" | "failed" | "pending" | "deleted" | "corpus";

function stateOf(v: DocVersion): State {
    if (v.status === "indexed") return v.current ? "current" : "superseded";
    return v.status;
}

const TONE: Record<State, string> = {
    current: "bg-primary/10 text-primary",
    corpus: "bg-primary/10 text-primary",
    superseded: "bg-muted text-muted-foreground",
    deleted: "bg-muted text-muted-foreground",
    invalid: "bg-warning-background text-warning",
    pending: "bg-warning-background text-warning",
    failed: "bg-destructive/10 text-destructive",
};

/** A document ID from a file name: its stem, with what IDs should not hold replaced. */
const idOf = (name: string) =>
    name
        .replace(/\.[^.]+$/, "")
        .replace(/[^A-Za-z0-9._-]+/g, "-")
        .replace(/^-+|-+$/g, "");

/** Metadata as a push carries it: the fixed fields by name, an `extra.a.b` field as {a: {b: value}}. */
function pushMetadata(values: Record<string, string>): Record<string, unknown> {
    const out: Record<string, unknown> = {};
    for (const [field, raw] of Object.entries(values)) {
        const value = raw.trim();
        if (!value) continue;
        if (!field.startsWith("extra.")) {
            out[field] = value;
            continue;
        }
        const path = field.slice("extra.".length).split(".");
        let at = out;
        for (const key of path.slice(0, -1)) at = (at[key] ??= {}) as Record<string, unknown>;
        at[path[path.length - 1]] = value;
    }
    return out;
}

/** Set by Lancy at ingest, not pushed. */
const DERIVED = new Set(["detected_language"]);

/** Upload one document version through the intake, then follow its job until it ends. The KB's filter fields
 *  can be filled in; the required ones must be. */
function UploadCard({ kb, facets, onDone }: { kb: string; facets: Facet[]; onDone: () => void }) {
    const { t } = useI18n();
    const fieldLabel = useFieldLabel();
    const fields = facets.filter((f) => !DERIVED.has(f.field));
    const [meta, setMeta] = useState<Record<string, string>>({});
    const [open, setOpen] = useState(false);
    const [file, setFile] = useState<File | null>(null);
    const [docId, setDocId] = useState("");
    const [title, setTitle] = useState("");
    const [revision, setRevision] = useState("1");
    const [version, setVersion] = useState("1");
    const [replace, setReplace] = useState(false);
    const [job, setJob] = useState<IntakeJob | null>(null);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    // Counts failed polls, so a failure schedules the next poll as a new state of the job would.
    const [failedPolls, setFailedPolls] = useState(0);
    const running = job !== null && (job.state === "queued" || job.state === "running");

    useEffect(() => {
        if (!job || !running) return;
        const timer = setTimeout(
            () =>
                api
                    .job(job.id)
                    .then((j) => {
                        setJob(j);
                        setNotice(null);
                        if (j.state === "done") setNotice({ ok: true, text: t("documents.indexed") });
                        if (j.state === "failed") setNotice({ ok: false, text: t("documents.failed", { error: j.error ?? "" }) });
                        if (j.state !== "queued" && j.state !== "running") onDone();
                    })
                    .catch((e) => {
                        // The job goes on on the server; the next poll may reach it.
                        setNotice({ ok: false, text: errorText(e) });
                        setFailedPolls((n) => n + 1);
                    }),
            failedPolls ? 5000 : 2000,
        );
        return () => clearTimeout(timer);
    }, [job, running, failedPolls, onDone, t]);

    const choose = (e: ChangeEvent<HTMLInputElement>) => {
        const f = e.target.files?.[0] ?? null;
        setFile(f);
        if (f) {
            setDocId(idOf(f.name));
            setTitle(f.name.replace(/\.[^.]+$/, ""));
        }
    };

    const upload = async () => {
        if (!file) return;
        setNotice(null);
        try {
            const r = await api.pushDocument(kb, docId, revision, version, file, pushMetadata({ ...meta, title }), replace);
            if (r.unchanged || !r.job_id) {
                setNotice({ ok: true, text: t("documents.unchanged") });
                return;
            }
            setJob({ id: r.job_id, state: "queued", step: null, error: null });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    const valid =
        file !== null &&
        /^[A-Za-z0-9._-]+$/.test(docId) &&
        /^\S+$/.test(revision) &&
        /^\S+$/.test(version) &&
        fields.every((f) => !f.required || meta[f.field]?.trim());

    if (!open)
        return (
            <Button variant="secondary" className="w-fit" onClick={() => setOpen(true)}>
                <Upload className="h-4 w-4" />
                {t("documents.upload")}
            </Button>
        );
    return (
        <Card>
            <p className="text-sm text-muted-foreground">{t("documents.uploadHint")}</p>
            <Field label={t("documents.file")}>
                <input
                    type="file"
                    onChange={choose}
                    className="text-sm text-muted-foreground file:mr-3 file:cursor-pointer file:rounded-lg file:border file:border-border file:bg-card file:px-3.5 file:py-2 file:text-sm file:font-medium file:text-foreground file:transition-colors hover:file:border-primary/40 hover:file:bg-primary/5"
                    accept=".pdf,.docx,.xlsx,.pptx,.odt,.ods,.odp,.eml,.md,.txt"
                />
            </Field>
            <div className="grid grid-cols-2 gap-4">
                <Field label={t("documents.docId")} hint={t("documents.docIdHint")}>
                    <input className={input} value={docId} onChange={(e) => setDocId(e.target.value)} />
                </Field>
                <Field label={t("admin.kbTitle")}>
                    <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} />
                </Field>
                <Field label={t("documents.revision")}>
                    <input className={input} value={revision} onChange={(e) => setRevision(e.target.value)} />
                </Field>
                <Field label={t("documents.version")}>
                    <input className={input} value={version} onChange={(e) => setVersion(e.target.value)} />
                </Field>
                {fields.map((f) => (
                    <Field
                        key={f.field}
                        label={f.required ? `${fieldLabel(f.field)} *` : fieldLabel(f.field)}
                        hint={f.required ? t("documents.requiredField") : undefined}
                    >
                        {f.kind === "date" ? (
                            <DateInput
                                className={input}
                                value={meta[f.field] ?? ""}
                                onChange={(iso) => setMeta((m) => ({ ...m, [f.field]: iso }))}
                            />
                        ) : (
                            <input
                                className={input}
                                list={`values-${f.field}`}
                                value={meta[f.field] ?? ""}
                                onChange={(e) => setMeta((m) => ({ ...m, [f.field]: e.target.value }))}
                            />
                        )}
                        {f.kind === "keyword" && (
                            <datalist id={`values-${f.field}`}>
                                {f.values.map((v) => (
                                    <option key={v.value} value={v.value} />
                                ))}
                            </datalist>
                        )}
                    </Field>
                ))}
            </div>
            <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" className="mt-1" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
                <span>
                    <span className="block">{t("documents.replace")}</span>
                    <span className="block text-[12px] text-muted-foreground">{t("documents.replaceHint")}</span>
                </span>
            </label>
            <div className="flex items-center gap-3">
                <Button onClick={upload} disabled={!valid || running}>
                    {t("documents.uploadButton")}
                </Button>
                <Button variant="secondary" onClick={() => setOpen(false)} disabled={running}>
                    {t("chat.cancel")}
                </Button>
                {running && (
                    <LoadingState text={t("documents.jobState", { state: t(`documents.job.${job.state}` as Key), step: job.step ?? "" })} />
                )}
                <Notice notice={notice} />
            </div>
        </Card>
    );
}

/** A KB's documents: pushed versions with their state, and what the corpus ingest loaded; upload, invalid, delete. */
export default function DocumentsPage() {
    const { t } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [kb, setKb] = useState("");
    const [rows, setRows] = useState<Row[] | null>(null);
    const [filter, setFilter] = useState("");
    const [state, setState] = useState<"" | State>("");
    const [filters, setFilters] = useState<Filters>({});
    const { facets } = useFacets(kb);
    const [confirm, setConfirm] = useState<string | null>(null);
    const [removed, setRemoved] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        api.adminKbs()
            .then((list) => {
                setKbs(list);
                const wanted = new URLSearchParams(window.location.search).get("kb");
                setKb(list.find((k) => k.name === wanted)?.name ?? list[0]?.name ?? "");
            })
            .catch((e) => setError(errorText(e)));
    }, []);

    const begin = useLatest();
    const load = useCallback(() => {
        if (!kb) return;
        const isLatest = begin();
        Promise.all([api.documents(kb, filters), api.indexed(kb, filters)])
            .then(([versions, indexed]) => {
                if (!isLatest()) return;
                const chunks = new Map(indexed.map((d) => [d.doc, d.chunks]));
                const pushed = new Set(versions.map((v) => v.doc));
                setRows([
                    ...versions.map((v) => ({
                        version: v,
                        doc: v.doc,
                        // A deleted version's chunks are out of the index; its record keeps the count it had.
                        chunks: v.status === "deleted" ? null : (chunks.get(v.doc) ?? v.chunks),
                        state: stateOf(v),
                    })),
                    ...indexed
                        .filter((d) => !pushed.has(d.doc))
                        .map((d) => ({ version: null, doc: d.doc, chunks: d.chunks, state: "corpus" as State })),
                ]);
                setError(null);
            })
            .catch((e) => isLatest() && setError(errorText(e)));
    }, [kb, filters, begin]);

    useEffect(() => {
        setRows(null);
        setRemoved(null);
        if (kb) window.history.replaceState(null, "", `/admin/documents?kb=${encodeURIComponent(kb)}`);
        load();
    }, [kb, load]);

    const act = (action: () => Promise<unknown>) =>
        action()
            .then(() => {
                setConfirm(null);
                load();
            })
            .catch((e) => setError(errorText(e)));

    const q = filter.trim().toLowerCase();
    const shown = (rows ?? []).filter(
        (r) => (state ? r.state === state : r.state !== "deleted") && (!q || r.doc.toLowerCase().includes(q)),
    );
    const narrowed = q !== "" || state !== "" || Object.keys(filters).length > 0;
    const live = (rows ?? []).filter((r) => r.state === "current" || r.state === "corpus");
    const failed = (rows ?? []).filter((r) => r.state === "failed").length;

    return (
        <>
            <PageTitle title={t("documents.title")} hint={t("documents.hint")} />
            <div className="flex flex-wrap items-center gap-2">
                <Select
                    className="w-64"
                    value={kb}
                    onChange={(next) => {
                        setKb(next);
                        setFilters({});
                    }}
                    label={t("chat.kb")}
                    options={kbs.map((k) => ({ value: k.name, label: k.title }))}
                />
                {rows && (
                    <span className="text-sm text-muted-foreground">
                        {t("documents.summary", { documents: live.length, chunks: live.reduce((n, r) => n + (r.chunks ?? 0), 0), failed })}
                    </span>
                )}
            </div>
            {kb && <UploadCard key={kb} kb={kb} facets={facets} onDone={load} />}
            {kb && rows && rows.some((r) => r.version) && <ReindexCard key={`reindex-${kb}`} kb={kb} rows={rows} onDone={load} />}
            <FilterBar facets={facets} value={filters} onChange={setFilters} />
            <div className="flex flex-wrap items-center gap-2">
                <div className="w-72">
                    <input
                        className={input}
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                        placeholder={t("documents.filter")}
                    />
                </div>
                <Select
                    className="w-44"
                    value={state}
                    onChange={(v) => setState(v as State | "")}
                    label={t("log.outcome")}
                    options={[
                        { value: "", label: t("documents.allStates") },
                        ...(Object.keys(TONE) as State[]).map((st) => ({ value: st, label: t(`documents.state.${st}` as Key) })),
                    ]}
                />
                <button
                    type="button"
                    onClick={load}
                    aria-label={t("log.refresh")}
                    className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                    <RefreshCw className="h-4 w-4" />
                </button>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {removed && <p className="text-sm text-primary">{removed}</p>}
            {kb && narrowed && shown.length > 0 && state !== "deleted" && (
                <DeleteShown
                    key={`${kb} ${q} ${state} ${JSON.stringify(filters)}`}
                    kb={kb}
                    rows={shown}
                    onDone={(text) => {
                        setRemoved(text);
                        load();
                    }}
                />
            )}
            {rows && shown.length === 0 && <p className="text-sm text-muted-foreground">{t("documents.none")}</p>}
            {shown.length > 0 && (
                <div className="overflow-x-auto rounded-xl border border-border bg-card">
                    <table className="w-full text-left text-sm">
                        <thead className="border-b border-border text-[12px] text-muted-foreground">
                            <tr>
                                <th className="px-3 py-2 font-medium">{t("documents.document")}</th>
                                <th className="px-3 py-2 font-medium">{t("documents.revisionVersion")}</th>
                                <th className="px-3 py-2 font-medium">{t("documents.status")}</th>
                                <th className="px-3 py-2 text-right font-medium">{t("documents.chunks")}</th>
                                <th className="px-3 py-2 font-medium">{t("documents.pushed")}</th>
                                <th className="px-3 py-2" />
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {shown.map((r) => {
                                const v = r.version;
                                return (
                                    <tr key={r.doc} className="align-top">
                                        <td className="px-3 py-2">
                                            <div className="break-all font-medium">{v?.filename ?? fileName(r.doc)}</div>
                                            <div className="break-all font-mono text-[12px] text-muted-foreground">
                                                {v ? v.doc_id : r.doc}
                                            </div>
                                            {v?.error && <div className="mt-1 break-words text-[12px] text-destructive">{v.error}</div>}
                                            {v?.checks && v.status !== "deleted" && <Warnings checks={v.checks} />}
                                        </td>
                                        <td className="whitespace-nowrap px-3 py-2 text-[13px]">
                                            {v ? `${v.revision} / ${v.version}` : "—"}
                                        </td>
                                        <td className="px-3 py-2">
                                            <span className={cn("rounded px-1.5 py-0.5 font-mono text-[12px] font-medium", TONE[r.state])}>
                                                {t(`documents.state.${r.state}` as Key)}
                                            </span>
                                            {v && (v.same_file_as?.length ?? 0) > 0 && (
                                                <span
                                                    title={t("documents.sameFileHint", { versions: v.same_file_as!.join(", ") })}
                                                    className="ml-1.5 rounded bg-muted px-1.5 py-0.5 text-[12px] font-medium text-muted-foreground"
                                                >
                                                    {t("documents.sameFile")}
                                                </span>
                                            )}
                                            {v?.stale && (
                                                <span
                                                    title={t("documents.outdatedHint")}
                                                    className="ml-1.5 rounded bg-warning-background px-1.5 py-0.5 text-[12px] font-medium text-warning"
                                                >
                                                    {t("documents.outdated")}
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-2 text-right text-[13px]">{r.chunks ?? "—"}</td>
                                        <td className="whitespace-nowrap px-3 py-2 text-[13px] text-muted-foreground">
                                            {v ? formatDateTime(v.pushed_at) : "—"}
                                        </td>
                                        <td className="whitespace-nowrap px-3 py-2 text-right">
                                            {v && v.status !== "deleted" && v.status !== "pending" && (
                                                <div className="flex justify-end gap-1.5">
                                                    {(v.status === "indexed" || v.status === "invalid") && (
                                                        <Button
                                                            variant="secondary"
                                                            onClick={() => act(() => api.setVersionInvalid(v, v.status !== "invalid"))}
                                                        >
                                                            {t(v.status === "invalid" ? "documents.setValid" : "documents.setInvalid")}
                                                        </Button>
                                                    )}
                                                    {confirm === r.doc ? (
                                                        <>
                                                            <Button variant="danger" onClick={() => act(() => api.deleteVersion(v))}>
                                                                {t("chat.delete")}
                                                            </Button>
                                                            <Button variant="secondary" onClick={() => setConfirm(null)}>
                                                                {t("chat.cancel")}
                                                            </Button>
                                                        </>
                                                    ) : (
                                                        <Button variant="danger" onClick={() => setConfirm(r.doc)}>
                                                            {t("chat.delete")}
                                                        </Button>
                                                    )}
                                                </div>
                                            )}
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}
        </>
    );
}

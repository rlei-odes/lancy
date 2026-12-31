"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AtSign, Check, Clock, ExternalLink, Pencil, Plus, RefreshCw, Search, Trash2, Wand2, X } from "lucide-react";
import { AdminEntitiesOverview, AdminEntityItem, AdminEntityTypeSummary, AdminKb, api } from "@/lib/api";
import { keepKb, pickKb } from "@/lib/answer-options";
import { formatDateTime } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { compileKeyPattern, inferKeyPattern, parseExamples } from "@/lib/key-pattern";
import { slugifyId } from "@/lib/slug";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Field, input, Notice, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";

const chip = "rounded px-1.5 py-0.5 text-[12px] font-medium";
const TYPE_SLUG_RE = /^[a-z][a-z0-9_-]{0,63}$/;

const splitList = (raw: string) =>
    raw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

/** What readers get to see of the ERP data: sales figures or not. Saved at once. */
function EntitySettingsCard() {
    const { t } = useI18n();
    const [shown, setShown] = useState<boolean | null>(null);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        api.entitySettings()
            .then((s) => setShown(s.sales_figures))
            .catch((e) => setError(errorText(e)));
    }, []);
    const save = (sales_figures: boolean) => {
        setShown(sales_figures);
        setError(null);
        api.setEntitySettings({ sales_figures }).catch((e) => {
            setShown(!sales_figures);
            setError(errorText(e));
        });
    };
    return (
        <Card>
            <h2 className="font-semibold">{t("adminEntities.erpData")}</h2>
            <label className="flex items-start gap-2 text-sm">
                <input
                    type="checkbox"
                    className="mt-0.5 h-4 w-4 accent-primary"
                    checked={shown ?? false}
                    disabled={shown === null}
                    onChange={(e) => save(e.target.checked)}
                />
                <span className="flex flex-col gap-0.5">
                    {t("adminEntities.salesFigures")}
                    <span className="text-[13px] text-muted-foreground">{t("adminEntities.salesFiguresHint")}</span>
                </span>
            </label>
            {error && <p className="text-sm text-destructive">{error}</p>}
        </Card>
    );
}

/** Inline form to create or edit an entity type, including an example-driven regex helper & live tester. */
function EntityTypeForm({
    initial,
    existingSlugs,
    onSaved,
    onCancel,
}: {
    initial: AdminEntityTypeSummary | null;
    existingSlugs: string[];
    onSaved: () => void;
    onCancel: () => void;
}) {
    const { t } = useI18n();
    const editing = initial !== null;
    const [label, setLabel] = useState(initial?.label ?? "");
    const [slug, setSlug] = useState(initial?.type ?? "");
    const [slugTouched, setSlugTouched] = useState(editing);
    const [description, setDescription] = useState(initial?.description ?? "");
    const [pattern, setPattern] = useState(initial?.key_pattern ?? "");
    const [contextWords, setContextWords] = useState((initial?.context_words ?? []).join(", "));
    const [metadataFields, setMetadataFields] = useState((initial?.metadata_fields ?? []).join(", "));
    const [examplesRaw, setExamplesRaw] = useState("");
    const [testSample, setTestSample] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const { regex, error: regexError } = compileKeyPattern(pattern);
    const examples = parseExamples(examplesRaw);
    const slugTaken = !editing && existingSlugs.includes(slug);
    const valid = (editing || (TYPE_SLUG_RE.test(slug) && !slugTaken)) && !!label.trim() && !!description.trim() && !regexError;

    const generatePattern = () => {
        const inferred = inferKeyPattern(examples);
        if (inferred) setPattern(inferred);
    };

    const submit = async () => {
        if (!valid) return;
        setBusy(true);
        setError(null);
        try {
            await api.saveEntityType(slug.trim(), {
                label: label.trim(),
                description: description.trim(),
                key_pattern: pattern.trim() || null,
                context_words: splitList(contextWords),
                metadata_fields: splitList(metadataFields),
            });
            onSaved();
        } catch (e) {
            setError(errorText(e));
        }
        setBusy(false);
    };

    return (
        <div className="flex flex-col gap-3 rounded-lg border border-primary/40 bg-background/60 p-4">
            <div className="grid gap-3 sm:grid-cols-2">
                <Field label={t("adminEntities.typeLabel")}>
                    <input
                        className={input}
                        value={label}
                        placeholder="Project"
                        onChange={(e) => {
                            const nextLabel = e.target.value;
                            setLabel(nextLabel);
                            if (!editing && !slugTouched) setSlug(slugifyId(nextLabel, { requireLeadingLetter: true }));
                        }}
                    />
                </Field>
                <Field
                    label={t("adminEntities.typeSlug")}
                    hint={slugTaken ? t("adminEntities.typeSlugExists") : t("adminEntities.typeSlugHint")}
                >
                    <input
                        className={`${input} font-mono`}
                        value={slug}
                        disabled={editing}
                        placeholder="project"
                        onChange={(e) => {
                            const next = e.target.value.toLowerCase();
                            setSlug(next);
                            setSlugTouched(next.length > 0);
                        }}
                    />
                </Field>
            </div>

            <Field label={t("adminEntities.typeDescription")}>
                <input
                    className={input}
                    value={description}
                    placeholder="Sold part number / project ID"
                    onChange={(e) => setDescription(e.target.value)}
                />
            </Field>

            <div className="flex flex-col gap-2 rounded-lg border border-border bg-card/70 p-3">
                <Field label={t("adminEntities.keyPattern")} hint={t("adminEntities.keyPatternHint")}>
                    <input
                        className={`${input} font-mono ${regexError ? "!border-destructive" : ""}`}
                        value={pattern}
                        placeholder="^(M\d{5}|\d{6}_[A-Z]_\d{3})$"
                        onChange={(e) => setPattern(e.target.value)}
                    />
                    {regexError && <span className="text-xs text-destructive">{regexError}</span>}
                </Field>

                <div className="flex flex-col gap-2 border-t border-border pt-2">
                    <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                        <Wand2 className="h-3.5 w-3.5 text-primary" aria-hidden />
                        {t("adminEntities.patternHelper")}
                    </span>
                    <div className="flex flex-wrap items-start gap-2">
                        <input
                            className={`${input} min-w-56 flex-1 font-mono text-xs`}
                            placeholder={t("adminEntities.patternExamplesPlaceholder")}
                            value={examplesRaw}
                            onChange={(e) => setExamplesRaw(e.target.value)}
                        />
                        <Button variant="secondary" className="h-9 text-xs" disabled={examples.length === 0} onClick={generatePattern}>
                            <Wand2 className="h-3.5 w-3.5" />
                            {t("adminEntities.patternGenerate")}
                        </Button>
                    </div>
                    {examples.length > 0 && regex && (
                        <div className="flex flex-wrap gap-1.5">
                            {examples.map((ex) => {
                                const ok = regex.test(ex);
                                return (
                                    <span
                                        key={ex}
                                        className={cn(
                                            "inline-flex items-center gap-1 rounded px-2 py-0.5 font-mono text-xs",
                                            ok ? "bg-primary/10 text-primary" : "bg-destructive/10 text-destructive",
                                        )}
                                    >
                                        {ok ? <Check className="h-3 w-3" /> : <X className="h-3 w-3" />}
                                        {ex}
                                    </span>
                                );
                            })}
                        </div>
                    )}
                    {regex && (
                        <div className="flex flex-wrap items-center gap-2">
                            <input
                                className={`${input} w-64 max-w-full font-mono text-xs`}
                                placeholder={t("adminEntities.patternTestPlaceholder")}
                                value={testSample}
                                onChange={(e) => setTestSample(e.target.value)}
                            />
                            {testSample.trim() && (
                                <span
                                    className={cn(
                                        "inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-medium",
                                        regex.test(testSample.trim()) ? "bg-primary/10 text-primary" : "bg-destructive/10 text-destructive",
                                    )}
                                >
                                    {regex.test(testSample.trim()) ? (
                                        <>
                                            <Check className="h-3 w-3" />
                                            {t("adminEntities.patternMatch")}
                                        </>
                                    ) : (
                                        <>
                                            <X className="h-3 w-3" />
                                            {t("adminEntities.patternNoMatch")}
                                        </>
                                    )}
                                </span>
                            )}
                        </div>
                    )}
                </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
                <Field label={t("adminEntities.contextWords")} hint={t("adminEntities.contextWordsHint")}>
                    <input
                        className={input}
                        value={contextWords}
                        placeholder="Projekt, Project, Art., Artikel"
                        onChange={(e) => setContextWords(e.target.value)}
                    />
                </Field>
                <Field label={t("adminEntities.metadataFields")} hint={t("adminEntities.metadataFieldsHint")}>
                    <input
                        className={`${input} font-mono`}
                        value={metadataFields}
                        placeholder="extra.project_id"
                        onChange={(e) => setMetadataFields(e.target.value)}
                    />
                </Field>
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}
            <div className="flex items-center gap-2">
                <Button busy={busy} disabled={!valid} onClick={submit}>
                    {t("setup.save")}
                </Button>
                <Button variant="secondary" disabled={busy} onClick={onCancel}>
                    {t("chat.cancel")}
                </Button>
            </div>
        </div>
    );
}

/** Admin overview of master-data entity types, per-KB brief coverage, and lifecycle management. */
export default function AdminEntitiesPage() {
    const { t } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [kb, setKb] = useState("");
    const [typeFilter, setTypeFilter] = useState("");
    const [query, setQuery] = useState("");
    const [includeInactive, setIncludeInactive] = useState(false);
    const [overview, setOverview] = useState<AdminEntitiesOverview | null>(null);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busyKey, setBusyKey] = useState<string | null>(null);
    const [refreshingBriefs, setRefreshingBriefs] = useState(false);
    const [editingType, setEditingType] = useState<"new" | AdminEntityTypeSummary | null>(null);

    useEffect(() => {
        api.adminKbs()
            .then((list) => {
                setKbs(list);
                if (list.length) setKb((cur) => cur || pickKb(list));
            })
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, []);

    const load = useCallback(() => {
        api.adminEntitiesOverview({
            kb: kb || undefined,
            type: typeFilter || undefined,
            q: query.trim() || undefined,
            include_inactive: includeInactive,
            limit: 100,
        })
            .then(setOverview)
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, [kb, typeFilter, query, includeInactive]);

    useEffect(() => {
        const timer = setTimeout(load, query ? 200 : 0);
        return () => clearTimeout(timer);
    }, [load, query]);

    const refreshBriefs = async () => {
        if (!kb) return;
        setRefreshingBriefs(true);
        try {
            const res = await api.adminQueueKbSummaries(kb);
            setNotice({
                ok: true,
                text: t("adminEntities.refreshQueued", { docs: res.documents_queued, entities: res.entities_queued }),
            });
            load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setRefreshingBriefs(false);
    };

    const toggleActive = async (item: AdminEntityItem) => {
        const id = `${item.type}:${item.key}`;
        setBusyKey(id);
        try {
            await api.adminSetEntityActive(item.type, item.key, !item.active);
            setNotice(null);
            load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusyKey(null);
    };

    const purgeEntity = async (item: AdminEntityItem) => {
        if (!window.confirm(t("adminEntities.deleteConfirm", { type: item.type_label, key: item.key }))) return;
        const id = `${item.type}:${item.key}`;
        setBusyKey(id);
        try {
            await api.adminPurgeEntity(item.type, item.key);
            setNotice({ ok: true, text: t("adminEntities.deleted", { type: item.type_label, key: item.key }) });
            load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusyKey(null);
    };

    const purgeType = async (et: AdminEntityTypeSummary) => {
        const totalCount = et.active_count + et.inactive_count;
        const typed = window.prompt(t("adminEntities.deleteTypeConfirm", { type: et.type, count: totalCount }));
        if (typed !== et.type) return;
        setBusyKey(`type:${et.type}`);
        try {
            const res = await api.adminPurgeEntityType(et.type);
            setNotice({ ok: true, text: t("adminEntities.typeDeleted", { type: et.type, count: res.entities_deleted }) });
            if (typeFilter === et.type) setTypeFilter("");
            load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusyKey(null);
    };

    return (
        <>
            <PageTitle title={t("adminEntities.title")} hint={t("adminEntities.hint")} />
            <Notice notice={notice} />
            <EntitySettingsCard />

            <Card>
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2 className="font-semibold">{t("adminEntities.types")}</h2>
                    {editingType === null && (
                        <Button variant="secondary" onClick={() => setEditingType("new")}>
                            <Plus className="h-4 w-4" />
                            {t("adminEntities.newType")}
                        </Button>
                    )}
                </div>
                {editingType !== null && (
                    <EntityTypeForm
                        key={editingType === "new" ? "new" : editingType.type}
                        initial={editingType === "new" ? null : editingType}
                        existingSlugs={(overview?.types ?? []).map((x) => x.type)}
                        onSaved={() => {
                            setEditingType(null);
                            setNotice({ ok: true, text: t("adminEntities.typeSaved") });
                            load();
                        }}
                        onCancel={() => setEditingType(null)}
                    />
                )}
                {!overview || overview.types.length === 0 ? (
                    editingType === null && <p className="text-sm text-muted-foreground">{t("adminEntities.noTypes")}</p>
                ) : (
                    <div className="flex flex-col divide-y divide-border">
                        {overview.types.map((et) => (
                            <div key={et.type} className="flex flex-wrap items-start justify-between gap-3 py-3 first:pt-0 last:pb-0">
                                <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <span className="font-medium">{et.label}</span>
                                        <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
                                            {et.type}
                                        </span>
                                        <span className={cn(chip, "bg-primary/10 text-primary")}>
                                            {t("adminEntities.activeCount", { count: et.active_count })}
                                        </span>
                                        {et.inactive_count > 0 && (
                                            <span className={cn(chip, "bg-muted text-muted-foreground")}>
                                                {t("adminEntities.inactiveCount", { count: et.inactive_count })}
                                            </span>
                                        )}
                                        <span className="text-xs text-muted-foreground">
                                            {t("adminEntities.aliasesCount", { count: et.alias_count })} ·{" "}
                                            {t("adminEntities.erpCount", { count: et.erp_event_count })}
                                        </span>
                                    </div>
                                    {et.description && <p className="mt-1 text-xs text-muted-foreground">{et.description}</p>}
                                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                                        {et.key_pattern && (
                                            <span>
                                                Pattern: <code className="font-mono text-foreground">{et.key_pattern}</code>
                                            </span>
                                        )}
                                        {et.metadata_fields.length > 0 && (
                                            <span>
                                                Metadata: <code className="font-mono text-foreground">{et.metadata_fields.join(", ")}</code>
                                            </span>
                                        )}
                                        {et.context_words.length > 0 && <span>Context: {et.context_words.join(", ")}</span>}
                                    </div>
                                </div>
                                <div className="flex items-center gap-1.5">
                                    <Button variant="secondary" className="px-2.5 py-1 text-xs" onClick={() => setEditingType(et)}>
                                        <Pencil className="h-3.5 w-3.5" />
                                        {t("adminEntities.editType")}
                                    </Button>
                                    <Button
                                        variant="secondary"
                                        className="px-2.5 py-1 text-xs text-destructive hover:bg-destructive/10"
                                        busy={busyKey === `type:${et.type}`}
                                        onClick={() => purgeType(et)}
                                    >
                                        <Trash2 className="h-3.5 w-3.5" />
                                        {t("adminEntities.deleteType")}
                                    </Button>
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </Card>

            {kbs.length > 0 && (
                <Card>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <h2 className="font-semibold">{t("adminEntities.kbSummary")}</h2>
                        <div className="flex flex-wrap items-center gap-2">
                            <Select
                                className="w-52"
                                label={t("chat.kb")}
                                value={kb}
                                onChange={(next) => {
                                    keepKb(next);
                                    setKb(next);
                                }}
                                options={kbs.map((item) => ({ value: item.name, label: item.title }))}
                            />
                            <Button variant="secondary" busy={refreshingBriefs} disabled={!kb} onClick={refreshBriefs}>
                                <RefreshCw className="h-4 w-4" />
                                {t("adminEntities.refreshBriefs")}
                            </Button>
                            <Link
                                href="/admin/jobs"
                                className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border px-3 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
                            >
                                <Clock className="h-4 w-4" />
                                {t("jobSettings.title")}
                            </Link>
                        </div>
                    </div>
                    {overview?.kb_summary && (
                        <div className="grid gap-3 sm:grid-cols-3">
                            <div className="rounded-lg border border-border p-3.5">
                                <div className="text-xs text-muted-foreground">{t("adminEntities.linkedDocs")}</div>
                                <div className="mt-1 text-2xl font-semibold tabular-nums">{overview.kb_summary.linked_documents}</div>
                            </div>
                            <div className="rounded-lg border border-border p-3.5">
                                <div className="text-xs text-muted-foreground">{t("adminEntities.briefsReady")}</div>
                                <div className="mt-1 text-2xl font-semibold tabular-nums">
                                    {overview.kb_summary.briefs_ready}
                                    <span className="text-sm font-normal text-muted-foreground">
                                        {" "}
                                        / {overview.kb_summary.entities_linked}
                                    </span>
                                </div>
                            </div>
                            <div className="rounded-lg border border-border p-3.5">
                                <div className="text-xs text-muted-foreground">{t("adminEntities.docEvents")}</div>
                                <div className="mt-1 text-2xl font-semibold tabular-nums">{overview.kb_summary.doc_events}</div>
                            </div>
                        </div>
                    )}
                </Card>
            )}

            <Card>
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2 className="font-semibold">{t("adminEntities.objects")}</h2>
                    {overview && (
                        <span className="text-xs text-muted-foreground">
                            {t("adminEntities.showing", { shown: overview.items.length, total: overview.total })}
                        </span>
                    )}
                </div>

                <div className="flex flex-wrap items-center gap-3">
                    <div className="relative min-w-56 flex-1">
                        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                        <input
                            type="text"
                            className={`${input} pl-9`}
                            placeholder={t("adminEntities.searchPlaceholder")}
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                        />
                    </div>
                    {overview && overview.types.length > 0 && (
                        <Select
                            className="w-44"
                            label={t("adminEntities.types")}
                            value={typeFilter}
                            onChange={setTypeFilter}
                            options={[
                                { value: "", label: t("adminEntities.allTypes") },
                                ...overview.types.map((et) => ({ value: et.type, label: et.label })),
                            ]}
                        />
                    )}
                    <label className="flex items-center gap-2 text-sm text-muted-foreground">
                        <input
                            type="checkbox"
                            className="h-4 w-4 accent-primary"
                            checked={includeInactive}
                            onChange={(e) => setIncludeInactive(e.target.checked)}
                        />
                        {t("adminEntities.showInactive")}
                    </label>
                </div>

                {!overview || overview.items.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("adminEntities.empty")}</p>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                            <thead className="text-left text-[12px] text-muted-foreground">
                                <tr>
                                    <th className="py-1.5 pr-3 font-medium">{t("adminEntities.colKey")}</th>
                                    <th className="py-1.5 pr-3 font-medium">{t("adminEntities.colAliases")}</th>
                                    <th className="w-16 py-1.5 text-right font-medium">{t("adminEntities.colDocs")}</th>
                                    <th className="w-16 py-1.5 text-right font-medium">{t("adminEntities.colErp")}</th>
                                    <th className="w-24 py-1.5 pl-3 font-medium">{t("adminEntities.colBrief")}</th>
                                    <th className="w-44 py-1.5 text-right font-medium" />
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {overview.items.map((item) => {
                                    const id = `${item.type}:${item.key}`;
                                    const timelineHref = `/entities/${encodeURIComponent(item.type)}/${encodeURIComponent(item.key)}${kb ? `?kb=${encodeURIComponent(kb)}` : ""}`;
                                    return (
                                        <tr key={id} className={!item.active ? "opacity-60" : undefined}>
                                            <td className="py-2 pr-3">
                                                <div className="flex items-center gap-1.5">
                                                    <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                                        {item.type_label}
                                                    </span>
                                                    <Link
                                                        href={timelineHref}
                                                        className="inline-flex items-center gap-0.5 font-mono font-medium text-primary hover:underline"
                                                    >
                                                        <AtSign className="h-3.5 w-3.5" aria-hidden />
                                                        {item.key}
                                                        <ExternalLink className="ml-0.5 h-3 w-3 opacity-70" aria-hidden />
                                                    </Link>
                                                    {!item.active && (
                                                        <span className="rounded bg-warning-background px-1.5 py-0.5 text-[11px] text-warning">
                                                            {t("entity.inactive")}
                                                        </span>
                                                    )}
                                                </div>
                                                {item.label && <div className="text-xs text-muted-foreground">{item.label}</div>}
                                            </td>
                                            <td className="py-2 pr-3 text-xs text-muted-foreground">
                                                {item.aliases.length > 0 ? item.aliases.join(", ") : "—"}
                                            </td>
                                            <td className="py-2 text-right font-mono tabular-nums">{item.docs}</td>
                                            <td className="py-2 text-right font-mono tabular-nums">{item.erp_events}</td>
                                            <td className="py-2 pl-3">
                                                {item.brief_updated_at ? (
                                                    <span
                                                        className={cn(chip, "bg-primary/10 text-primary")}
                                                        title={formatDateTime(item.brief_updated_at)}
                                                    >
                                                        {t("adminEntities.briefYes")}
                                                    </span>
                                                ) : (
                                                    <span className={cn(chip, "bg-muted text-muted-foreground")}>
                                                        {t("adminEntities.briefNo")}
                                                    </span>
                                                )}
                                            </td>
                                            <td className="py-2 text-right">
                                                <div className="flex justify-end gap-1.5">
                                                    <Button
                                                        variant="secondary"
                                                        className="px-2 py-1 text-xs"
                                                        busy={busyKey === id}
                                                        onClick={() => toggleActive(item)}
                                                    >
                                                        {item.active ? t("adminEntities.deactivate") : t("adminEntities.reactivate")}
                                                    </Button>
                                                    <Button
                                                        variant="secondary"
                                                        className="px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                                                        busy={busyKey === id}
                                                        onClick={() => purgeEntity(item)}
                                                        title={t("adminEntities.delete")}
                                                    >
                                                        <Trash2 className="h-3.5 w-3.5" />
                                                    </Button>
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </Card>
        </>
    );
}

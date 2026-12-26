"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Plus } from "lucide-react";
import { AdminKb, api, EntityType, KbField, KbFilter } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { slugifyId } from "@/lib/slug";
import { Button, Card, errorText, Field, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";
import { GroupPicker } from "@/components/group-picker";
import { Select } from "@/components/select";
import { useFieldLabel } from "@/components/filter-bar";

/** Set by Lancy at ingest: offered as a filter, never required of a push. */
const DERIVED = new Set(["detected_language"]);

/** The years proposed when a default period is first chosen. */
const DEFAULT_YEARS = 6;

const KB_NAME = /^[a-z0-9][a-z0-9_-]{0,62}$/;

/** The metadata fields a KB offers as filters: each field found on its documents, with how many carry it; offered
 *  or not, required at the intake or not, and optionally mapped to a registered master-data entity type. */
function FilterFields({
    kb,
    value,
    onChange,
    entityTypes,
    entityMap,
    onEntityMap,
}: {
    kb: string;
    value: KbFilter[];
    onChange: (f: KbFilter[]) => void;
    entityTypes: EntityType[];
    entityMap: Record<string, string>;
    onEntityMap: (field: string, entityType: string) => void;
}) {
    const { t } = useI18n();
    const label = useFieldLabel();
    const [fields, setFields] = useState<{ documents: number; fields: KbField[] } | null>(null);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        api.adminKbFields(kb)
            .then(setFields)
            .catch((e) => setError(errorText(e)));
    }, [kb]);

    const offered = new Map(value.map((f) => [f.field, f]));
    // Offered fields no document carries any more stay listed, so they can be removed.
    const rows = [
        ...(fields?.fields ?? []),
        ...value
            .filter((f) => !fields?.fields.some((x) => x.field === f.field))
            .map((f) => ({ field: f.field, kind: "keyword" as const, documents: 0 })),
    ];
    const set = (field: string, offer: boolean, required: boolean) =>
        onChange(
            rows
                .map((r) => r.field)
                .filter((f) => (f === field ? offer : offered.has(f)))
                .map((f) => (f === field ? { ...offered.get(f), field, required: offer && required } : offered.get(f)!)),
        );

    // The date whose last years a new inquiry starts with: one field at most, offered as a filter with it.
    const period = value.find((f) => f.last_years);
    const dates = (fields?.fields ?? []).filter((f) => f.kind === "date" && (f.documents > 0 || f.field === period?.field));
    const undated = fields && period ? fields.documents - (dates.find((f) => f.field === period.field)?.documents ?? 0) : 0;
    const setPeriod = (field: string, years: number) => {
        const next = value.map((f) => ({ ...f, last_years: f.field === field ? years : null }));
        onChange(!field || offered.has(field) ? next : [...next, { field, required: false, last_years: years }]);
    };

    const showEntities = entityTypes.length > 0;
    const entityOptions = [
        { value: "", label: t("admin.filterEntityNone") },
        ...entityTypes.map((et) => ({ value: et.type, label: et.label })),
    ];

    return (
        <div className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{t("admin.filters")}</span>
            <span className="text-[12px] text-muted-foreground">{t("admin.filtersHint")}</span>
            {error && <p className="text-destructive">{error}</p>}
            {fields && (
                <table className="mt-1 w-full">
                    <thead className="text-left text-[12px] text-muted-foreground">
                        <tr>
                            <th className="py-1 font-medium">{t("admin.filterField")}</th>
                            <th className="py-1 text-right font-medium">{t("admin.filterDocuments", { total: fields.documents })}</th>
                            <th className="w-24 py-1 text-center font-medium">{t("admin.filterOffer")}</th>
                            <th className="w-24 py-1 text-center font-medium">{t("admin.filterRequired")}</th>
                            {showEntities && <th className="w-40 py-1 pl-2 font-medium">{t("admin.filterEntity")}</th>}
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                        {rows.map((r) => {
                            const f = offered.get(r.field);
                            const mappable = r.kind === "keyword" && !DERIVED.has(r.field);
                            return (
                                <tr key={r.field} className={r.documents === 0 && !f ? "text-muted-foreground" : undefined}>
                                    <td className="py-1.5">
                                        {label(r.field)} <span className="font-mono text-[11px] text-muted-foreground">{r.field}</span>
                                    </td>
                                    <td className="py-1.5 text-right tabular-nums">{r.documents}</td>
                                    <td className="py-1.5 text-center">
                                        <input
                                            type="checkbox"
                                            aria-label={t("admin.filterOfferField", { field: label(r.field) })}
                                            checked={!!f}
                                            onChange={(e) => set(r.field, e.target.checked, false)}
                                        />
                                    </td>
                                    <td className="py-1.5 text-center">
                                        <input
                                            type="checkbox"
                                            aria-label={t("admin.filterRequiredField", { field: label(r.field) })}
                                            checked={!!f?.required}
                                            disabled={!f || DERIVED.has(r.field)}
                                            onChange={(e) => set(r.field, true, e.target.checked)}
                                        />
                                    </td>
                                    {showEntities && (
                                        <td className="py-1.5 pl-2">
                                            {mappable ? (
                                                <Select
                                                    className="h-8 text-xs"
                                                    label={t("admin.filterEntityField", { field: label(r.field) })}
                                                    value={entityMap[r.field] ?? ""}
                                                    onChange={(et) => onEntityMap(r.field, et)}
                                                    options={entityOptions}
                                                />
                                            ) : (
                                                <span className="px-2 text-xs text-muted-foreground">—</span>
                                            )}
                                        </td>
                                    )}
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            )}
            {showEntities && <span className="text-[12px] text-muted-foreground">{t("admin.filterEntityHint")}</span>}
            {dates.length > 0 && (
                <div className="mt-3 flex flex-col gap-1">
                    <span className="font-medium">{t("admin.period")}</span>
                    <span className="text-[12px] text-muted-foreground">{t("admin.periodHint")}</span>
                    <div className="mt-1 flex flex-wrap items-center gap-2">
                        <Select
                            className="w-56"
                            label={t("admin.period")}
                            value={period?.field ?? ""}
                            onChange={(field) => setPeriod(field, period?.last_years ?? DEFAULT_YEARS)}
                            options={[
                                { value: "", label: t("admin.periodAll") },
                                ...dates.map((f) => ({ value: f.field, label: label(f.field) })),
                            ]}
                        />
                        {period && (
                            <label className="flex items-center gap-2">
                                {t("admin.periodLast")}
                                <input
                                    type="number"
                                    min={1}
                                    max={100}
                                    className={`${input} w-20!`}
                                    value={period.last_years ?? ""}
                                    onChange={(e) => {
                                        const years = Math.round(Number(e.target.value));
                                        if (years >= 1 && years <= 100) setPeriod(period.field, years);
                                    }}
                                />
                                {t("admin.periodYears")}
                            </label>
                        )}
                    </div>
                    {undated > 0 && (
                        <span className="text-[12px] text-warning">
                            {t("admin.periodUndated", { count: undated, total: fields!.documents })}
                        </span>
                    )}
                </div>
            )}
        </div>
    );
}

/** Delete a KB, once its name is typed. */
function DeleteKb({ name, onDeleted }: { name: string; onDeleted: (text: string) => void }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const [typed, setTyped] = useState("");
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const remove = async () => {
        setBusy(true);
        try {
            const r = await api.deleteKb(name);
            onDeleted(t("admin.kbDeleted", { name, chunks: r.chunks, versions: r.versions, jobs: r.batch_jobs }));
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
            setBusy(false);
        }
    };

    if (!open)
        return (
            <Button variant="danger" className="w-fit" onClick={() => setOpen(true)}>
                {t("admin.deleteKb")}
            </Button>
        );
    return (
        <div className="flex flex-col gap-3 rounded-lg border border-destructive/40 p-4">
            <div>
                <span className="text-sm font-medium text-destructive">{t("admin.deleteKbTitle")}</span>
                <p className="mt-1 text-[12px] text-muted-foreground">{t("admin.deleteKbHint")}</p>
            </div>
            <Field label={t("admin.deleteKbConfirm", { name })}>
                <input className={`${input} font-mono`} value={typed} onChange={(e) => setTyped(e.target.value)} />
            </Field>
            <div className="flex items-center gap-3">
                <Button variant="danger" onClick={remove} disabled={busy || typed !== name}>
                    {t("admin.deleteKb")}
                </Button>
                <Button
                    variant="secondary"
                    onClick={() => {
                        setOpen(false);
                        setTyped("");
                        setNotice(null);
                    }}
                >
                    {t("chat.cancel")}
                </Button>
                <Notice notice={notice} />
            </div>
        </div>
    );
}

type SourceOption = { name: string; title: string };

function buildEntityMap(entityTypes: EntityType[]): Record<string, string> {
    const map: Record<string, string> = {};
    for (const et of entityTypes) {
        for (const mf of et.metadata_fields) map[mf] = et.type;
    }
    return map;
}

/** One KB: title, the groups that read it, its reranker instruction, its filters, where its originals come from;
 *  delete it. */
function KbCard({
    kb,
    defaultInstruction,
    sources,
    entityTypes,
    open,
    onToggle,
    onSaved,
    onDeleted,
}: {
    kb: AdminKb;
    defaultInstruction: string;
    sources: SourceOption[];
    entityTypes: EntityType[];
    open: boolean;
    onToggle: () => void;
    onSaved: () => void;
    onDeleted: (text: string) => void;
}) {
    const { t } = useI18n();
    const [title, setTitle] = useState(kb.title);
    const [groups, setGroups] = useState(kb.groups);
    const [instruction, setInstruction] = useState(kb.rerank_instruction ?? "");
    const [filters, setFilters] = useState(kb.filters);
    const [source, setSource] = useState(kb.document_source ?? "");
    const [entityOverrides, setEntityOverrides] = useState<Record<string, string>>({});
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    const savedEntityMap = buildEntityMap(entityTypes);
    const entityMap = { ...savedEntityMap, ...entityOverrides };
    const entityDirty = Object.entries(entityOverrides).some(([field, next]) => (savedEntityMap[field] ?? "") !== next);

    const dirty =
        title.trim() !== kb.title ||
        (instruction.trim() || null) !== kb.rerank_instruction ||
        [...groups].sort().join("\n") !== [...kb.groups].sort().join("\n") ||
        JSON.stringify(filters) !== JSON.stringify(kb.filters) ||
        (source || null) !== kb.document_source ||
        entityDirty;
    const sourceTitle = (name: string) => sources.find((s) => s.name === name)?.title ?? t("admin.documentSourceMissing", { source: name });

    const save = async () => {
        setBusy(true);
        try {
            await api.saveKb(kb.name, title.trim() || kb.name, instruction.trim() || null);
            await api.saveKbGroups(kb.name, groups);
            await api.saveKbFilters(kb.name, filters);
            if ((source || null) !== kb.document_source) await api.saveKbDocumentSource(kb.name, source || null);
            if (entityDirty) {
                for (const et of entityTypes) {
                    const nextFields = new Set(et.metadata_fields);
                    for (const [field, assigned] of Object.entries(entityOverrides)) {
                        if (assigned === et.type) nextFields.add(field);
                        else nextFields.delete(field);
                    }
                    const sortedNext = [...nextFields];
                    const changed =
                        sortedNext.length !== et.metadata_fields.length || sortedNext.some((f) => !et.metadata_fields.includes(f));
                    if (changed) {
                        await api.saveEntityType(et.type, {
                            label: et.label,
                            description: et.description,
                            key_pattern: et.key_pattern,
                            context_words: et.context_words,
                            metadata_fields: sortedNext,
                        });
                    }
                }
                setEntityOverrides({});
            }
            setNotice({ ok: true, text: t("admin.saved") });
            onSaved();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    return (
        <div className="rounded-xl border border-border bg-card">
            <button type="button" onClick={onToggle} className="flex w-full items-center gap-3 px-5 py-3.5 text-left">
                {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
                <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{kb.title}</span>
                    <span className="block truncate font-mono text-[12px] text-muted-foreground">{kb.name}</span>
                </span>
                <span className="shrink-0 text-[13px] text-muted-foreground">
                    {kb.groups.length === 0
                        ? t("admin.noGroups")
                        : kb.groups.length === 1
                          ? t("admin.groupOne")
                          : t("admin.groupCount", { count: kb.groups.length })}
                    {kb.rerank_instruction && ` · ${t("admin.ownInstruction")}`}
                    {kb.filters.length > 0 &&
                        ` · ${kb.filters.length === 1 ? t("admin.filterOne") : t("admin.filterCount", { count: kb.filters.length })}`}
                    {kb.document_source && ` · ${t("admin.originalsFrom", { source: sourceTitle(kb.document_source) })}`}
                </span>
            </button>
            {open && (
                <div className="flex flex-col gap-4 border-t border-border px-5 py-4">
                    <Field label={t("admin.kbTitle")}>
                        <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} />
                    </Field>
                    <div className="flex flex-col gap-1">
                        <GroupPicker label={t("admin.groups")} value={groups} onChange={setGroups} />
                        <span className="text-[12px] text-muted-foreground">{t("admin.kbGroupsHint")}</span>
                    </div>
                    <Field label={t("admin.instruction")} hint={t("admin.instructionHint")}>
                        <textarea
                            className={input}
                            rows={3}
                            value={instruction}
                            placeholder={defaultInstruction}
                            onChange={(e) => setInstruction(e.target.value)}
                        />
                    </Field>
                    <FilterFields
                        kb={kb.name}
                        value={filters}
                        onChange={setFilters}
                        entityTypes={entityTypes}
                        entityMap={entityMap}
                        onEntityMap={(field, et) => setEntityOverrides((prev) => ({ ...prev, [field]: et }))}
                    />
                    {(sources.length > 0 || kb.document_source) && (
                        <div className="flex flex-col gap-1 text-sm">
                            <span className="font-medium">{t("admin.documentSource")}</span>
                            <Select
                                className="w-80 max-w-full"
                                label={t("admin.documentSource")}
                                value={source}
                                onChange={setSource}
                                options={[
                                    { value: "", label: t("admin.documentSourceKeep") },
                                    ...sources.map((s) => ({ value: s.name, label: s.title })),
                                    ...(kb.document_source && !sources.some((s) => s.name === kb.document_source)
                                        ? [{ value: kb.document_source, label: sourceTitle(kb.document_source) }]
                                        : []),
                                ]}
                            />
                            <span className="text-[12px] text-muted-foreground">{t("admin.documentSourceHint")}</span>
                        </div>
                    )}
                    <div className="flex items-center gap-3">
                        <SaveButton dirty={dirty} busy={busy} onSave={save} />
                        <Notice notice={notice} />
                    </div>
                    <DeleteKb name={kb.name} onDeleted={onDeleted} />
                </div>
            )}
        </div>
    );
}

/** A new KB by display name and technical ID; readable by nobody until it has groups. */
function NewKb({ existing, onCreated }: { existing: string[]; onCreated: (name: string) => void }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const [title, setTitle] = useState("");
    const [name, setName] = useState("");
    const [idTouched, setIdTouched] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const valid = KB_NAME.test(name) && !existing.includes(name);

    const create = async () => {
        try {
            await api.saveKb(name, title.trim() || name, null);
            setOpen(false);
            setName("");
            setTitle("");
            setIdTouched(false);
            onCreated(name);
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    if (!open)
        return (
            <Button variant="secondary" className="w-fit" onClick={() => setOpen(true)}>
                <Plus className="h-4 w-4" />
                {t("admin.newKb")}
            </Button>
        );
    return (
        <Card>
            <div className="grid gap-4 sm:grid-cols-2">
                <Field label={t("admin.kbTitle")}>
                    <input
                        className={input}
                        value={title}
                        onChange={(e) => {
                            const nextTitle = e.target.value;
                            setTitle(nextTitle);
                            if (!idTouched) setName(slugifyId(nextTitle, { separator: "-" }));
                        }}
                    />
                </Field>
                <Field label={t("admin.kbName")} hint={existing.includes(name) ? t("admin.kbExists") : t("admin.kbNameHint")}>
                    <input
                        className={`${input} font-mono`}
                        value={name}
                        onChange={(e) => {
                            const next = e.target.value.toLowerCase();
                            setName(next);
                            setIdTouched(next.length > 0);
                        }}
                    />
                </Field>
            </div>
            <div className="flex items-center gap-3">
                <Button onClick={create} disabled={!valid}>
                    {t("admin.create")}
                </Button>
                <Button variant="secondary" onClick={() => setOpen(false)}>
                    {t("chat.cancel")}
                </Button>
                <Notice notice={notice} />
            </div>
        </Card>
    );
}

/** The KBs: who reads them, how their passages are ranked, who may push to them. */
export default function KbsPage() {
    const { t } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[] | null>(null);
    const [defaultInstruction, setDefaultInstruction] = useState("");
    const [sources, setSources] = useState<SourceOption[]>([]);
    const [entityTypes, setEntityTypes] = useState<EntityType[]>([]);
    const [open, setOpen] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [deleted, setDeleted] = useState<string | null>(null);

    const load = useCallback(
        () =>
            Promise.all([api.adminKbs(), api.adminDefaults(), api.entityTypes().catch(() => [] as EntityType[])])
                .then(([list, defaults, types]) => {
                    setKbs(list);
                    setDefaultInstruction(defaults.rerank_instruction);
                    setSources(defaults.document_sources);
                    setEntityTypes(types);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [],
    );
    useEffect(() => {
        load();
    }, [load]);

    return (
        <>
            <PageTitle title={t("admin.kbs")} hint={t("admin.kbsHint")} />
            <NewKb
                existing={kbs?.map((kb) => kb.name) ?? []}
                onCreated={(name) => {
                    load();
                    setOpen(name);
                }}
            />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {deleted && <p className="text-sm text-primary">{deleted}</p>}
            {kbs?.map((kb) => (
                <KbCard
                    key={kb.name}
                    kb={kb}
                    defaultInstruction={defaultInstruction}
                    sources={sources}
                    entityTypes={entityTypes}
                    open={open === kb.name}
                    onToggle={() => setOpen((o) => (o === kb.name ? null : kb.name))}
                    onSaved={load}
                    onDeleted={(text) => {
                        setDeleted(text);
                        setOpen(null);
                        load();
                    }}
                />
            ))}
        </>
    );
}

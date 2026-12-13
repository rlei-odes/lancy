"use client";

import { useEffect, useState } from "react";
import { api, ChunkDocument, Filters } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { fileName } from "@/lib/sources";
import { Button, errorText, input } from "@/components/admin-ui";
import { FilterBar, useFacets } from "@/components/filter-bar";

/** Documents listed for selection, at most; "select all" takes every match up to the job limit. */
const SHOWN = 200;
export const MAX_DOCUMENTS = 5000;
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
                {result && result.missing.length > 0 && (
                    <span className="text-warning">{t("batch.pasteMissing", { count: result.missing.length })}</span>
                )}
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
        </div>
    );
}

/** The documents to analyse: found by part of their name under the KB's filters, picked one by one or all at
 *  once; or named in a pasted list. */
export function DocumentPicker({ kb, selected, onChange }: { kb: string; selected: Set<string>; onChange: (s: Set<string>) => void }) {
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
                        className={cn(
                            "rounded-lg px-2.5 py-1",
                            paste === p ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted",
                        )}
                    >
                        {t(p ? "batch.paste" : "batch.find")}
                    </button>
                ))}
            </div>
            {paste ? (
                <PastedDocuments kb={kb} selected={selected} onChange={onChange} />
            ) : (
                <>
                    <input
                        className={input}
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        placeholder={t("batch.findDocuments")}
                    />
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
                                <span className="shrink-0 text-[12px] text-muted-foreground">
                                    {t("explore.chunkCount", { count: d.chunks })}
                                </span>
                            </label>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

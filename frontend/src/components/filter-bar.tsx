"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, Filter, X } from "lucide-react";
import { api, DateFilter, Facet, Filters } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { useDismiss } from "@/lib/use-dismiss";
import { formatDate } from "@/lib/dates";
import { groupLanguages } from "@/lib/languages";
import { DateInput } from "@/components/date-input";

/** Values listed in a field's menu before it offers a search box. */
const SEARCH_FROM = 10;

const LANGUAGE_FIELDS = new Set(["language", "detected_language"]);

/** A filter field's name for people: the fixed fields translated, an `extra` key as the DMS names it. */
export function useFieldLabel() {
    const { t } = useI18n();
    return useCallback(
        (field: string) => (field.startsWith("extra.") ? field.slice("extra.".length) : t(`filter.field.${field}` as Key)),
        [t],
    );
}

/** How a value shows: language codes by their name in the UI's language. */
function useValueLabel() {
    const { locale } = useI18n();
    return useCallback(
        (field: string, value: string) => {
            if (!LANGUAGE_FIELDS.has(field)) return value;
            try {
                return new Intl.DisplayNames([locale], { type: "language" }).of(value) ?? value;
            } catch {
                return value;
            }
        },
        [locale],
    );
}

export const isEmpty = (filters: Filters) => Object.keys(filters).length === 0;

/** Drops a field whose value holds nothing, so an empty choice is no filter. */
function setField(filters: Filters, field: string, value: string[] | DateFilter): Filters {
    const next = { ...filters };
    const empty = Array.isArray(value) ? value.length === 0 : !value.from && !value.to && !value.years?.length;
    if (empty) delete next[field];
    else next[field] = value;
    return next;
}

/** The KB's filters as of now; reloaded when the KB changes. Empty while loading (`loaded` false) or when the KB offers none. */
export function useFacets(kb: string) {
    const [facets, setFacets] = useState<Facet[]>([]);
    const [loaded, setLoaded] = useState(false);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        setFacets([]);
        setLoaded(false);
        setError(null);
        if (!kb) return;
        let live = true;
        api.kbFilters(kb)
            .then((f) => {
                if (!live) return;
                setFacets(f);
                setLoaded(true);
            })
            .catch((e) => live && setError(e instanceof Error ? e.message : String(e)));
        return () => {
            live = false;
        };
    }, [kb]);
    return { facets, loaded, error };
}

/** A keyword field's values as offered: rare detected languages apart (`others`), chosen together. */
const offered = (facet: Facet & { kind: "keyword" }) =>
    facet.field === "detected_language" ? groupLanguages(facet.values) : { named: facet.values, others: [] };

/** What a field's filter holds, in words: its values, years and range; "any" when it holds nothing. */
function useSummary() {
    const { t } = useI18n();
    const valueLabel = useValueLabel();
    return useCallback(
        (facet: Facet, value: string[] | DateFilter | undefined) => {
            if (Array.isArray(value) && value.length) {
                const rare = new Set(facet.kind === "keyword" ? offered(facet).others.map((v) => v.value) : []);
                const labels = value.filter((v) => !rare.has(v)).map((v) => valueLabel(facet.field, v));
                if (value.some((v) => rare.has(v))) labels.push(t("filter.otherLanguages"));
                return labels.length > 2 ? t("filter.more", { first: labels[0], count: labels.length - 1 }) : labels.join(", ");
            }
            if (value && !Array.isArray(value)) {
                const parts = [];
                if (value.years?.length) parts.push([...value.years].sort().join(", "));
                if (value.from && value.to) parts.push(`${formatDate(value.from)}–${formatDate(value.to)}`);
                else if (value.from) parts.push(t("filter.since", { date: formatDate(value.from) }));
                else if (value.to) parts.push(t("filter.until", { date: formatDate(value.to) }));
                return parts.join("; ");
            }
            return t("filter.any");
        },
        [t, valueLabel],
    );
}

/** The KB's filters behind one button, for the chat's composer: its size and place never change, whatever the KB
 *  offers. The button counts the fields set; its panel holds every field's choices, or, `locked` (a conversation's
 *  filter, fixed when it started), what was chosen. Disabled when the KB offers none. */
export function FilterButton({
    facets,
    loaded,
    value,
    onChange,
    locked,
}: {
    facets: Facet[];
    loaded: boolean;
    value: Filters;
    onChange: (filters: Filters) => void;
    locked: boolean;
}) {
    const { t } = useI18n();
    const fieldLabel = useFieldLabel();
    const summary = useSummary();
    const root = useRef<HTMLDivElement>(null);
    const [open, setOpen] = useState(false);
    // Upward (from the composer at the bottom) unless there is more room below (the search bar at the top).
    const [up, setUp] = useState(true);
    const close = useCallback(() => setOpen(false), []);
    useDismiss(root, open, close);

    const toggle = () => {
        const rect = root.current?.getBoundingClientRect();
        if (rect) setUp(rect.top > window.innerHeight - rect.bottom);
        setOpen((o) => !o);
    };

    const count = Object.keys(value).length;
    const unavailable = (loaded && facets.length === 0) || (locked && count === 0);
    const hint = unavailable
        ? t(locked ? "filter.noneSet" : "filter.none")
        : facets
              .filter((f) => value[f.field])
              .map((f) => `${fieldLabel(f.field)}: ${summary(f, value[f.field])}`)
              .join("\n");

    return (
        <div ref={root} className="relative">
            <button
                type="button"
                disabled={unavailable || !loaded}
                onClick={toggle}
                aria-expanded={open}
                aria-haspopup="dialog"
                title={hint || undefined}
                className={cn(
                    "flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] disabled:opacity-50",
                    count ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted",
                )}
            >
                <Filter className="h-3.5 w-3.5 shrink-0" aria-hidden />
                {t("filter.title")}
                {count > 0 && (
                    <span className="rounded-full bg-primary px-1.5 text-[11px] font-medium leading-4 text-primary-foreground">
                        {count}
                    </span>
                )}
            </button>
            {open && (
                <div
                    role="dialog"
                    aria-label={t("filter.title")}
                    className={cn(
                        "absolute left-0 z-30 flex max-h-[70vh] w-80 flex-col gap-3 overflow-y-auto rounded-lg border border-border bg-card p-3 text-sm shadow-lg",
                        up ? "bottom-full mb-1" : "top-full mt-1",
                    )}
                >
                    {locked && <p className="px-1.5 text-[12px] text-muted-foreground">{t("filter.locked")}</p>}
                    {(locked ? facets.filter((f) => value[f.field]) : facets).map((f) => (
                        <section key={f.field} className="flex flex-col gap-1">
                            <h3 className="px-1.5 text-[12px] font-medium">{fieldLabel(f.field)}</h3>
                            {locked ? (
                                <p className="px-1.5 text-[13px]">{summary(f, value[f.field])}</p>
                            ) : f.kind === "keyword" ? (
                                <ValueChoices
                                    facet={f}
                                    value={(value[f.field] as string[] | undefined) ?? []}
                                    onChange={(v) => onChange(setField(value, f.field, v))}
                                />
                            ) : (
                                <DateChoices
                                    facet={f}
                                    value={(value[f.field] as DateFilter | undefined) ?? {}}
                                    onChange={(v) => onChange(setField(value, f.field, v))}
                                />
                            )}
                        </section>
                    ))}
                    {!locked && count > 0 && (
                        <button
                            type="button"
                            onClick={() => onChange({})}
                            className="self-start rounded px-1.5 text-[12px] text-primary hover:underline"
                        >
                            {t("filter.clear")}
                        </button>
                    )}
                </div>
            )}
        </div>
    );
}

/** One chip per filter the KB offers, each opening its choices: values with
 *  document counts, or for a date the years and a range. `locked`: shown,
 *  not changed (a conversation's filter, fixed when it started). `up`: menus
 *  open above the chips (the chat's composer, at the bottom). */
export function FilterBar({
    facets,
    value,
    onChange,
    locked = false,
    up = false,
    className,
}: {
    facets: Facet[];
    value: Filters;
    onChange: (filters: Filters) => void;
    locked?: boolean;
    up?: boolean;
    className?: string;
}) {
    const { t } = useI18n();
    if (facets.length === 0) return null;
    const shown = locked ? facets.filter((f) => value[f.field]) : facets;
    if (locked && shown.length === 0) return null;
    return (
        <div className={cn("flex flex-wrap items-center gap-1.5", className)} role="group" aria-label={t("filter.title")}>
            <Filter className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            {shown.map((facet) => (
                <FilterChip
                    key={facet.field}
                    facet={facet}
                    value={value[facet.field]}
                    locked={locked}
                    up={up}
                    onChange={(v) => onChange(setField(value, facet.field, v))}
                />
            ))}
            {!locked && !isEmpty(value) && (
                <button
                    type="button"
                    onClick={() => onChange({})}
                    className="rounded px-1.5 text-[12px] text-muted-foreground hover:text-foreground"
                >
                    {t("filter.clear")}
                </button>
            )}
        </div>
    );
}

function FilterChip({
    facet,
    value,
    locked,
    up,
    onChange,
}: {
    facet: Facet;
    value: string[] | DateFilter | undefined;
    locked: boolean;
    up: boolean;
    onChange: (value: string[] | DateFilter) => void;
}) {
    const fieldLabel = useFieldLabel();
    const summary = useSummary()(facet, value);
    const root = useRef<HTMLDivElement>(null);
    const [open, setOpen] = useState(false);
    const close = useCallback(() => setOpen(false), []);
    useDismiss(root, open, close);
    const set = value !== undefined;

    return (
        <div ref={root} className="relative">
            <button
                type="button"
                disabled={locked}
                onClick={() => setOpen((o) => !o)}
                aria-expanded={open}
                aria-haspopup="dialog"
                className={cn(
                    "flex h-7 max-w-72 items-center gap-1 rounded-full border px-2.5 text-[12px] disabled:cursor-default",
                    set ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted",
                )}
            >
                <span className="shrink-0 font-medium">{fieldLabel(facet.field)}:</span>
                <span className="truncate">{summary}</span>
                {!locked && <ChevronDown className={cn("h-3 w-3 shrink-0 transition-transform", open && "rotate-180")} />}
            </button>
            {open && (
                <div
                    role="dialog"
                    aria-label={fieldLabel(facet.field)}
                    className={cn(
                        "absolute left-0 z-30 w-72 rounded-lg border border-border bg-card p-2 text-sm shadow-lg",
                        up ? "bottom-full mb-1" : "top-full mt-1",
                    )}
                >
                    {facet.kind === "keyword" ? (
                        <ValueChoices facet={facet} value={Array.isArray(value) ? value : []} onChange={onChange} />
                    ) : (
                        <DateChoices facet={facet} value={value && !Array.isArray(value) ? value : {}} onChange={onChange} />
                    )}
                </div>
            )}
        </div>
    );
}

function Check({
    checked,
    onChange,
    label,
    count,
    title,
}: {
    checked: boolean;
    onChange: (on: boolean) => void;
    label: string;
    count: number;
    title?: string;
}) {
    return (
        <label title={title} className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 hover:bg-muted">
            <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-primary" />
            <span className="min-w-0 flex-1 truncate">{label}</span>
            <span className="text-[12px] tabular-nums text-muted-foreground">{count}</span>
        </label>
    );
}

function ValueChoices({
    facet,
    value,
    onChange,
}: {
    facet: Facet & { kind: "keyword" };
    value: string[];
    onChange: (v: string[]) => void;
}) {
    const { t } = useI18n();
    const valueLabel = useValueLabel();
    const [query, setQuery] = useState("");
    const q = query.trim().toLowerCase();
    const { named, others } = offered(facet);
    const found = (v: { value: string }) => !q || `${v.value} ${valueLabel(facet.field, v.value)}`.toLowerCase().includes(q);
    const values = named.filter(found);
    // Found by its own name, or by a language in it.
    const showOthers = others.length > 0 && (others.some(found) || t("filter.otherLanguages").toLowerCase().includes(q));
    const rare = others.map((v) => v.value);
    const toggle = (v: string, on: boolean) => onChange(on ? [...value, v] : value.filter((x) => x !== v));
    return (
        <div className="flex flex-col gap-1">
            {named.length >= SEARCH_FROM && (
                <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t("filter.searchValues")}
                    aria-label={t("filter.searchValues")}
                    className="mb-1 h-8 rounded-md border border-border bg-background px-2 text-[13px] outline-none focus:border-primary"
                />
            )}
            <div className="max-h-60 overflow-y-auto">
                {values.map((v) => (
                    <Check
                        key={v.value}
                        checked={value.includes(v.value)}
                        onChange={(on) => toggle(v.value, on)}
                        label={valueLabel(facet.field, v.value)}
                        count={v.documents}
                    />
                ))}
                {showOthers && (
                    <Check
                        checked={rare.some((v) => value.includes(v))}
                        onChange={(on) => onChange([...value.filter((v) => !rare.includes(v)), ...(on ? rare : [])])}
                        label={t("filter.otherLanguages")}
                        count={others.reduce((n, v) => n + v.documents, 0)}
                        title={others.map((v) => `${valueLabel(facet.field, v.value)}: ${v.documents}`).join("\n")}
                    />
                )}
                {values.length === 0 && !showOthers && (
                    <p className="px-1.5 py-1 text-[13px] text-muted-foreground">{t("filter.noValues")}</p>
                )}
            </div>
        </div>
    );
}

function DateChoices({
    facet,
    value,
    onChange,
}: {
    facet: Facet & { kind: "date" };
    value: DateFilter;
    onChange: (v: DateFilter) => void;
}) {
    const { t } = useI18n();
    const years = value.years ?? [];
    const toggle = (y: number, on: boolean) => onChange({ ...value, years: on ? [...years, y].sort() : years.filter((x) => x !== y) });
    const bound = (key: "from" | "to", v: string) => {
        const next = { ...value };
        if (v) next[key] = v;
        else delete next[key];
        onChange(next);
    };
    return (
        <div className="flex flex-col gap-2">
            <div>
                <p className="px-1.5 pb-1 text-[12px] font-medium text-muted-foreground">{t("filter.years")}</p>
                <div className="grid max-h-48 grid-cols-2 gap-x-1 overflow-y-auto">
                    {[...facet.years].reverse().map((y) => (
                        <Check
                            key={y.year}
                            checked={years.includes(y.year)}
                            onChange={(on) => toggle(y.year, on)}
                            label={String(y.year)}
                            count={y.documents}
                        />
                    ))}
                </div>
                {facet.years.length === 0 && <p className="px-1.5 text-[13px] text-muted-foreground">{t("filter.noValues")}</p>}
            </div>
            <div className="grid grid-cols-2 gap-2 border-t border-border px-1.5 pt-2">
                {(["from", "to"] as const).map((key) => (
                    <label key={key} className="flex flex-col gap-0.5 text-[12px] text-muted-foreground">
                        {t(key === "from" ? "filter.from" : "filter.to")}
                        <span className="flex items-center gap-1">
                            <DateInput
                                value={value[key] ?? ""}
                                onChange={(iso) => bound(key, iso)}
                                className="h-8 w-full min-w-0 rounded-md border border-border bg-background px-1.5 text-[13px] text-foreground outline-none focus:border-primary"
                            />
                            {value[key] && (
                                <button
                                    type="button"
                                    onClick={() => bound(key, "")}
                                    aria-label={t("filter.clear")}
                                    className="rounded p-0.5 hover:bg-muted"
                                >
                                    <X className="h-3 w-3" />
                                </button>
                            )}
                        </span>
                    </label>
                ))}
            </div>
            <p className="px-1.5 text-[11px] text-muted-foreground">{t("filter.dateHint")}</p>
        </div>
    );
}

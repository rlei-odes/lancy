import { useEffect, useMemo, useState } from "react";
import {
    ChevronDown,
    CircleDot,
    ExternalLink,
    Factory,
    FileText,
    LucideIcon,
    MessageSquareWarning,
    Receipt,
    ReceiptText,
    ShoppingBag,
    Truck,
    Undo2,
} from "lucide-react";
import { api, EntityTimeline, EntityTimelineDocument, EntityTimelineEvent, EntityYear } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { clusters, eventOrders, formatMoney, formatQuantity, yearSpan } from "@/lib/timeline";
import { errorText } from "@/components/admin-ui";
import { LoadingState } from "@/components/loading-state";

/** The ERP event categories with a symbol and a name of their own; any other shows as pushed. */
const CATEGORIES: Record<string, LucideIcon> = {
    sales_order: ShoppingBag,
    production_batch: Factory,
    delivery: Truck,
    rma: Undo2,
    complaint: MessageSquareWarning,
    invoice: Receipt,
    credit_note: ReceiptText,
};
/** What went wrong stands out in colour; nothing else does. */
const PROBLEMS = new Set(["rma", "complaint"]);

type Item = { key: string; date: string | null } & (
    { kind: "erp"; event: EntityTimelineEvent } | { kind: "doc"; doc: EntityTimelineDocument }
);

const erpItems = (data: EntityTimeline): Item[] =>
    data.events.filter((e) => e.origin === "erp").map((event) => ({ kind: "erp", key: `ev-${event.id}`, date: event.event_date, event }));
const docItems = (data: EntityTimeline): Item[] =>
    data.documents.map((doc) => ({ kind: "doc", key: `doc-${doc.doc}`, date: doc.doc_date, doc }));

const isProblem = (item: Item) => item.kind === "erp" && PROBLEMS.has(item.event.category ?? "");

function ItemIcon({ item, className }: { item: Item; className: string }) {
    const Icon = item.kind === "doc" ? FileText : (CATEGORIES[item.event.category ?? ""] ?? CircleDot);
    return <Icon className={className} aria-hidden />;
}

/** "Sales order, 200 pcs for CHF 88’000", or a document's title. */
function useItemTitle(): (item: Item) => string {
    const { t } = useI18n();
    return (item) => {
        if (item.kind === "doc") return item.doc.title || item.doc.filename;
        const { category, quantity, unit, value, currency } = item.event;
        const name = category
            ? category in CATEGORIES
                ? t(`timeline.category.${category}` as Key)
                : category.replaceAll("_", " ")
            : t("entity.origin.erp");
        const money = value !== null && currency ? formatMoney(value, currency) : null;
        const amount = quantity !== null ? formatQuantity(quantity, unit) : null;
        if (amount && money) return `${name}, ${t("timeline.quantityFor", { quantity: amount, value: money })}`;
        return [name, amount ?? money].filter(Boolean).join(", ");
    };
}

/** What stands under an item's title: what the ERP said with its numbers, or the document's type and number. */
function ItemDetail({ item }: { item: Item }) {
    const { t } = useI18n();
    const date = item.date && <span className="tabular-nums">{formatDate(item.date)}</span>;
    if (item.kind === "erp") {
        const refs = item.event.references.length ? item.event.references.map((r) => r.ref) : [item.event.external_id];
        return (
            <p className="text-[13px] text-muted-foreground">
                {date} {item.event.summary}{" "}
                {refs.map((ref) => (
                    <span key={ref} className="mr-1.5 inline-block font-mono text-[12px]">
                        {ref}
                    </span>
                ))}
            </p>
        );
    }
    const { doc } = item;
    return (
        <p className="text-[13px] text-muted-foreground">
            {date} {doc.document_type} <span className="inline-block font-mono text-[12px]">{doc.doc_id}</span>
            {doc.revision && ` ${t("docs.revision", { revision: doc.revision })}`}
            {doc.role === "mention" && `, ${t("timeline.mentionsIt")}`}
            {!doc.current && <span className="text-warning">, {t("docs.superseded")}</span>}
        </p>
    );
}

function ItemCard({ item, marked, chosen }: { item: Item; marked: boolean; chosen: boolean }) {
    const { t } = useI18n();
    const title = useItemTitle();
    const problem = isProblem(item);
    return (
        <article
            id={item.key}
            className={cn(
                "scroll-mt-4 rounded-lg border bg-card px-3 py-2 transition-shadow",
                problem ? "border-focus" : "border-border",
                marked && "ring-2 ring-primary/30",
                chosen && "ring-2 ring-primary",
            )}
        >
            <div className="flex items-start gap-2">
                <ItemIcon
                    item={item}
                    className={cn(
                        "mt-0.5 h-4 w-4 shrink-0",
                        problem ? "text-focus" : item.kind === "erp" ? "text-primary" : "text-muted-foreground",
                    )}
                />
                <h4
                    className={cn(
                        "min-w-0 flex-1 break-words text-sm leading-snug",
                        item.kind === "erp" && "font-semibold",
                        problem && "text-focus",
                    )}
                >
                    {title(item)}
                </h4>
                {item.kind === "doc" && item.doc.external_url && (
                    <a
                        href={item.doc.external_url}
                        target="_blank"
                        rel="noreferrer"
                        title={t("docs.openInDms")}
                        aria-label={t("docs.openInDms")}
                        className="-m-1 rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-primary"
                    >
                        <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                )}
            </div>
            <div className="pl-6">
                <ItemDetail item={item} />
            </div>
        </article>
    );
}

const DAY_MS = 86_400_000;
const time = (day: string) => new Date(`${day}T00:00:00Z`).getTime();
/** Marks nearer than this, in percent of the track, join. */
const GAP = 3.2;

type Mark = { at: number; item: Item };

/** The recent years on one line: the ERP events on it, the documents above. Choosing one marks the events of its
 *  sales order, on the track and in the lanes below; the rest stays as it is. */
function Track({
    items,
    orders,
    firstYear,
    chosen,
    order,
    onChoose,
    onShow,
}: {
    items: Item[];
    orders: Map<number, string>;
    firstYear: number;
    chosen: string[];
    /** The order of what is chosen, when it all belongs to one. */
    order: string | undefined;
    onChoose: (keys: string[]) => void;
    onShow: (item: Item) => void;
}) {
    const { t, lang } = useI18n();
    const title = useItemTitle();
    const dated = items.filter((i) => i.date);
    const start = time(`${firstYear}-01-01`);
    // Up to today, or to what is already planned beyond it.
    const end = Math.max(Date.now(), ...dated.map((i) => time(i.date!))) + 12 * DAY_MS;
    const at = (ms: number) => 2 + ((ms - start) / (end - start)) * 96;
    const marks = (kind: Item["kind"]) =>
        clusters<Mark>(
            dated.filter((i) => i.kind === kind).map((item) => ({ at: at(time(item.date!)), item })),
            GAP,
        );

    const orderOf = (i: Item) => (i.kind === "erp" ? orders.get(i.event.id) : undefined);
    const chosenItems = items.filter((i) => chosen.includes(i.key));
    const inOrder = order ? items.filter((i) => orderOf(i) === order) : [];
    const places = inOrder.filter((i) => i.date).map((i) => at(time(i.date!)));

    const quarters: { ms: number; label: string; year: boolean }[] = [];
    const month = new Intl.DateTimeFormat(lang, { month: "short", timeZone: "UTC" });
    for (let y = firstYear; Date.UTC(y, 0, 1) < end; y++)
        for (const m of [0, 3, 6, 9]) {
            const ms = Date.UTC(y, m, 1);
            if (ms < end) quarters.push({ ms, label: m === 0 ? String(y) : month.format(ms), year: m === 0 });
        }

    const mark = (cluster: { at: number; items: Mark[] }, y: number) => {
        const its = cluster.items.map((m) => m.item);
        const on = its.some((i) => chosen.includes(i.key));
        const member = !!order && its.some((i) => orderOf(i) === order);
        const problem = its.some(isProblem);
        const erp = its[0].kind === "erp";
        return (
            <foreignObject
                key={its[0].key}
                x={`${cluster.at}%`}
                y={y}
                width={32}
                height={32}
                transform="translate(-16 0)"
                className="overflow-visible"
            >
                <button
                    type="button"
                    onClick={() => onChoose(on ? [] : its.map((i) => i.key))}
                    aria-pressed={on}
                    title={its.map((i) => `${formatDate(i.date!)} ${title(i)}`).join("\n")}
                    aria-label={its.length > 1 ? t("timeline.several", { count: its.length }) : title(its[0])}
                    className={cn(
                        "m-0.5 flex h-7 w-7 items-center justify-center rounded-full border-2 text-xs font-semibold tabular-nums transition-transform hover:scale-110",
                        problem
                            ? cn("border-focus", member ? "bg-focus text-card" : "bg-card text-focus")
                            : erp
                              ? cn("border-primary", member ? "bg-primary text-primary-foreground" : "bg-card text-primary")
                              : "border-muted-foreground/40 bg-card text-muted-foreground",
                        on && (problem ? "outline-2 outline-offset-1 outline-focus" : "outline-2 outline-offset-1 outline-primary"),
                    )}
                >
                    {its.length > 1 ? its.length : <ItemIcon item={its[0]} className="h-3.5 w-3.5" />}
                </button>
            </foreignObject>
        );
    };

    return (
        <div className="rounded-xl border border-border bg-card px-4 py-3">
            <svg width="100%" height={106} role="group" aria-label={t("timeline.track")} className="overflow-visible">
                {quarters.map((q) => (
                    <g key={q.ms}>
                        <line
                            x1={`${at(q.ms)}%`}
                            x2={`${at(q.ms)}%`}
                            y1={q.year ? 4 : 58}
                            y2={78}
                            className={q.year ? "stroke-muted-foreground/50" : "stroke-border"}
                        />
                        <text
                            x={`${at(q.ms)}%`}
                            y={96}
                            textAnchor={q.year && q.ms === start ? "start" : "middle"}
                            className={cn("text-[12px]", q.year ? "fill-foreground font-semibold" : "fill-muted-foreground")}
                        >
                            {q.label}
                        </text>
                    </g>
                ))}
                <line x1="0" x2="100%" y1={62} y2={62} strokeWidth={2} className="stroke-border" />
                {places.length > 1 && (
                    <line
                        x1={`${Math.min(...places)}%`}
                        x2={`${Math.max(...places)}%`}
                        y1={62}
                        y2={62}
                        strokeWidth={4}
                        strokeLinecap="round"
                        className="stroke-primary"
                    />
                )}
                {marks("doc").map((c) => mark(c, 6))}
                {marks("erp").map((c) => mark(c, 46))}
            </svg>
            <div className="mt-2 max-h-44 overflow-y-auto border-t border-border pt-2.5">
                {chosenItems.length === 0 ? (
                    <p className="text-[13px] text-muted-foreground">{t(dated.length ? "timeline.trackHint" : "timeline.trackEmpty")}</p>
                ) : (
                    <ul className="flex flex-col gap-2">
                        <li className="flex items-center justify-between gap-3 text-[13px] text-muted-foreground">
                            {order
                                ? inOrder.length === 1
                                    ? t("timeline.orderAlone", { order })
                                    : t("timeline.orderMarked", { order, count: inOrder.length })
                                : t(chosenItems.length > 1 ? "timeline.chooseOne" : "timeline.noOrder")}
                            <button
                                type="button"
                                onClick={() => onChoose([])}
                                className="shrink-0 rounded-md px-2 py-0.5 font-medium text-primary hover:bg-primary/10"
                            >
                                {t("timeline.clear")}
                            </button>
                        </li>
                        {chosenItems.map((item) => (
                            <li key={item.key} className="flex items-start gap-3">
                                <div className="min-w-0 flex-1">
                                    <p className={cn("text-sm font-semibold", isProblem(item) && "text-focus")}>
                                        {chosenItems.length > 1 ? (
                                            <button
                                                type="button"
                                                onClick={() => onChoose([item.key])}
                                                className="text-left hover:underline"
                                            >
                                                {title(item)}
                                            </button>
                                        ) : (
                                            title(item)
                                        )}
                                    </p>
                                    <ItemDetail item={item} />
                                </div>
                                <button
                                    type="button"
                                    onClick={() => onShow(item)}
                                    className="shrink-0 rounded-md px-2 py-1 text-[13px] font-medium text-primary hover:bg-primary/10"
                                >
                                    {t("timeline.showBelow")}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </div>
        </div>
    );
}

/** The facts the LLM extracted from documents, folded: a document yields many. */
function Extracted({ events, names }: { events: EntityTimelineEvent[]; names: Map<string, string> }) {
    const { t } = useI18n();
    return (
        <details className="group rounded-lg px-3 py-1.5 text-[13px] text-muted-foreground open:bg-muted/50">
            <summary className="flex cursor-pointer list-none items-center gap-2 hover:text-foreground">
                <ChevronDown className="h-4 w-4 -rotate-90 transition-transform group-open:rotate-0" aria-hidden />
                {events.length === 1 ? t("timeline.extractedOne") : t("timeline.extracted", { count: events.length })}
            </summary>
            <ul className="mt-1.5 flex flex-col gap-1.5 pl-6">
                {events.map((e) => (
                    <li key={e.id}>
                        {e.event_date && <span className="tabular-nums">{formatDate(e.event_date)} </span>}
                        <span className="text-foreground">{e.summary}</span>{" "}
                        <span className="break-all text-[12px]">{names.get(e.doc ?? "") ?? e.doc?.split("/").at(-1)}</span>
                    </li>
                ))}
            </ul>
        </details>
    );
}

/** One stretch of the timeline in two lanes, ERP events beside documents, month by month from the latest. */
function Lanes({ data, entry, chosen, marked }: { data: EntityTimeline; entry?: EntityYear; chosen: string[]; marked: Set<string> }) {
    const { t, lang } = useI18n();
    const names = useMemo(() => new Map(data.documents.map((d) => [d.doc, d.title || d.filename])), [data]);
    const month = useMemo(() => new Intl.DateTimeFormat(lang, { month: "short" }), [lang]);
    const items = [...erpItems(data), ...docItems(data)];
    const extracted = data.events.filter((e) => e.origin === "document");
    const months = [...new Set([...items.map((i) => i.date), ...extracted.map((e) => e.event_date)].map((d) => d?.slice(0, 7) ?? ""))]
        .sort()
        .reverse();
    const shown = data.events.length + data.documents.length;
    const total = entry ? entry.erp_events + entry.documents + entry.doc_events : shown;
    return (
        <ol className="flex flex-col">
            {shown < total && (
                <li className="pt-2 text-center text-[13px] text-muted-foreground">{t("timeline.partial", { shown, total })}</li>
            )}
            {months.map((m) => {
                const here = items
                    .filter((i) => (i.date?.slice(0, 7) ?? "") === m)
                    .sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
                const facts = extracted.filter((e) => (e.event_date?.slice(0, 7) ?? "") === m);
                const lane = (kind: Item["kind"]) =>
                    here
                        .filter((i) => i.kind === kind)
                        .map((i) => <ItemCard key={i.key} item={i} marked={marked.has(i.key)} chosen={chosen.includes(i.key)} />);
                return (
                    <li key={m || "undated"} className="grid grid-cols-[minmax(0,1fr)_72px_minmax(0,1fr)]">
                        <div className="flex flex-col gap-2 py-1.5">{lane("erp")}</div>
                        <div className="relative flex justify-center">
                            <span className="absolute inset-y-0 w-0.5 bg-border" aria-hidden />
                            <span className="relative mt-3 h-fit rounded-full bg-background px-1.5 text-center text-[13px] text-muted-foreground">
                                {m ? month.format(new Date(`${m}-01T00:00:00`)) : t("timeline.undated")}
                            </span>
                        </div>
                        <div className="flex flex-col gap-2 py-1.5">
                            {lane("doc")}
                            {facts.length > 0 && <Extracted events={facts} names={names} />}
                        </div>
                    </li>
                );
            })}
        </ol>
    );
}

/** A year's line: what was delivered and came back, its sales where shown, and what else it holds. A year with entries opens and closes. */
function YearBand({ year, entry, open, onToggle }: { year: number; entry?: EntityYear; open: boolean; onToggle: () => void }) {
    const { t } = useI18n();
    const plural = (n: number, one: Key, many: Key) => (n === 1 ? t(one) : t(many, { count: n }));
    if (!entry || entry.erp_events + entry.documents + entry.doc_events === 0)
        return (
            <div className="flex items-baseline gap-4 rounded-lg border border-dashed border-border px-4 py-2 text-sm text-muted-foreground">
                <span className="font-semibold tabular-nums">{year}</span>
                {t("timeline.emptyYear")}
            </div>
        );
    const quantity = (n: number, unit: string | null) => formatQuantity(n, unit);
    const amounts = [
        ...entry.quantities.map(({ unit, delivered, returned, net }) =>
            returned === 0
                ? t("timeline.delivered", { quantity: quantity(delivered, unit) })
                : delivered === 0
                  ? t("timeline.returned", { quantity: quantity(returned, unit) })
                  : t("timeline.net", {
                        net: quantity(net, unit),
                        delivered: quantity(delivered, null),
                        returned: quantity(returned, null),
                    }),
        ),
        ...entry.sales.map(({ currency, net }) => t("timeline.sales", { value: formatMoney(net, currency) })),
    ];
    const rest = [
        entry.orders > 0 && plural(entry.orders, "timeline.orderOne", "timeline.orders"),
        entry.erp_events > 0 && plural(entry.erp_events, "timeline.eventOne", "timeline.events"),
        entry.documents > 0 && plural(entry.documents, "timeline.documentOne", "timeline.documents"),
        entry.documents === 0 && entry.erp_events === 0 && plural(entry.doc_events, "timeline.extractedOne", "timeline.extracted"),
    ].filter(Boolean);
    return (
        <button
            type="button"
            onClick={onToggle}
            aria-expanded={open}
            className="flex w-full flex-wrap items-baseline gap-x-5 gap-y-0.5 rounded-lg bg-muted px-4 py-2 text-left text-sm hover:bg-border/60"
        >
            <span className="text-base font-semibold tabular-nums">{year}</span>
            {amounts.length > 0 && (
                <span className="tabular-nums">
                    {amounts.join(", ")}
                    {entry.without_quantity > 0 && (
                        <span className="text-muted-foreground"> ({t("timeline.withoutQuantity", { count: entry.without_quantity })})</span>
                    )}
                </span>
            )}
            <span className="text-muted-foreground">{rest.join(", ")}</span>
            <ChevronDown
                className={cn("ml-auto h-4 w-4 self-center text-muted-foreground transition-transform", open && "rotate-180")}
                aria-hidden
            />
        </button>
    );
}

/** An earlier year opened: loaded when it is. */
function EarlierYear({
    year,
    kb,
    entity,
    includeMentions,
}: {
    year: number;
    kb: string;
    entity: EntityTimeline["entity"];
    includeMentions: boolean;
}) {
    const { t } = useI18n();
    const [data, setData] = useState<EntityTimeline | null>(null);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        let current = true;
        api.entityTimeline(kb, entity.type, entity.key, includeMentions, { from: year, to: year })
            .then((d) => current && setData(d))
            .catch((e) => current && setError(errorText(e)));
        return () => {
            current = false;
        };
    }, [year, kb, entity.type, entity.key, includeMentions]);
    if (error) return <p className="px-4 py-2 text-sm text-destructive">{error}</p>;
    if (!data) return <LoadingState text={t("entity.timelineTitle")} className="px-4 py-3" />;
    return <Lanes data={data} entry={data.years.find((y) => y.year === year)} chosen={NONE} marked={NOTHING} />;
}
const NONE: string[] = [];
const NOTHING = new Set<string>();

/** Splits what was loaded for the recent years by year; "" holds the undated. */
const ofYear = (data: EntityTimeline, year: string): EntityTimeline => ({
    ...data,
    events: data.events.filter((e) => (e.event_date?.slice(0, 4) ?? "") === year),
    documents: data.documents.filter((d) => (d.doc_date?.slice(0, 4) ?? "") === year),
});

/** An object's timeline: the recent years (`data`, from `firstYear` on) on a track and in two lanes, every earlier year
 *  as one line that opens. */
export function Timeline({
    data,
    kb,
    firstYear,
    includeMentions,
}: {
    data: EntityTimeline;
    kb: string;
    firstYear: number;
    includeMentions: boolean;
}) {
    const { t } = useI18n();
    const [toggled, setToggled] = useState<Set<number>>(new Set());
    const items = useMemo(() => [...erpItems(data), ...docItems(data)], [data]);
    const orders = useMemo(() => eventOrders(data.events.filter((e) => e.origin === "erp")), [data]);
    const [chosen, setChosen] = useState<string[]>([]);
    const orderOf = (i: Item) => (i.kind === "erp" ? orders.get(i.event.id) : undefined);
    const chosenOrders = new Set(items.filter((i) => chosen.includes(i.key)).map(orderOf));
    const order = chosenOrders.size === 1 ? [...chosenOrders][0] : undefined;
    const marked = new Set(order ? items.filter((i) => orderOf(i) === order).map((i) => i.key) : []);

    const entries = new Map(data.years.map((y) => [y.year, y]));
    const thisYear = new Date().getFullYear();
    const undated = ofYear(data, "");
    const hasUndated = undated.events.length + undated.documents.length > 0;
    const toggle = (year: number) =>
        setToggled((old) => {
            const next = new Set(old);
            if (!next.delete(year)) next.add(year);
            return next;
        });
    // Scrolls to an item's card, its year opened first when it was closed.
    const show = (item: Item) => {
        const year = Number(item.date?.slice(0, 4));
        if (toggled.has(year)) toggle(year);
        requestAnimationFrame(() =>
            document.getElementById(item.key)?.scrollIntoView({
                block: "center",
                behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
            }),
        );
    };
    if (data.years.length === 0 && !hasUndated) return <p className="text-sm text-muted-foreground">{t("entity.noTimelineItems")}</p>;

    return (
        <div className="flex flex-col gap-4">
            <Track items={items} orders={orders} firstYear={firstYear} chosen={chosen} order={order} onChoose={setChosen} onShow={show} />
            <div className="grid grid-cols-[minmax(0,1fr)_72px_minmax(0,1fr)] text-sm font-semibold">
                <h3 className="text-right">{t("timeline.erp")}</h3>
                <span />
                <h3>{t("entity.filterDocs")}</h3>
            </div>
            <div className="flex flex-col gap-2">
                {yearSpan([...entries.keys()], thisYear).map((year) => {
                    const recent = year >= firstYear;
                    const entry = entries.get(year);
                    const open = recent !== toggled.has(year);
                    return (
                        <section key={year} aria-label={String(year)}>
                            <YearBand year={year} entry={entry} open={open} onToggle={() => toggle(year)} />
                            {open &&
                                (recent ? (
                                    <Lanes data={ofYear(data, String(year))} entry={entry} chosen={chosen} marked={marked} />
                                ) : (
                                    <EarlierYear year={year} kb={kb} entity={data.entity} includeMentions={includeMentions} />
                                ))}
                        </section>
                    );
                })}
                {hasUndated && <Lanes data={undated} chosen={chosen} marked={marked} />}
            </div>
        </div>
    );
}

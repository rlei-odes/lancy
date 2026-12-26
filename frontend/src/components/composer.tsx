"use client";

import { KeyboardEvent, ReactNode, Ref, useCallback, useRef, useState } from "react";
import { ArrowUp, Database, FileText, PenLine, SlidersHorizontal, Square } from "lucide-react";
import { Facet, Filters, Kb, ScopeSize } from "@/lib/api";
import { fileName } from "@/lib/sources";
import { useDismiss } from "@/lib/use-dismiss";
import { useI18n } from "@/lib/i18n";
import { FilterButton } from "@/components/filter-bar";
import { Select } from "@/components/select";
import { cn } from "@/lib/cn";
import { startFilters } from "@/lib/default-filters";

/** `documents`: a document scope (every answer from these documents alone), in place of `filters`; `thinking`: a
 *  thinking level chosen for the answers (null: the deployment's default). */
export type Options = {
    kb: string;
    agent: boolean;
    includeSuperseded: boolean;
    filters: Filters;
    documents: string[];
    thinking: string | null;
};

/** The chat's document scope, fixed: how many documents, listed on a click. */
function ScopeChip({ documents }: { documents: string[] }) {
    const { t } = useI18n();
    const root = useRef<HTMLDivElement>(null);
    const [open, setOpen] = useState(false);
    const close = useCallback(() => setOpen(false), []);
    useDismiss(root, open, close);
    return (
        <div ref={root} className="relative">
            <button
                type="button"
                onClick={() => setOpen((o) => !o)}
                aria-expanded={open}
                title={t("scope.chipHint")}
                className="flex h-8 items-center gap-1.5 rounded-lg border border-primary bg-primary/10 px-2.5 text-[13px] text-primary"
            >
                <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden />
                {documents.length === 1 ? t("scope.chipOne") : t("scope.chip", { count: documents.length })}
            </button>
            {open && (
                <div className="absolute bottom-full left-0 z-30 mb-1 flex w-80 flex-col gap-1 rounded-lg border border-border bg-card p-3 text-sm shadow-lg">
                    <p className="pb-1 text-[12px] text-muted-foreground">{t("scope.chipHint")}</p>
                    {documents.map((doc) => (
                        <span key={doc} className="flex items-start gap-2 break-all text-[13px]">
                            <FileText className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                            {fileName(doc)}
                        </span>
                    ))}
                </div>
            )}
        </div>
    );
}

/** A switch: a track with a knob that slides across. */
function Switch({ on, disabled, onChange, label }: { on: boolean; disabled?: boolean; onChange: (on: boolean) => void; label: string }) {
    return (
        <button
            type="button"
            role="switch"
            aria-checked={on}
            aria-label={label}
            disabled={disabled}
            onClick={() => onChange(!on)}
            className={cn(
                "relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200 motion-reduce:transition-none disabled:opacity-50",
                on ? "bg-primary" : "bg-muted-foreground/35",
            )}
        >
            <span
                className={cn(
                    "absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-card shadow-sm transition-transform duration-200 motion-reduce:transition-none",
                    on && "translate-x-4",
                )}
            />
        </button>
    );
}

/** One option of the menu: its name, what it does, and its control. */
function OptionRow({ label, hint, children }: { label: string; hint: string; children: ReactNode }) {
    return (
        <div className="flex items-start gap-3">
            <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="text-[13px] font-medium">{label}</span>
                <span className="text-[12px] leading-snug text-muted-foreground">{hint}</span>
            </div>
            <div className="pt-0.5">{children}</div>
        </div>
    );
}

/** The answer's options behind one button: searching further (the agent), superseded versions, the thinking level.
 *  `agent`: shown as chosen, fixed on (a follow-up always searches further) or fixed off (a scope read in full). */
function OptionsMenu({
    options,
    onOptions,
    agent,
    thinkingLevels,
    thinkingDefault,
}: {
    options: Options;
    onOptions: (o: Options) => void;
    agent: "choose" | "on" | "off";
    thinkingLevels: string[];
    thinkingDefault: string | null;
}) {
    const { t } = useI18n();
    const root = useRef<HTMLDivElement>(null);
    const [open, setOpen] = useState(false);
    const [up, setUp] = useState(true);
    const close = useCallback(() => setOpen(false), []);
    useDismiss(root, open, close);
    const thinking = options.thinking ?? thinkingDefault;
    // Options set away from their defaults, counted on the button.
    const changed =
        Number(agent === "choose" && !options.agent) +
        Number(options.includeSuperseded) +
        Number(!!options.thinking && options.thinking !== thinkingDefault);
    const toggle = () => {
        const rect = root.current?.getBoundingClientRect();
        if (rect) setUp(rect.top > window.innerHeight - rect.bottom);
        setOpen((o) => !o);
    };
    const level = (name: string) =>
        ({ off: t("options.thinkingOff"), low: t("options.thinkingLow"), high: t("options.thinkingHigh") })[name] ?? name;
    return (
        <div ref={root} className="relative">
            <button
                type="button"
                onClick={toggle}
                aria-expanded={open}
                aria-haspopup="dialog"
                className={cn(
                    "flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[13px]",
                    changed ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted",
                )}
            >
                <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" aria-hidden />
                {t("options.title")}
                {changed > 0 && (
                    <span className="rounded-full bg-primary px-1.5 text-[11px] font-medium leading-4 text-primary-foreground">
                        {changed}
                    </span>
                )}
            </button>
            {open && (
                <div
                    role="dialog"
                    aria-label={t("options.title")}
                    className={cn(
                        "absolute left-0 z-30 flex w-80 flex-col gap-4 rounded-lg border border-border bg-card p-4 shadow-lg",
                        up ? "bottom-full mb-1" : "top-full mt-1",
                    )}
                >
                    <OptionRow
                        label={t("chat.agent")}
                        hint={agent === "on" ? t("options.agentFollowUp") : agent === "off" ? t("options.agentFull") : t("chat.agentHint")}
                    >
                        <Switch
                            label={t("chat.agent")}
                            on={agent === "choose" ? options.agent : agent === "on"}
                            disabled={agent !== "choose"}
                            onChange={(on) => onOptions({ ...options, agent: on })}
                        />
                    </OptionRow>
                    <OptionRow label={t("chat.superseded")} hint={t("chat.supersededHint")}>
                        <Switch
                            label={t("chat.superseded")}
                            on={options.includeSuperseded}
                            onChange={(on) => onOptions({ ...options, includeSuperseded: on })}
                        />
                    </OptionRow>
                    {thinkingLevels.length > 0 && (
                        <div className="flex flex-col gap-2">
                            <div className="flex flex-col gap-0.5">
                                <span className="text-[13px] font-medium">{t("options.thinking")}</span>
                                <span className="text-[12px] leading-snug text-muted-foreground">{t("options.thinkingHint")}</span>
                            </div>
                            <div
                                role="radiogroup"
                                aria-label={t("options.thinking")}
                                className="flex gap-1 rounded-lg bg-muted p-1 text-[13px]"
                            >
                                {thinkingLevels.map((name) => (
                                    <button
                                        key={name}
                                        type="button"
                                        role="radio"
                                        aria-checked={thinking === name}
                                        onClick={() => onOptions({ ...options, thinking: name === thinkingDefault ? null : name })}
                                        className={cn(
                                            "flex-1 rounded-md px-2 py-1 transition-colors",
                                            thinking === name
                                                ? "bg-card font-medium shadow-sm"
                                                : "text-muted-foreground hover:text-foreground",
                                        )}
                                    >
                                        {level(name)}
                                    </button>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

/** The question box: KB picker and the KB's filters behind one button (both fixed once the chat has a question; a
 *  document scope in place of the filters), the answer's options behind another (searching further, superseded
 *  versions, the thinking level), send; while an answer is written (`onStop` set), stop in place of send. */
export function Composer({
    kbs,
    facets,
    facetsLoaded,
    options,
    onOptions,
    kbLocked,
    followUp,
    busy,
    stopping,
    onSend,
    onStop,
    inputRef,
    scope,
    thinkingLevels,
    thinkingDefault,
    openNext,
    onOpenNext,
}: {
    kbs: Kb[];
    facets: Facet[];
    facetsLoaded: boolean;
    options: Options;
    onOptions: (o: Options) => void;
    kbLocked: boolean;
    followUp: boolean;
    busy: boolean;
    stopping: boolean;
    onSend: (question: string) => void;
    onStop: (() => void) | null;
    // The question box, for the chat to focus.
    inputRef?: Ref<HTMLTextAreaElement>;
    // A document scope's estimated size: whether it will be read in full.
    scope?: ScopeSize | null;
    // The thinking levels the model offers (none: no choice), and the default.
    thinkingLevels: string[];
    thinkingDefault: string | null;
    // The next question as an open follow-up: offered from the second question on.
    openNext: boolean;
    onOpenNext: (on: boolean) => void;
}) {
    const { t } = useI18n();
    const [text, setText] = useState("");
    const canSend = !busy && text.trim().length > 0 && !!options.kb;

    const send = () => {
        if (!canSend) return;
        onSend(text.trim());
        setText("");
    };

    const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            send();
        }
    };

    return (
        <div className="px-6 pb-5">
            <div className="mx-auto flex max-w-[760px] flex-col gap-2 rounded-2xl border border-border bg-card px-4 py-3 shadow-sm focus-within:border-primary">
                <textarea
                    ref={inputRef}
                    rows={2}
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    onKeyDown={onKey}
                    placeholder={t("chat.placeholder")}
                    className="max-h-48 min-h-12 resize-none bg-transparent outline-none"
                />
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex h-8 items-center rounded-lg border border-border px-2 text-[13px]" title={t("chat.kb")}>
                        <Select
                            bare
                            className="h-full"
                            value={options.kb}
                            disabled={kbLocked}
                            onChange={(kb) => onOptions({ ...options, kb, filters: startFilters(kbs, kb) })}
                            options={kbs.map((kb) => ({ value: kb.name, label: kb.title }))}
                            label={t("chat.kb")}
                            icon={<Database className="h-4 w-4 shrink-0 text-muted-foreground" />}
                        />
                    </div>
                    {options.documents.length > 0 ? (
                        <ScopeChip documents={options.documents} />
                    ) : (
                        <FilterButton
                            facets={facets}
                            loaded={facetsLoaded}
                            value={options.filters}
                            onChange={(filters) => onOptions({ ...options, filters })}
                            locked={kbLocked}
                        />
                    )}
                    <OptionsMenu
                        options={options}
                        onOptions={onOptions}
                        // A follow-up always searches further; a scope read in full has everything before it.
                        agent={followUp ? "on" : options.documents.length > 0 && scope?.fits ? "off" : "choose"}
                        thinkingLevels={thinkingLevels}
                        thinkingDefault={thinkingDefault}
                    />
                    {followUp && (
                        <button
                            type="button"
                            role="switch"
                            aria-checked={openNext}
                            title={t("open.hint")}
                            onClick={() => onOpenNext(!openNext)}
                            className={cn(
                                "flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] transition-colors",
                                openNext
                                    ? "border-primary bg-primary/10 text-primary"
                                    : "border-border text-muted-foreground hover:bg-muted",
                            )}
                        >
                            <PenLine className="h-3.5 w-3.5 shrink-0" aria-hidden />
                            {t("open.title")}
                        </button>
                    )}
                    {onStop ? (
                        <button
                            type="button"
                            onClick={onStop}
                            disabled={stopping}
                            aria-label={t("chat.stop")}
                            title={t("chat.stop")}
                            className="ml-auto flex h-9 w-9 items-center justify-center rounded-full bg-foreground text-background hover:bg-foreground/85 disabled:opacity-40"
                        >
                            <Square className="h-3.5 w-3.5 fill-current" />
                        </button>
                    ) : (
                        <button
                            type="button"
                            onClick={send}
                            disabled={!canSend}
                            aria-label={t("chat.send")}
                            className="ml-auto flex h-9 w-9 items-center justify-center rounded-full bg-primary text-primary-foreground disabled:opacity-40"
                        >
                            <ArrowUp className="h-5 w-5" />
                        </button>
                    )}
                </div>
            </div>
            {options.documents.length > 0 && scope && (
                <p className={cn("mx-auto mt-1.5 max-w-[760px] px-1 text-[12px]", scope.fits ? "text-muted-foreground" : "text-warning")}>
                    {scope.fits
                        ? t("scope.willRead", { tokens: Math.max(1, Math.round(scope.tokens / 1000)) })
                        : t("scope.tooLong", { tokens: Math.round(scope.tokens / 1000), budget: Math.round(scope.budget / 1000) })}
                </p>
            )}
        </div>
    );
}

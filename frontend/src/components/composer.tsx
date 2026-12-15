"use client";

import { KeyboardEvent, Ref, useCallback, useRef, useState } from "react";
import { ArrowUp, Database, FileText, Square } from "lucide-react";
import { Facet, Filters, Kb, ScopeSize } from "@/lib/api";
import { fileName } from "@/lib/sources";
import { useDismiss } from "@/lib/use-dismiss";
import { useI18n } from "@/lib/i18n";
import { FilterButton } from "@/components/filter-bar";
import { Select } from "@/components/select";
import { cn } from "@/lib/cn";

/** `documents`: a document scope (every answer from these documents alone), in place of `filters`. */
export type Options = { kb: string; agent: boolean; includeSuperseded: boolean; filters: Filters; documents: string[] };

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

function Toggle({ on, onChange, label, hint }: { on: boolean; onChange: (on: boolean) => void; label: string; hint: string }) {
    return (
        <button
            type="button"
            role="switch"
            aria-checked={on}
            title={hint}
            onClick={() => onChange(!on)}
            className={cn(
                "flex h-8 items-center gap-2 rounded-lg border px-2.5 text-[13px]",
                on ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:bg-muted",
            )}
        >
            <span className={cn("h-2 w-2 rounded-full", on ? "bg-primary" : "bg-muted-foreground/50")} />
            {label}
        </button>
    );
}

/** The question box: KB picker and the KB's filters behind one button (both fixed once the chat has a question), the agent
 *  option (first questions only: a follow-up always goes through the agent loop), the superseded option, send; while an
 *  answer is written (`onStop` set), stop in place of send. */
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
                            onChange={(kb) => onOptions({ ...options, kb, filters: {} })}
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
                    {/* A scope read in full has everything before it: nothing for the agent to search. */}
                    {!followUp && !(options.documents.length > 0 && scope?.fits) && (
                        <Toggle
                            on={options.agent}
                            onChange={(agent) => onOptions({ ...options, agent })}
                            label={t("chat.agent")}
                            hint={t("chat.agentHint")}
                        />
                    )}
                    <Toggle
                        on={options.includeSuperseded}
                        onChange={(includeSuperseded) => onOptions({ ...options, includeSuperseded })}
                        label={t("chat.superseded")}
                        hint={t("chat.supersededHint")}
                    />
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

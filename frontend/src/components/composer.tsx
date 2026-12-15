"use client";

import { KeyboardEvent, Ref, useState } from "react";
import { ArrowUp, Database, Square } from "lucide-react";
import { Facet, Filters, Kb } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { FilterButton } from "@/components/filter-bar";
import { Select } from "@/components/select";
import { cn } from "@/lib/cn";

export type Options = { kb: string; agent: boolean; includeSuperseded: boolean; filters: Filters };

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
                    <FilterButton
                        facets={facets}
                        loaded={facetsLoaded}
                        value={options.filters}
                        onChange={(filters) => onOptions({ ...options, filters })}
                        locked={kbLocked}
                    />
                    {!followUp && (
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
        </div>
    );
}

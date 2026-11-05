"use client";

import { KeyboardEvent, useState } from "react";
import { ArrowUp, Database } from "lucide-react";
import { Kb } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

export type Options = { kb: string; agent: boolean; includeSuperseded: boolean };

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

/** The question box: KB picker (fixed once the chat has a question), the agent option (first questions only:
 *  a follow-up always goes through the agent loop), the superseded option, send. */
export function Composer({
    kbs,
    options,
    onOptions,
    kbLocked,
    followUp,
    busy,
    onSend,
}: {
    kbs: Kb[];
    options: Options;
    onOptions: (o: Options) => void;
    kbLocked: boolean;
    followUp: boolean;
    busy: boolean;
    onSend: (question: string) => void;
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
                    rows={2}
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    onKeyDown={onKey}
                    placeholder={t("chat.placeholder")}
                    className="max-h-48 min-h-12 resize-none bg-transparent outline-none"
                />
                <div className="flex flex-wrap items-center gap-2">
                    <label className="flex h-8 items-center gap-1.5 rounded-lg border border-border px-2 text-[13px]" title={t("chat.kb")}>
                        <Database className="h-4 w-4 text-muted-foreground" />
                        <select
                            value={options.kb}
                            disabled={kbLocked}
                            onChange={(e) => onOptions({ ...options, kb: e.target.value })}
                            className="bg-transparent outline-none disabled:opacity-70"
                            aria-label={t("chat.kb")}
                        >
                            {kbs.map((kb) => (
                                <option key={kb.name} value={kb.name}>
                                    {kb.title}
                                </option>
                            ))}
                        </select>
                    </label>
                    {!followUp && (
                        <Toggle on={options.agent} onChange={(agent) => onOptions({ ...options, agent })} label={t("chat.agent")} hint={t("chat.agentHint")} />
                    )}
                    <Toggle
                        on={options.includeSuperseded}
                        onChange={(includeSuperseded) => onOptions({ ...options, includeSuperseded })}
                        label={t("chat.superseded")}
                        hint={t("chat.supersededHint")}
                    />
                    <button
                        type="button"
                        onClick={send}
                        disabled={!canSend}
                        aria-label={t("chat.send")}
                        className="ml-auto flex h-9 w-9 items-center justify-center rounded-full bg-primary text-primary-foreground disabled:opacity-40"
                    >
                        <ArrowUp className="h-5 w-5" />
                    </button>
                </div>
            </div>
        </div>
    );
}

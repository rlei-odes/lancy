"use client";

import { KeyboardEvent, useState } from "react";
import { X } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

export type Option = { value: string; label?: string };

const MAX_SHOWN = 8;

/** Chosen values as chips, with type-ahead over `options` (arrow keys,
 *  Enter, Backspace to remove the last chip). With `allowCustom`, a value not
 *  among the options can be typed in whole; `normalize` shapes what is
 *  added. */
export function MultiSelect({
    value,
    onChange,
    options,
    label,
    placeholder,
    hint,
    allowCustom = false,
    normalize = (v) => v.trim(),
    mono = false,
}: {
    value: string[];
    onChange: (values: string[]) => void;
    options: Option[];
    label: string;
    placeholder: string;
    hint?: string;
    allowCustom?: boolean;
    normalize?: (v: string) => string;
    mono?: boolean;
}) {
    const { t } = useI18n();
    const [text, setText] = useState("");
    const [open, setOpen] = useState(false);
    const [active, setActive] = useState(0);

    const query = text.trim().toLowerCase();
    const chosen = new Set(value);
    const labelOf = new Map(options.map((o) => [o.value, o.label]));
    const matches = options
        .filter((o) => !chosen.has(o.value) && `${o.value} ${o.label ?? ""}`.toLowerCase().includes(query))
        .slice(0, MAX_SHOWN);

    const add = (raw: string) => {
        const v = normalize(raw);
        if (v && !chosen.has(v) && (allowCustom || labelOf.has(v))) onChange([...value, v]);
        setText("");
        setActive(0);
    };

    const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
        if (e.key === "ArrowDown") {
            e.preventDefault();
            setOpen(true);
            setActive((a) => Math.min(a + 1, matches.length - 1));
        } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(a - 1, 0));
        } else if (e.key === "Enter") {
            e.preventDefault();
            add(open && matches[active] ? matches[active].value : text);
        } else if (e.key === "Escape") {
            setOpen(false);
        } else if (e.key === "Backspace" && !text && value.length) {
            onChange(value.slice(0, -1));
        }
    };

    const font = mono ? "font-mono text-[13px]" : "text-sm";
    return (
        <div className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{label}</span>
            <div className="relative">
                <div className="flex min-h-10 flex-wrap items-center gap-1.5 rounded-lg border border-border bg-background px-2 py-1.5 focus-within:border-primary">
                    {value.map((v) => (
                        <span
                            key={v}
                            className={cn(
                                "flex max-w-full items-center gap-1 rounded-md bg-primary/10 py-0.5 pl-2 pr-1 text-primary",
                                mono ? "font-mono text-[12px]" : "text-[13px]",
                            )}
                        >
                            <span className="truncate">{labelOf.get(v) ?? v}</span>
                            <button
                                type="button"
                                aria-label={t("admin.remove", { item: labelOf.get(v) ?? v })}
                                onClick={() => onChange(value.filter((x) => x !== v))}
                                className="rounded p-0.5 hover:bg-primary/20"
                            >
                                <X className="h-3 w-3" />
                            </button>
                        </span>
                    ))}
                    <input
                        value={text}
                        onChange={(e) => {
                            setText(e.target.value);
                            setOpen(true);
                            setActive(0);
                        }}
                        onFocus={() => setOpen(true)}
                        onBlur={() => setTimeout(() => setOpen(false), 150)}
                        onKeyDown={onKey}
                        placeholder={value.length ? "" : placeholder}
                        aria-label={label}
                        role="combobox"
                        aria-expanded={open && matches.length > 0}
                        className={cn("min-w-48 flex-1 bg-transparent py-0.5 outline-none", font)}
                    />
                </div>
                {open && matches.length > 0 && (
                    <ul
                        role="listbox"
                        className="absolute left-0 right-0 top-full z-10 mt-1 max-h-64 overflow-y-auto rounded-lg border border-border bg-card p-1 shadow-lg"
                    >
                        {matches.map((o, i) => (
                            <li key={o.value} role="option" aria-selected={i === active}>
                                <button
                                    type="button"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => add(o.value)}
                                    className={cn(
                                        "flex w-full items-baseline gap-2 truncate rounded-md px-2 py-1.5 text-left",
                                        i === active ? "bg-muted" : "hover:bg-muted",
                                    )}
                                >
                                    <span className={font}>{o.label ?? o.value}</span>
                                    {o.label && <span className="truncate font-mono text-[12px] text-muted-foreground">{o.value}</span>}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </div>
            {hint && <span className="text-[12px] text-muted-foreground">{hint}</span>}
        </div>
    );
}

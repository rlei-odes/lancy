"use client";

import { KeyboardEvent, ReactNode, useCallback, useId, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import { cn } from "@/lib/cn";
import { useDismiss } from "@/lib/use-dismiss";

export type SelectOption = { value: string; label: string };

/** Height of the list at most; it opens upward when there is less room than this below. */
const LIST_HEIGHT = 288;

/** A dropdown in Lancy's own look (the browser's select differs per browser and in dark mode):
 *  a button showing the choice, a list below or above it; arrow keys, Enter, Escape, Home and End, typed letters. */
export function Select({
    value,
    onChange,
    options,
    label,
    icon,
    disabled = false,
    bare = false,
    className,
}: {
    value: string;
    onChange: (value: string) => void;
    options: SelectOption[];
    /** The accessible name; not shown. */
    label: string;
    icon?: ReactNode;
    disabled?: boolean;
    /** Without its own border, inside a bordered control. */
    bare?: boolean;
    className?: string;
}) {
    const root = useRef<HTMLDivElement>(null);
    const list = useId();
    const [open, setOpen] = useState(false);
    const [up, setUp] = useState(false);
    const [active, setActive] = useState(0);
    // Typed letters jump to the first option starting with them, as in the browser's select.
    const typed = useRef({ text: "", at: 0 });
    const close = useCallback(() => setOpen(false), []);
    useDismiss(root, open, close);

    const current = options.find((o) => o.value === value);

    const show = () => {
        if (disabled) return;
        const rect = root.current?.getBoundingClientRect();
        setUp(!!rect && window.innerHeight - rect.bottom < LIST_HEIGHT && rect.top > window.innerHeight - rect.bottom);
        setActive(
            Math.max(
                0,
                options.findIndex((o) => o.value === value),
            ),
        );
        setOpen(true);
    };
    const choose = (i: number) => {
        setOpen(false);
        if (options[i] && options[i].value !== value) onChange(options[i].value);
    };

    const onKey = (e: KeyboardEvent<HTMLButtonElement>) => {
        if (e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey) {
            const now = Date.now();
            typed.current = { text: (now - typed.current.at < 700 ? typed.current.text : "") + e.key.toLowerCase(), at: now };
            const i = options.findIndex((o) => o.label.toLowerCase().startsWith(typed.current.text));
            if (i >= 0) {
                if (!open) show();
                setActive(i);
            }
            return;
        }
        if (!open) {
            if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
                e.preventDefault();
                show();
            }
            return;
        }
        const step: Record<string, number> = { ArrowDown: 1, ArrowUp: -1 };
        if (e.key in step) {
            e.preventDefault();
            setActive((a) => Math.min(options.length - 1, Math.max(0, a + step[e.key])));
        } else if (e.key === "Home" || e.key === "End") {
            e.preventDefault();
            setActive(e.key === "Home" ? 0 : options.length - 1);
        } else if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            choose(active);
        } else if (e.key === "Tab") {
            setOpen(false);
        }
    };

    return (
        <div ref={root} className={cn("relative", className)}>
            <button
                type="button"
                disabled={disabled}
                onClick={() => (open ? setOpen(false) : show())}
                onKeyDown={onKey}
                aria-label={label}
                aria-haspopup="listbox"
                aria-expanded={open}
                aria-controls={open ? list : undefined}
                className={cn(
                    "flex w-full min-w-0 items-center gap-1.5 text-left text-sm outline-none disabled:opacity-60",
                    bare
                        ? "h-full rounded bg-transparent"
                        : "h-[34px] rounded-lg border border-border bg-card px-2.5 hover:bg-muted focus-visible:border-primary",
                )}
            >
                {icon}
                <span className="min-w-0 flex-1 truncate">{current?.label ?? ""}</span>
                {!disabled && (
                    <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
                )}
            </button>
            {open && (
                <ul
                    id={list}
                    role="listbox"
                    aria-label={label}
                    className={cn(
                        "absolute left-0 z-30 max-h-72 min-w-full overflow-y-auto rounded-lg border border-border bg-card p-1 shadow-lg",
                        up ? "bottom-full mb-1" : "top-full mt-1",
                    )}
                >
                    {options.map((o, i) => (
                        <li
                            key={o.value}
                            role="option"
                            aria-selected={o.value === value}
                            onPointerDown={(e) => e.preventDefault()}
                            onPointerEnter={() => setActive(i)}
                            onClick={() => choose(i)}
                            ref={(el) => {
                                if (el && i === active) el.scrollIntoView({ block: "nearest" });
                            }}
                            className={cn(
                                "flex cursor-pointer items-center gap-2 whitespace-nowrap rounded-md px-2 py-1.5 text-sm",
                                i === active && "bg-muted",
                                o.value === value && "font-medium",
                            )}
                        >
                            <span className="flex-1">{o.label}</span>
                            <Check className={cn("h-3.5 w-3.5 text-primary", o.value !== value && "invisible")} />
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

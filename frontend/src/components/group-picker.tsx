"use client";

import { KeyboardEvent, useEffect, useState } from "react";
import { X } from "lucide-react";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

let cache: Promise<{ groups: string[]; directory: string }> | null = null;

/** The groups to choose from (lancy.api admin_groups), loaded once per page. */
function useGroups(): { groups: string[]; directory: string | null } {
    const [state, setState] = useState<{ groups: string[]; directory: string | null }>({ groups: [], directory: null });
    useEffect(() => {
        cache ??= api.adminGroups();
        cache.then(setState).catch((e) => {
            cache = null;
            setState({ groups: [], directory: e instanceof Error ? e.message : String(e) });
        });
    }, []);
    return state;
}

const MAX_SHOWN = 8;

/** Groups as chips, with type-ahead over the known groups; a group not in
 *  the list can be typed in whole. Groups compare in lower case, as the
 *  backend stores them. */
export function GroupPicker({ value, onChange, label }: { value: string[]; onChange: (groups: string[]) => void; label: string }) {
    const { t } = useI18n();
    const { groups, directory } = useGroups();
    const [text, setText] = useState("");
    const [open, setOpen] = useState(false);
    const [active, setActive] = useState(0);

    const query = text.trim().toLowerCase();
    const chosen = new Set(value);
    const matches = groups.filter((g) => !chosen.has(g) && g.includes(query)).slice(0, MAX_SHOWN);

    const add = (group: string) => {
        const g = group.trim().toLowerCase();
        if (g && !chosen.has(g)) onChange([...value, g]);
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
            add(open && matches[active] ? matches[active] : text);
        } else if (e.key === "Escape") {
            setOpen(false);
        } else if (e.key === "Backspace" && !text && value.length) {
            onChange(value.slice(0, -1));
        }
    };

    return (
        <div className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{label}</span>
            <div className="relative">
                <div className="flex min-h-10 flex-wrap items-center gap-1.5 rounded-lg border border-border bg-background px-2 py-1.5 focus-within:border-primary">
                    {value.map((g) => (
                        <span
                            key={g}
                            className="flex max-w-full items-center gap-1 rounded-md bg-primary/10 py-0.5 pl-2 pr-1 font-mono text-[12px] text-primary"
                        >
                            <span className="truncate">{g}</span>
                            <button
                                type="button"
                                aria-label={t("admin.removeGroup", { group: g })}
                                onClick={() => onChange(value.filter((x) => x !== g))}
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
                        placeholder={value.length ? "" : t("admin.groupSearch")}
                        aria-label={label}
                        role="combobox"
                        aria-expanded={open && matches.length > 0}
                        className="min-w-48 flex-1 bg-transparent py-0.5 font-mono text-[13px] outline-none"
                    />
                </div>
                {open && matches.length > 0 && (
                    <ul
                        role="listbox"
                        className="absolute left-0 right-0 top-full z-10 mt-1 max-h-64 overflow-y-auto rounded-lg border border-border bg-card p-1 shadow-lg"
                    >
                        {matches.map((g, i) => (
                            <li key={g} role="option" aria-selected={i === active}>
                                <button
                                    type="button"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => add(g)}
                                    className={cn(
                                        "w-full truncate rounded-md px-2 py-1.5 text-left font-mono text-[13px]",
                                        i === active ? "bg-muted" : "hover:bg-muted",
                                    )}
                                >
                                    {g}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </div>
            <span className="text-[12px] text-muted-foreground">{directory === "read" ? t("admin.groupsFromDirectory") : t("admin.groupsKnown")}</span>
        </div>
    );
}

"use client";

import { useCallback, useRef, useState } from "react";
import Link from "next/link";
import { Languages, ListChecks, LogOut, MessageSquare, Monitor, Moon, Search, Settings, Sun } from "lucide-react";
import { Me } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Theme, useTheme } from "@/lib/theme";
import { useDismiss } from "@/lib/use-dismiss";

const item = "flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm hover:bg-muted";

const THEMES = [
    { theme: "system", icon: Monitor, key: "menu.themeSystem" },
    { theme: "light", icon: Sun, key: "menu.themeLight" },
    { theme: "dark", icon: Moon, key: "menu.themeDark" },
] as const satisfies readonly { theme: Theme; icon: unknown; key: string }[];

/** The user's name at the bottom of the sidebar; opens the theme, language, administration (admins) and log out. */
export function UserMenu({ me, onLogout, here }: { me: Me; onLogout: () => void; here: "chat" | "admin" | "explore" | "batch" }) {
    const { t, lang, setLang } = useI18n();
    const [open, setOpen] = useState(false);
    const root = useRef<HTMLDivElement>(null);
    useDismiss(
        root,
        open,
        useCallback(() => setOpen(false), []),
    );
    const [theme, setTheme] = useTheme();
    const initials = me.display_name
        .split(/\s+/)
        .map((w) => w[0])
        .join("")
        .slice(0, 2)
        .toUpperCase();

    return (
        <div ref={root} className="relative">
            {open && (
                <div className="absolute bottom-full left-0 right-0 mb-2 flex flex-col rounded-lg border border-border bg-card p-1 shadow-lg">
                    <div role="radiogroup" aria-label={t("menu.theme")} className="m-1 flex gap-1 rounded-md bg-muted p-1">
                        {THEMES.map(({ theme: value, icon: Icon, key }) => (
                            <button
                                key={value}
                                type="button"
                                role="radio"
                                aria-checked={theme === value}
                                title={t(key)}
                                onClick={() => setTheme(value)}
                                className={cn(
                                    "flex min-w-0 flex-1 items-center justify-center gap-1 rounded px-1 py-1 text-[12px]",
                                    theme === value ? "bg-card font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                <Icon className="h-3.5 w-3.5" />
                                {t(key)}
                            </button>
                        ))}
                    </div>
                    <button type="button" className={item} onClick={() => setLang(lang === "en" ? "de" : "en")}>
                        <Languages className="h-4 w-4" />
                        {t("menu.language")}
                    </button>
                    {/* The same places from every page, the current one left out. */}
                    {here !== "chat" && (
                        <Link href="/" className={item}>
                            <MessageSquare className="h-4 w-4" />
                            {t("menu.chat")}
                        </Link>
                    )}
                    {here !== "explore" && (
                        <Link href="/explore" className={item}>
                            <Search className="h-4 w-4" />
                            {t("menu.explore")}
                        </Link>
                    )}
                    {here !== "batch" && (
                        <Link href="/batch" className={item}>
                            <ListChecks className="h-4 w-4" />
                            {t("menu.batch")}
                        </Link>
                    )}
                    {here !== "admin" && me.is_admin && (
                        <Link href="/admin" className={item}>
                            <Settings className="h-4 w-4" />
                            {t("menu.admin")}
                        </Link>
                    )}
                    <button type="button" className={item} onClick={onLogout}>
                        <LogOut className="h-4 w-4" />
                        {t("menu.logout")}
                    </button>
                </div>
            )}
            <button type="button" onClick={() => setOpen((v) => !v)} className="flex w-full items-center gap-3 rounded-lg px-2 py-2 hover:bg-muted">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-muted text-xs font-semibold">{initials}</span>
                <span className="min-w-0 flex-1 truncate text-left text-sm font-medium">{me.display_name}</span>
            </button>
        </div>
    );
}

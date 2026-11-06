"use client";

import { useState } from "react";
import Link from "next/link";
import { Languages, LogOut, MessageSquare, Search, Settings } from "lucide-react";
import { Me } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const item = "flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm hover:bg-muted";

/** The user's name at the bottom of the sidebar; opens language, administration (admins) and log out. */
export function UserMenu({ me, onLogout, here }: { me: Me; onLogout: () => void; here: "chat" | "admin" | "explore" }) {
    const { t, lang, setLang } = useI18n();
    const [open, setOpen] = useState(false);
    const initials = me.display_name
        .split(/\s+/)
        .map((w) => w[0])
        .join("")
        .slice(0, 2)
        .toUpperCase();

    return (
        <div className="relative">
            {open && (
                <div className="absolute bottom-full left-0 right-0 mb-2 flex flex-col rounded-lg border border-border bg-card p-1 shadow-lg">
                    <button type="button" className={item} onClick={() => setLang(lang === "en" ? "de" : "en")}>
                        <Languages className="h-4 w-4" />
                        {t("menu.language")}
                    </button>
                    {here !== "explore" && (
                        <Link href="/explore" className={item}>
                            <Search className="h-4 w-4" />
                            {t("menu.explore")}
                        </Link>
                    )}
                    {here !== "chat" ? (
                        <Link href="/" className={item}>
                            <MessageSquare className="h-4 w-4" />
                            {t("menu.chat")}
                        </Link>
                    ) : (
                        me.is_admin && (
                            <Link href="/admin" className={item}>
                                <Settings className="h-4 w-4" />
                                {t("menu.admin")}
                            </Link>
                        )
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

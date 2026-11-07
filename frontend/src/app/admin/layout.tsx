"use client";

import { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Archive, ArrowLeft, BarChart3, Database, FileText, KeyRound, KeySquare, ScrollText, SlidersHorizontal, Users } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { UserMenu } from "@/components/user-menu";

const pages = [
    { href: "/admin", key: "admin.kbs", icon: Database },
    { href: "/admin/documents", key: "documents.title", icon: FileText },
    { href: "/admin/accounts", key: "admin.accounts", icon: Users },
    { href: "/admin/tokens", key: "tokens.title", icon: KeySquare },
    { href: "/admin/stats", key: "stats.title", icon: BarChart3 },
    { href: "/admin/general", key: "general.title", icon: SlidersHorizontal },
    { href: "/admin/log", key: "admin.log", icon: ScrollText },
    { href: "/admin/retention", key: "retention.title", icon: Archive },
    { href: "/admin/directory", key: "admin.directory", icon: KeyRound },
] as const;

/** The admin area: its pages on the left, admins only. */
export default function AdminLayout({ children }: { children: ReactNode }) {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const pathname = usePathname();
    if (!me) return null;

    return (
        <main className="flex h-dvh w-full overflow-hidden text-base">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("admin.title")}</span>
                </div>
                <Link
                    href="/"
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted"
                >
                    <ArrowLeft className="h-4 w-4" />
                    {t("admin.backToChat")}
                </Link>
                <div className="flex flex-1 flex-col gap-0.5">
                    {me.is_admin &&
                        pages.map(({ href, key, icon: Icon }) => (
                            <Link
                                key={href}
                                href={href}
                                aria-current={pathname === href ? "page" : undefined}
                                className={cn(
                                    "flex items-center gap-2 rounded-lg px-2.5 py-2 text-sm hover:bg-muted",
                                    pathname === href && "bg-muted font-medium",
                                )}
                            >
                                <Icon className="h-4 w-4 text-muted-foreground" />
                                {t(key)}
                            </Link>
                        ))}
                </div>
                <UserMenu me={me} onLogout={logout} here="admin" />
            </nav>
            <section className="flex-1 overflow-y-auto px-6 py-8">
                <div className="mx-auto flex max-w-[880px] flex-col gap-6">
                    {me.is_admin ? children : <p className="text-muted-foreground">{t("setup.adminsOnly")}</p>}
                </div>
            </section>
        </main>
    );
}

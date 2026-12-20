"use client";

import { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
    Archive,
    BarChart3,
    Cpu,
    Database,
    FileText,
    HardDrive,
    KeyRound,
    KeySquare,
    ListOrdered,
    ScrollText,
    SlidersHorizontal,
    Users,
} from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { AppFrame, BackToChat, FrameContent, navItem, Sidebar } from "@/components/app-frame";

const pages = [
    { href: "/admin", key: "admin.kbs", icon: Database },
    { href: "/admin/documents", key: "documents.title", icon: FileText },
    { href: "/admin/queue", key: "queue.title", icon: ListOrdered },
    { href: "/admin/originals", key: "originals.title", icon: HardDrive },
    { href: "/admin/accounts", key: "admin.accounts", icon: Users },
    { href: "/admin/tokens", key: "tokens.title", icon: KeySquare },
    { href: "/admin/stats", key: "stats.title", icon: BarChart3 },
    { href: "/admin/general", key: "general.title", icon: SlidersHorizontal },
    { href: "/admin/llm", key: "llm.title", icon: Cpu },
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

    const sidebar = (
        <Sidebar title={t("admin.title")} action={<BackToChat />} me={me} onLogout={logout} here="admin">
            <div className="flex flex-1 flex-col gap-0.5">
                {me.is_admin &&
                    pages.map(({ href, key, icon: Icon }) => (
                        <Link
                            key={href}
                            href={href}
                            aria-current={pathname === href ? "page" : undefined}
                            className={navItem(pathname === href)}
                        >
                            <Icon className="h-4 w-4 text-muted-foreground" />
                            {t(key)}
                        </Link>
                    ))}
            </div>
        </Sidebar>
    );

    return (
        <AppFrame sidebar={sidebar}>
            <FrameContent className="max-w-[880px] gap-6">
                {me.is_admin ? children : <p className="text-muted-foreground">{t("setup.adminsOnly")}</p>}
            </FrameContent>
        </AppFrame>
    );
}

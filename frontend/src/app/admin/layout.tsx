"use client";

import { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
    Archive,
    BarChart3,
    Clock,
    Cpu,
    Database,
    FileText,
    HardDrive,
    KeyRound,
    KeySquare,
    ListOrdered,
    Network,
    ScrollText,
    SlidersHorizontal,
    Users,
} from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { AppFrame, BackToChat, FrameContent, navItem, Sidebar } from "@/components/app-frame";

const sections = [
    {
        label: "admin.group.data",
        items: [
            { href: "/admin", key: "admin.kbs", icon: Database },
            { href: "/admin/documents", key: "documents.title", icon: FileText },
            { href: "/admin/entities", key: "adminEntities.title", icon: Network },
            { href: "/admin/originals", key: "originals.title", icon: HardDrive },
        ],
    },
    {
        label: "admin.group.operations",
        items: [
            { href: "/admin/queue", key: "queue.title", icon: ListOrdered },
            { href: "/admin/jobs", key: "jobSettings.title", icon: Clock },
            { href: "/admin/stats", key: "stats.title", icon: BarChart3 },
            { href: "/admin/log", key: "admin.log", icon: ScrollText },
        ],
    },
    {
        label: "admin.group.ai",
        items: [
            { href: "/admin/llm", key: "llm.title", icon: Cpu },
            { href: "/admin/general", key: "general.title", icon: SlidersHorizontal },
        ],
    },
    {
        label: "admin.group.access",
        items: [
            { href: "/admin/accounts", key: "admin.accounts", icon: Users },
            { href: "/admin/directory", key: "admin.directory", icon: KeyRound },
            { href: "/admin/tokens", key: "tokens.title", icon: KeySquare },
            { href: "/admin/retention", key: "retention.title", icon: Archive },
        ],
    },
] as const;

/** The admin area: its pages grouped by operator workflow on the left, admins only. */
export default function AdminLayout({ children }: { children: ReactNode }) {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const pathname = usePathname();
    if (!me) return null;

    const sidebar = (
        <Sidebar title={t("admin.title")} action={<BackToChat />} me={me} onLogout={logout} here="admin">
            <nav className="flex flex-1 flex-col gap-4">
                {me.is_admin &&
                    sections.map((section) => (
                        <div key={section.label} className="flex flex-col gap-0.5">
                            <div className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                                {t(section.label)}
                            </div>
                            {section.items.map(({ href, key, icon: Icon }) => (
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
                    ))}
            </nav>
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

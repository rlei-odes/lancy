"use client";

import { ComponentProps, ReactNode } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Me } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { UserMenu } from "@/components/user-menu";

/** The frame every screen shares: the sidebar on the left, the screen's content beside it. */
export function AppFrame({ sidebar, children }: { sidebar: ReactNode; children: ReactNode }) {
    return (
        <main className="flex h-dvh w-full overflow-hidden text-base">
            {sidebar}
            {children}
        </main>
    );
}

/** The sidebar: logo and title, the screen's top action, its own navigation (`children`), the account menu. */
export function Sidebar({
    title,
    action,
    me,
    onLogout,
    here,
    children,
}: {
    title: string;
    action: ReactNode;
    me: Me;
    onLogout: () => void;
    here: ComponentProps<typeof UserMenu>["here"];
    children: ReactNode;
}) {
    return (
        <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
            <div className="flex items-center gap-2 px-2 py-1">
                <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                <span className="font-semibold">{title}</span>
            </div>
            {action}
            {children}
            <UserMenu me={me} onLogout={onLogout} here={here} />
        </nav>
    );
}

/** The top action's look: a raised button under the title. */
export const sidebarAction = "flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted";

/** The top action of the screens beside the chat. */
export function BackToChat() {
    const { t } = useI18n();
    return (
        <Link href="/" className={sidebarAction}>
            <ArrowLeft className="h-4 w-4" />
            {t("admin.backToChat")}
        </Link>
    );
}

/** A navigation entry of the sidebar (a link or a button), marked when it is the current one. */
export const navItem = (current: boolean) =>
    cn("flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-muted", current && "bg-muted font-medium");

/** The scrolling content beside the sidebar; `className` sets the column's width and spacing. */
export function FrameContent({ className, children }: { className: string; children: ReactNode }) {
    return (
        <section className="flex-1 overflow-y-auto px-6 py-8">
            <div className={cn("mx-auto flex flex-col", className)}>{children}</div>
        </section>
    );
}

"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { MoreHorizontal, Pencil, Search, SquarePen, Trash } from "lucide-react";
import { Conversation, Me, SearchSummary } from "@/lib/api";
import { groupByPeriod } from "@/lib/conversations";
import { formatWhen } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Sidebar, newChatAction } from "@/components/app-frame";

const menuItem = "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm hover:bg-muted";

/** An entry of the history: a conversation or a saved document search. */
export type HistoryItem = { id: string; kb: string; title: string; updated_at: string; kind: "chat" | "search" };

/** One conversation or saved search: title, KB and time; a menu to rename (in place) or delete (after a confirmation). */
function Item({
    conversation,
    kbTitle,
    selected,
    onOpen,
    onRename,
    onDelete,
}: {
    conversation: HistoryItem;
    kbTitle: string;
    selected: boolean;
    onOpen: () => void;
    onRename: (title: string) => void;
    onDelete: () => void;
}) {
    const { t } = useI18n();
    const [menu, setMenu] = useState<"closed" | "open" | "confirm">("closed");
    const [editing, setEditing] = useState(false);
    const [title, setTitle] = useState(conversation.title);
    const ref = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (menu === "closed") return;
        const close = (e: MouseEvent) => {
            if (!ref.current?.contains(e.target as Node)) setMenu("closed");
        };
        document.addEventListener("mousedown", close);
        return () => document.removeEventListener("mousedown", close);
    }, [menu]);

    const submit = (e: FormEvent) => {
        e.preventDefault();
        const next = title.trim();
        if (next && next !== conversation.title) onRename(next);
        setEditing(false);
    };

    if (editing)
        return (
            <form onSubmit={submit} className="px-1 py-0.5">
                <input
                    autoFocus
                    value={title}
                    maxLength={200}
                    onChange={(e) => setTitle(e.target.value)}
                    onBlur={submit}
                    onKeyDown={(e) => {
                        if (e.key === "Escape") {
                            setTitle(conversation.title);
                            setEditing(false);
                        }
                    }}
                    aria-label={t("chat.rename")}
                    className="w-full rounded-md border border-primary bg-card px-2 py-1.5 text-sm outline-none"
                />
            </form>
        );

    return (
        <div ref={ref} className={cn("group relative flex items-center rounded-lg", selected ? "bg-muted" : "hover:bg-muted/70")}>
            <button
                type="button"
                onClick={onOpen}
                aria-current={selected ? "page" : undefined}
                className="flex min-w-0 flex-1 flex-col px-2.5 py-1.5 text-left"
            >
                <span className={cn("flex min-w-0 items-center gap-1.5 text-sm", selected && "font-medium")}>
                    {conversation.kind === "search" && (
                        <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-label={t("chat.savedSearch")} />
                    )}
                    <span className="truncate">{conversation.title}</span>
                </span>
                <span className="truncate text-xs text-muted-foreground">{[kbTitle, formatWhen(conversation.updated_at)].join(" · ")}</span>
            </button>
            <button
                type="button"
                aria-label={t("chat.conversationMenu")}
                aria-expanded={menu !== "closed"}
                onClick={() => setMenu((m) => (m === "closed" ? "open" : "closed"))}
                className={cn(
                    "mr-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-background hover:text-foreground focus:opacity-100 group-hover:opacity-100",
                    menu === "closed" ? "opacity-0" : "opacity-100",
                )}
            >
                <MoreHorizontal className="h-4 w-4" />
            </button>
            {menu !== "closed" && (
                <div className="absolute right-1 top-full z-10 mt-1 flex w-48 flex-col rounded-lg border border-border bg-card p-1 shadow-lg">
                    {menu === "open" ? (
                        <>
                            <button
                                type="button"
                                className={menuItem}
                                onClick={() => {
                                    setMenu("closed");
                                    setTitle(conversation.title);
                                    setEditing(true);
                                }}
                            >
                                <Pencil className="h-4 w-4" />
                                {t("chat.rename")}
                            </button>
                            <button type="button" className={menuItem} onClick={() => setMenu("confirm")}>
                                <Trash className="h-4 w-4" />
                                {t("chat.delete")}
                            </button>
                        </>
                    ) : (
                        <>
                            <p className="px-2.5 py-2 text-[13px] text-muted-foreground">{t("chat.deleteConfirm")}</p>
                            <button
                                type="button"
                                className={cn(menuItem, "text-destructive")}
                                onClick={() => {
                                    setMenu("closed");
                                    onDelete();
                                }}
                            >
                                <Trash className="h-4 w-4" />
                                {t("chat.delete")}
                            </button>
                            <button type="button" className={menuItem} onClick={() => setMenu("closed")}>
                                {t("chat.cancel")}
                            </button>
                        </>
                    )}
                </div>
            )}
        </div>
    );
}

/** The user's conversations and saved searches by period, with a filter on their titles; new inquiry on top, the user
 *  menu below. */
export function ChatSidebar({
    me,
    conversations,
    searches,
    error,
    current,
    onNew,
    onOpen,
    onRename,
    onDelete,
    onLogout,
}: {
    me: Me;
    conversations: Conversation[];
    searches: SearchSummary[];
    error: string | null;
    current: string | null;
    onNew: () => void;
    onOpen: (item: HistoryItem) => void;
    onRename: (item: HistoryItem, title: string) => void;
    onDelete: (item: HistoryItem) => void;
    onLogout: () => void;
}) {
    const { t, locale } = useI18n();
    const [query, setQuery] = useState("");
    const kbTitle = (name: string) => me.kbs.find((kb) => kb.name === name)?.title ?? name;
    const items: HistoryItem[] = [
        ...conversations.map((c) => ({ id: c.id, kb: c.kb, title: c.title, updated_at: c.updated_at, kind: "chat" as const })),
        ...searches.map((s) => ({ id: s.id, kb: s.kb, title: s.title, updated_at: s.updated_at, kind: "search" as const })),
    ];
    const matching = items.filter((c) => c.title.toLowerCase().includes(query.trim().toLowerCase()));
    const groups = groupByPeriod(
        matching,
        {
            today: t("period.today"),
            yesterday: t("period.yesterday"),
            previous7Days: t("period.previous7Days"),
            previous30Days: t("period.previous30Days"),
        },
        locale,
    );

    return (
        <Sidebar
            title={t("appName")}
            action={
                <button type="button" onClick={onNew} className={newChatAction}>
                    <SquarePen className="h-[18px] w-[18px] text-primary transition-transform duration-200 group-hover/new:-rotate-12 motion-reduce:transition-none motion-reduce:group-hover/new:rotate-0" />
                    {t("chat.new")}
                </button>
            }
            me={me}
            onLogout={onLogout}
            here="chat"
        >
            {items.length > 0 && (
                <label className="flex h-9 items-center gap-2 rounded-lg px-2.5 text-muted-foreground focus-within:bg-card">
                    <Search className="h-4 w-4 shrink-0" />
                    <input
                        type="search"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder={t("chat.searchChats")}
                        aria-label={t("chat.searchChats")}
                        className="w-full bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
                    />
                </label>
            )}
            <div className="scrollbar-hide flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto">
                {error && <p className="px-2.5 text-[13px] text-destructive">{t("chat.listError", { detail: error })}</p>}
                {groups.map((group) => (
                    <div key={group.label} className="flex flex-col gap-0.5">
                        <div className="px-2.5 pb-1 text-xs font-medium text-muted-foreground">{group.label}</div>
                        {group.conversations.map((c) => (
                            <Item
                                key={`${c.kind}-${c.id}`}
                                conversation={c}
                                kbTitle={kbTitle(c.kb)}
                                selected={c.id === current}
                                onOpen={() => onOpen(c)}
                                onRename={(title) => onRename(c, title)}
                                onDelete={() => onDelete(c)}
                            />
                        ))}
                    </div>
                ))}
            </div>
        </Sidebar>
    );
}

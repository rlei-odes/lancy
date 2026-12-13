"use client";

/* An expandable trace of what an answer did, after Beautiful UI's Thinking
 * State (https://www.beautifului.dev/, MIT, (c) 2026 Shane Levine): a header
 * that folds the rows, a guide line, done rows checked, the running one with
 * a spinner. Rows fade in (.trace-row in globals.css). */

import { ReactNode } from "react";
import { Check, ChevronRight } from "lucide-react";
import { cn } from "@/lib/cn";

/** The row icon of a finished step. */
export const TraceCheck = () => <Check className="h-3.5 w-3.5 shrink-0 translate-y-0.5 text-muted-foreground" />;

/** The row icon of the step running now. */
export const TraceSpinner = () => (
    <span
        aria-hidden
        className="mx-px size-3 shrink-0 translate-y-0.5 animate-spin rounded-full border-[1.5px] border-border border-t-foreground motion-reduce:animate-none"
    />
);

export function Trace({ label, open, onToggle, children }: { label: string; open: boolean; onToggle: () => void; children: ReactNode }) {
    return (
        <div className="flex flex-col">
            <button
                type="button"
                aria-expanded={open}
                onClick={onToggle}
                className="-mx-1.5 flex w-fit items-center gap-1.5 rounded-md px-1.5 py-1 text-[13px] font-medium text-muted-foreground hover:bg-muted"
            >
                <ChevronRight
                    className={cn("h-4 w-4 transition-transform duration-200 motion-reduce:transition-none", open && "rotate-90")}
                />
                {label}
            </button>
            {/* Folds by animating the grid row from 0fr to 1fr. */}
            <div
                className={cn(
                    "grid transition-[grid-template-rows,opacity] duration-300 motion-reduce:transition-none",
                    open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
                )}
            >
                <div className="overflow-hidden">
                    <div className="ml-[7px] mt-1 border-l border-border py-0.5 pl-4">{children}</div>
                </div>
            </div>
        </div>
    );
}

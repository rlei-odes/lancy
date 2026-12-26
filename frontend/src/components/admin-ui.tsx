"use client";

import { ButtonHTMLAttributes, ReactNode } from "react";
import { CheckCircle2, Circle, Loader2, XCircle } from "lucide-react";
import { TestStep } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** Building blocks of the admin pages. */

export const input = "w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary";

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
    return (
        <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{label}</span>
            {children}
            {hint && <span className="text-[12px] text-muted-foreground">{hint}</span>}
        </label>
    );
}

export function Card({ children }: { children: ReactNode }) {
    return <div className="flex flex-col gap-4 rounded-xl border border-border bg-card p-5">{children}</div>;
}

export function PageTitle({ title, hint }: { title: string; hint?: string }) {
    return (
        <div>
            <h1 className="text-xl font-semibold">{title}</h1>
            {hint && <p className="mt-1 text-sm text-muted-foreground">{hint}</p>}
        </div>
    );
}

/** A button. It lifts a little under the pointer and presses in when clicked (as Lancy 0.x's New chat did); `busy`
 *  (the action it started is running) shows a spinner before the label, in room kept for it, and keeps it from being
 *  clicked again. */
export function Button({
    variant = "primary",
    busy = false,
    className,
    children,
    disabled,
    ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "stop"; busy?: boolean }) {
    return (
        <button
            type="button"
            {...props}
            disabled={disabled || busy}
            aria-busy={busy || undefined}
            className={cn(
                "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium",
                "transition-[background-color,border-color,box-shadow,transform,opacity] duration-150 ease-out",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                "enabled:hover:-translate-y-px enabled:active:translate-y-0 enabled:active:scale-[0.97]",
                "motion-reduce:transition-none motion-reduce:enabled:hover:translate-y-0 motion-reduce:enabled:active:scale-100",
                "disabled:cursor-not-allowed disabled:opacity-50",
                busy && "disabled:cursor-progress disabled:opacity-80",
                variant === "primary" &&
                    "bg-primary text-primary-foreground shadow-sm enabled:hover:bg-primary/90 enabled:hover:shadow-md enabled:active:shadow-sm",
                variant === "secondary" &&
                    "border border-border bg-card enabled:hover:border-primary/40 enabled:hover:bg-primary/5 enabled:hover:shadow-sm",
                variant === "danger" &&
                    "border border-destructive/40 text-destructive enabled:hover:bg-destructive/10 enabled:hover:shadow-sm",
                variant === "stop" &&
                    "bg-destructive text-background shadow-sm enabled:hover:bg-destructive/90 enabled:hover:shadow-md enabled:active:shadow-sm",
                className,
            )}
        >
            {/* Idle and busy content in one grid cell, so the button is as wide as the busy one from the start and does not
                grow or shrink when the spinner comes and goes. */}
            <span className="grid">
                <span className={cn("col-start-1 row-start-1 inline-flex items-center justify-center gap-2", busy && "invisible")}>
                    {children}
                </span>
                <span
                    aria-hidden
                    className={cn("col-start-1 row-start-1 inline-flex items-center justify-center gap-2", !busy && "invisible")}
                >
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none" />
                    {children}
                </span>
            </span>
        </button>
    );
}

/** Save: active only with unsaved changes (`dirty`) and no invalid field. */
export function SaveButton({
    dirty,
    valid = true,
    busy = false,
    onSave,
}: {
    dirty: boolean;
    valid?: boolean;
    busy?: boolean;
    onSave: () => void;
}) {
    const { t } = useI18n();
    return (
        <Button onClick={onSave} busy={busy} disabled={!dirty || !valid} title={dirty && !valid ? t("directory.fixFirst") : undefined}>
            {t("setup.save")}
        </Button>
    );
}

/** The outcome of an action: saved, or what failed. */
export function Notice({ notice }: { notice: { ok: boolean; text: string } | null }) {
    if (!notice) return null;
    return <span className={notice.ok ? "text-sm text-primary" : "text-sm text-destructive"}>{notice.text}</span>;
}

export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The steps of a settings check or test login: good, failed, or not run. */
export function StepList({ steps }: { steps: TestStep[] }) {
    const { t } = useI18n();
    return (
        <ol className="flex flex-col gap-2">
            {steps.map((step, i) => (
                <li key={i} className="flex items-start gap-2 text-sm">
                    <span className="mt-0.5 shrink-0">
                        {step.ok === true ? (
                            <CheckCircle2 className="h-4 w-4 text-primary" />
                        ) : step.ok === false ? (
                            <XCircle className="h-4 w-4 text-destructive" />
                        ) : (
                            <Circle className="h-4 w-4 text-muted-foreground" />
                        )}
                    </span>
                    <span className="w-40 shrink-0 font-medium">
                        {t(`step.${step.step}` as Key)}
                        {step.optional && (
                            <span className="block text-[12px] font-normal text-muted-foreground">{t("directory.optional")}</span>
                        )}
                    </span>
                    <span className={cn("min-w-0 flex-1 break-words", step.ok === false ? "text-destructive" : "text-muted-foreground")}>
                        {step.detail}
                    </span>
                </li>
            ))}
        </ol>
    );
}

"use client";

import { ButtonHTMLAttributes, ReactNode } from "react";
import { CheckCircle2, Circle, XCircle } from "lucide-react";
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

export function Button({
    variant = "primary",
    className,
    ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" }) {
    return (
        <button
            type="button"
            {...props}
            className={cn(
                "rounded-lg px-3.5 py-2 text-sm font-medium disabled:opacity-50",
                variant === "primary" && "bg-primary text-primary-foreground",
                variant === "secondary" && "border border-border bg-card hover:bg-muted",
                variant === "danger" && "border border-destructive/40 text-destructive hover:bg-destructive/10",
                className,
            )}
        />
    );
}

/** Save: active only with unsaved changes (`dirty`) and no invalid field. */
export function SaveButton({ dirty, valid = true, busy = false, onSave }: { dirty: boolean; valid?: boolean; busy?: boolean; onSave: () => void }) {
    const { t } = useI18n();
    return (
        <Button onClick={onSave} disabled={busy || !dirty || !valid} title={dirty && !valid ? t("directory.fixFirst") : undefined}>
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

// Two-digit day and month: 06.11.2026 in Swiss German (de-CH alone writes 6.11.2026).
const DATE = { day: "2-digit", month: "2-digit", year: "numeric" } as const;
export const formatDate = (iso: string, locale: string) => new Date(iso).toLocaleDateString(locale, DATE);
export const formatDateTime = (iso: string, locale: string) =>
    new Date(iso).toLocaleString(locale, { ...DATE, hour: "2-digit", minute: "2-digit", second: "2-digit" });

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
                        {step.optional && <span className="block text-[12px] font-normal text-muted-foreground">{t("directory.optional")}</span>}
                    </span>
                    <span className={cn("min-w-0 flex-1 break-words", step.ok === false ? "text-destructive" : "text-muted-foreground")}>{step.detail}</span>
                </li>
            ))}
        </ol>
    );
}

"use client";

import { useEffect, useState } from "react";
import { formatDate, parseDate } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** A date typed as 31.12.2026 (the browser's date input shows the browser's own format). `value` and
 *  `onChange` carry YYYY-MM-DD, "" for none; a date that is not valid yet is kept as typed and marked. */
export function DateInput({
    value,
    onChange,
    className,
    label,
}: {
    value: string;
    onChange: (iso: string) => void;
    className?: string;
    label?: string;
}) {
    const { t } = useI18n();
    const [text, setText] = useState(value ? formatDate(value) : "");
    useEffect(() => {
        // Follow a change from outside (cleared, loaded), not the echo of our own.
        setText((current) => (parseDate(current) === (value || null) ? current : value ? formatDate(value) : ""));
    }, [value]);
    const invalid = text.trim() !== "" && parseDate(text) === null;
    return (
        <input
            inputMode="numeric"
            value={text}
            placeholder={t("date.placeholder")}
            aria-label={label}
            aria-invalid={invalid}
            title={invalid ? t("date.invalid") : undefined}
            onChange={(e) => {
                setText(e.target.value);
                const iso = e.target.value.trim() ? parseDate(e.target.value) : "";
                if (iso !== null && iso !== value) onChange(iso);
            }}
            // Important: the field's own focus border would otherwise win.
            className={cn(className, invalid && "!border-destructive")}
        />
    );
}

"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { MultiSelect } from "@/components/multi-select";

let cache: Promise<{ groups: string[]; directory: string }> | null = null;

/** The groups to choose from (lancy.api admin_groups), loaded once per page. */
function useGroups(): { groups: string[]; directory: string | null } {
    const [state, setState] = useState<{ groups: string[]; directory: string | null }>({ groups: [], directory: null });
    useEffect(() => {
        cache ??= api.adminGroups();
        cache.then(setState).catch((e) => {
            cache = null;
            setState({ groups: [], directory: e instanceof Error ? e.message : String(e) });
        });
    }, []);
    return state;
}

/** Groups as chips, with type-ahead over the known groups; a group not in
 *  the list can be typed in whole. Groups compare in lower case, as the
 *  backend stores them. */
export function GroupPicker({ value, onChange, label }: { value: string[]; onChange: (groups: string[]) => void; label: string }) {
    const { t } = useI18n();
    const { groups, directory } = useGroups();
    return (
        <MultiSelect
            value={value}
            onChange={onChange}
            options={groups.map((g) => ({ value: g }))}
            label={label}
            placeholder={t("admin.groupSearch")}
            hint={directory === "read" ? t("admin.groupsFromDirectory") : t("admin.groupsKnown")}
            allowCustom
            normalize={(v) => v.trim().toLowerCase()}
            mono
        />
    );
}

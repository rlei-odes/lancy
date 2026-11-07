"use client";

import { useCallback, useEffect, useState } from "react";

/** The colour theme: the system's, or the user's choice, kept in this browser. */
export type Theme = "system" | "light" | "dark";

const STORAGE_KEY = "lancy.theme";

/** Applies the saved choice before the page is painted (inlined in the root layout), so a reload does not flash the other theme. */
export const THEME_SCRIPT = `try{var t=localStorage.getItem("${STORAGE_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

function apply(theme: Theme) {
    if (theme === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
}

export function useTheme(): [Theme, (theme: Theme) => void] {
    const [theme, setThemeState] = useState<Theme>("system");

    useEffect(() => {
        try {
            const saved = window.localStorage.getItem(STORAGE_KEY);
            if (saved === "light" || saved === "dark") setThemeState(saved);
        } catch {
            // Storage blocked: the system's theme stands.
        }
    }, []);

    const setTheme = useCallback((next: Theme) => {
        setThemeState(next);
        apply(next);
        try {
            if (next === "system") window.localStorage.removeItem(STORAGE_KEY);
            else window.localStorage.setItem(STORAGE_KEY, next);
        } catch {
            // Storage blocked: the choice holds for this page only.
        }
    }, []);

    return [theme, setTheme];
}

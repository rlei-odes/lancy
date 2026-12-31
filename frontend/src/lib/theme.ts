"use client";

import { useCallback, useEffect, useState } from "react";

/** The colour theme: the system's, or the user's choice, kept in this browser.
 *  "paper" (light grey, quotes in yellow) is reached by a long press on Light,
 *  "cyber" (lancy.tech's colours) by one on Dark. */
export type Theme = "system" | "light" | "dark" | "paper" | "cyber";
/** The cyber theme's body text: monospaced as on lancy.tech, or the usual sans. */
export type CyberFont = "mono" | "sans";
/** How an answer names its sources: by handle ("S1"), or by file name. */
export type CitationStyle = "short" | "names";

const THEME_KEY = "lancy.theme";
const FONT_KEY = "lancy.cyberFont";
const CITATIONS_KEY = "lancy.citations";

/** Applies the saved choices before the page is painted (inlined in the root layout), so a reload does not flash the other theme. */
export const THEME_SCRIPT = `try{var d=document.documentElement,t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark"||t==="paper"||t==="cyber")d.dataset.theme=t;if(localStorage.getItem("${FONT_KEY}")==="sans")d.dataset.cyberFont="sans";if(localStorage.getItem("${CITATIONS_KEY}")==="names")d.dataset.citations="names"}catch(e){}`;

/** A choice kept in localStorage and mirrored as a data attribute on <html>;
 *  the default is neither stored nor set. */
function useStoredChoice<T extends string>(
    key: string,
    attribute: "theme" | "cyberFont" | "citations",
    values: readonly T[],
    fallback: T,
): [T, (value: T) => void] {
    const [value, setValueState] = useState<T>(fallback);

    useEffect(() => {
        try {
            const saved = window.localStorage.getItem(key) as T | null;
            if (saved !== null && values.includes(saved)) setValueState(saved);
        } catch {
            // Storage blocked: the default stands.
        }
    }, [key, values]);

    const setValue = useCallback(
        (next: T) => {
            setValueState(next);
            const data = document.documentElement.dataset;
            if (next === fallback) delete data[attribute];
            else data[attribute] = next;
            try {
                if (next === fallback) window.localStorage.removeItem(key);
                else window.localStorage.setItem(key, next);
            } catch {
                // Storage blocked: the choice holds for this page only.
            }
        },
        [key, attribute, fallback],
    );

    return [value, setValue];
}

const THEMES = ["system", "light", "dark", "paper", "cyber"] as const;
const FONTS = ["mono", "sans"] as const;
const CITATION_STYLES = ["short", "names"] as const;

export function useTheme(): [Theme, (theme: Theme) => void] {
    return useStoredChoice<Theme>(THEME_KEY, "theme", THEMES, "system");
}

export function useCyberFont(): [CyberFont, (font: CyberFont) => void] {
    return useStoredChoice<CyberFont>(FONT_KEY, "cyberFont", FONTS, "mono");
}

/** The attribute decides what a citation chip shows (answer-view.tsx), so every answer on the page follows at once. */
export function useCitationStyle(): [CitationStyle, (style: CitationStyle) => void] {
    return useStoredChoice<CitationStyle>(CITATIONS_KEY, "citations", CITATION_STYLES, "short");
}

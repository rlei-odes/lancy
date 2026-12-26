const UMLAUTS: Record<string, string> = {
    ä: "ae",
    ö: "oe",
    ü: "ue",
    ß: "ss",
};

/** Turn a human-readable display name into a lowercase slug ID
 *  (e.g. "Qualitäts-Handbuch 2026" -> "qualitaets_handbuch_2026" or "qualitaets-handbuch-2026"). */
export function slugifyId(
    name: string,
    options: { separator?: "_" | "-"; requireLeadingLetter?: boolean; maxLength?: number } = {},
): string {
    const { separator = "_", requireLeadingLetter = false, maxLength = 63 } = options;
    const edgeRe = separator === "-" ? /^-+|-+$/g : /^_+|_+$/g;
    const trailRe = separator === "-" ? /-+$/ : /_+$/;
    let s = name
        .toLowerCase()
        .replace(/[äöüß]/g, (ch) => UMLAUTS[ch] ?? ch)
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .replace(/[^a-z0-9]+/g, separator)
        .replace(edgeRe, "");
    if (requireLeadingLetter) {
        s = s.replace(/^[^a-z]+/, "");
    }
    return s.slice(0, maxLength).replace(trailRe, "");
}

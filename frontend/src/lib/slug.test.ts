import { describe, expect, it } from "vitest";
import { slugifyId } from "@/lib/slug";

describe("slugifyId", () => {
    it("turns display names into lowercase underscore-concatenated IDs", () => {
        expect(slugifyId("Quality Documents")).toBe("quality_documents");
        expect(slugifyId("DMS (Intake)")).toBe("dms_intake");
        expect(slugifyId("  Sold Part / Project  ")).toBe("sold_part_project");
    });

    it("transliterates German umlauts and accented characters", () => {
        expect(slugifyId("Qualitäts-Handbuch Überprüfung")).toBe("qualitaets_handbuch_ueberpruefung");
        expect(slugifyId("Maßnahmen & Prüfberichte")).toBe("massnahmen_pruefberichte");
        expect(slugifyId("Lars Engström")).toBe("lars_engstroem");
        expect(slugifyId("Café René")).toBe("cafe_rene");
    });

    it("supports hyphen separator mode for KB IDs", () => {
        expect(slugifyId("Quality Documents", { separator: "-" })).toBe("quality-documents");
        expect(slugifyId("DMS (Intake)", { separator: "-" })).toBe("dms-intake");
        expect(slugifyId("Qualitäts-Handbuch 2026", { separator: "-" })).toBe("qualitaets-handbuch-2026");
        expect(slugifyId("hello world", { separator: "-", maxLength: 6 })).toBe("hello");
    });

    it("enforces leading letter and max length when requested", () => {
        expect(slugifyId("2026 Project", { requireLeadingLetter: true })).toBe("project");
        expect(slugifyId("2026 Project")).toBe("2026_project");
        expect(slugifyId("a".repeat(80), { maxLength: 10 })).toBe("a".repeat(10));
        expect(slugifyId("hello world", { maxLength: 6 })).toBe("hello");
    });
});

import { describe, expect, it } from "vitest";
import { de } from "@/lib/i18n/de";

describe("German UI text", () => {
    it("is in Swiss spelling: ss, never ß", () => {
        expect(Object.entries(de).filter(([, text]) => text.includes("ß"))).toEqual([]);
    });
});

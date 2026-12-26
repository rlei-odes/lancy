import { describe, expect, it } from "vitest";
import { compileKeyPattern, inferKeyPattern, parseExamples } from "@/lib/key-pattern";

describe("inferKeyPattern", () => {
    it("infers fixed-prefix numeric keys", () => {
        expect(inferKeyPattern(["M47119", "M48010", "M49001"])).toBe("^M\\d{5}$");
        expect(inferKeyPattern(["C-1040", "C-1085"])).toBe("^C-\\d{4}$");
    });

    it("handles variable digit lengths and multi-format unions", () => {
        expect(inferKeyPattern(["C-1040", "C-10040"])).toBe("^C-\\d{4,5}$");
        const pat = inferKeyPattern(["M47119", "123456_A_003", "204910_B_001"]);
        expect(pat).toBe("^(M\\d{5}|\\d{6}_[A-Z]_\\d{3})$");
        const { regex, error } = compileKeyPattern(pat!);
        expect(error).toBeNull();
        expect(regex!.test("M47119")).toBe(true);
        expect(regex!.test("123456_A_003")).toBe(true);
        expect(regex!.test("999999_Z_123")).toBe(true);
        expect(regex!.test("47119")).toBe(false);
        expect(regex!.test("SUP-88412")).toBe(false);
    });

    it("generalizes a single-letter revision code between separators even from one example", () => {
        expect(inferKeyPattern(["123456_A_003"])).toBe("^\\d{6}_[A-Z]_\\d{3}$");
    });

    it("groups distinct single-letter prefixes cleanly", () => {
        expect(inferKeyPattern(["M47119", "K48010"])).toBe("^[KM]\\d{5}$");
    });

    it("parses mixed delimiters and reports invalid regex syntax", () => {
        expect(parseExamples("M47119, 123456_A_003\nM47119; C-1040")).toEqual(["M47119", "123456_A_003", "C-1040"]);
        expect(inferKeyPattern([])).toBeNull();
        expect(compileKeyPattern("[unclosed").error).not.toBeNull();
    });
});

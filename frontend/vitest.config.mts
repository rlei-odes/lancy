import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Unit tests of the pure helpers in src/lib (no browser, no DOM).
export default defineConfig({
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    test: { include: ["src/**/*.test.ts"], environment: "node" },
});

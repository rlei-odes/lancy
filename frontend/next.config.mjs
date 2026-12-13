import { readFileSync } from "node:fs";

// The release (release-please writes it into package.json), shown in the user menu.
const { version } = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8"));

/** @type {import('next').NextConfig} */
const nextConfig = {
    env: { LANCY_VERSION: version },
    output: "standalone",
    // The browser talks to this server only; it forwards the API to the
    // backend, so the session cookie stays first-party.
    async rewrites() {
        const backend = process.env.BACKEND_URL || "http://localhost:8090";
        return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
    },
    // An answer with the agent loop can take well over the default 30 s; the
    // backend's LLM_TIMEOUT_S, 600 s, bounds it.
    experimental: { proxyTimeout: 600_000 },
    // No route and build indicator in the corner of the page during development.
    devIndicators: false,
};

export default nextConfig;

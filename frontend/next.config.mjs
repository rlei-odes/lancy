/** @type {import('next').NextConfig} */
const nextConfig = {
    output: "standalone",
    // The browser talks to this server only; it forwards the API to the
    // backend, so the session cookie stays first-party.
    async rewrites() {
        const backend = process.env.BACKEND_URL || "http://localhost:8090";
        return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
    },
    // An answer with the agent loop can take well over the default 30 s.
    experimental: { proxyTimeout: 300_000 },
    // No route and build indicator in the corner of the page during development.
    devIndicators: false,
};

export default nextConfig;

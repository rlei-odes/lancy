import { afterEach, beforeEach, expect, test, vi } from "vitest";

// Loaded anew for each test, as by a page load.
let api: typeof import("@/lib/api").api;
const load = async () => {
    vi.resetModules();
    ({ api } = await import("@/lib/api"));
};
beforeEach(load);

const respond = (status: number) => {
    const replace = vi.fn();
    vi.stubGlobal("window", { location: { replace } });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ detail: "refused" }), { status }));
    return replace;
};

afterEach(() => vi.unstubAllGlobals());

test("an ended session leads to the login page and shows no error", async () => {
    const calls: [string, () => Promise<unknown>][] = [
        ["request", () => api.conversations()],
        ["upload", () => api.pushDocument("kb", "d", "1", "1", new File(["x"], "x.pdf"), {}, false)],
    ];
    for (const [name, call] of calls) {
        await load();
        const replace = respond(401);
        const failed = vi.fn();
        call().catch(failed);
        await vi.waitFor(() => expect(replace, name).toHaveBeenCalledWith("/login?error=session"));
        expect(failed, name).not.toHaveBeenCalled();
    }
});

test("requests that fail together redirect once", async () => {
    const replace = respond(401);
    void api.conversations();
    void api.directory();
    await vi.waitFor(() => expect(replace).toHaveBeenCalled());
    await new Promise((done) => setTimeout(done, 10));
    expect(replace).toHaveBeenCalledTimes(1);
});

test("a wrong password and the first session check stay with their callers", async () => {
    const replace = respond(401);
    await expect(api.login("a", "b")).rejects.toMatchObject({ status: 401 });
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(replace).not.toHaveBeenCalled();
});

test("other errors stay with their callers", async () => {
    const replace = respond(403);
    await expect(api.conversations()).rejects.toMatchObject({ status: 403, message: "refused" });
    expect(replace).not.toHaveBeenCalled();
});

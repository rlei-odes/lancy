import { describe, expect, it } from "vitest";
import { readEvents, takeEvents } from "@/lib/sse";

describe("takeEvents", () => {
    it("takes complete events, joins data lines, keeps the rest", () => {
        const { events, rest } = takeEvents('event: claim\r\ndata: {"a":\r\ndata: 1}\r\n\r\n: keep-alive\n\nevent: answer\ndata: {');
        expect(events).toEqual([{ event: "claim", data: '{"a":\n1}' }]);
        expect(rest).toBe("event: answer\ndata: {");
    });
});

const stream = (chunks: string[]) =>
    new ReadableStream<string>({
        start(controller) {
            chunks.forEach((c) => controller.enqueue(c));
            controller.close();
        },
    });

describe("readEvents", () => {
    it("reads events split across chunks, and one the stream ends inside", async () => {
        const seen = [];
        for await (const e of readEvents(stream(["event: sea", "rch\ndata: 1\n", "\nevent: answer\ndata: 2"]))) seen.push(e);
        expect(seen).toEqual([
            { event: "search", data: "1" },
            { event: "answer", data: "2" },
        ]);
    });
    it("cancels the stream when the reader stops early", async () => {
        let cancelled = false;
        const s = new ReadableStream<string>({
            pull(controller) {
                controller.enqueue("event: claim\ndata: 1\n\n");
            },
            cancel() {
                cancelled = true;
            },
        });
        for await (const e of readEvents(s)) if (e.event === "claim") break;
        expect(cancelled).toBe(true);
    });
});

/** Server-sent events read from a stream of text chunks. */

export type ServerEvent = { event: string; data: string };

/** The complete events at the start of `buffer`, and the rest still to come.
 *  Line ends may be CRLF or CR; an event without a name or data (a
 *  keep-alive comment) is left out. */
export function takeEvents(buffer: string): { events: ServerEvent[]; rest: string } {
    let rest = buffer.replace(/\r\n?/g, "\n");
    const events: ServerEvent[] = [];
    let end;
    while ((end = rest.indexOf("\n\n")) >= 0) {
        const block = rest.slice(0, end);
        rest = rest.slice(end + 2);
        let event = "";
        const data: string[] = [];
        for (const line of block.split("\n")) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
        }
        if (event && data.length) events.push({ event, data: data.join("\n") });
    }
    return { events, rest };
}

/** Every event of a stream; one the stream ends inside, without its blank
 *  line, counts too. */
export async function* readEvents(stream: ReadableStream<string>): AsyncGenerator<ServerEvent, void, undefined> {
    const reader = stream.getReader();
    let buffer = "";
    try {
        for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            const { events, rest } = takeEvents(buffer + value);
            buffer = rest;
            yield* events;
        }
        yield* takeEvents(buffer + "\n\n").events;
    } finally {
        // Stopped early (an error event, a caller that threw): the connection closes.
        await reader.cancel().catch(() => {});
    }
}

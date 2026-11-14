/*
 * Pixel-grid loader with a shimmering label and an elapsed timer, ported from
 * Beautiful UI's Loading State (https://www.beautifului.dev/, "Drive" variant):
 * colours from the theme, animations in globals.css (.pixel-grid,
 * .shimmer-text), the timer counted from when the work started.
 *
 * MIT License
 *
 * Copyright (c) 2026 Shane Levine
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
"use client";

import { useEffect, useState } from "react";
import { cn } from "@/lib/cn";

/** The 3×3 grid; the wavefront is in globals.css. */
export function PixelGrid() {
    return (
        <span aria-hidden className="pixel-grid grid shrink-0 grid-cols-[repeat(3,4px)] gap-[1.5px]">
            {Array.from({ length: 9 }, (_, i) => (
                <span key={i} className="size-1 rounded-[1px] bg-foreground" />
            ))}
        </span>
    );
}

/** Seconds since `startedAt` (a performance.now() value), in the format of an answer's total time. */
function Elapsed({ startedAt }: { startedAt: number }) {
    const [now, setNow] = useState(() => performance.now());
    useEffect(() => {
        const timer = setInterval(() => setNow(performance.now()), 100);
        return () => clearInterval(timer);
    }, []);
    const seconds = Math.max(0, now - startedAt) / 1000;
    // Out of the status a screen reader announces: it changes ten times a second.
    return (
        <span aria-hidden className="shrink-0 font-mono text-xs tabular-nums">
            {seconds.toFixed(1)} s
        </span>
    );
}

/** Work in progress: what runs now, and for how long when `startedAt` is given. */
export function LoadingState({ text, startedAt, className }: { text: string; startedAt?: number; className?: string }) {
    return (
        <p role="status" className={cn("flex min-w-0 items-center gap-2.5 text-sm text-muted-foreground", className)}>
            <PixelGrid />
            <span className="shimmer-text min-w-0 truncate">{text}</span>
            {startedAt !== undefined && <Elapsed startedAt={startedAt} />}
        </p>
    );
}

"use client";

import { Fragment } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Element, ElementContent, Root } from "hast";
import { marked, markedWords } from "@/lib/sources";

/** A claim's text: emphasis and code only, set inline. Raw HTML stays text
 *  (react-markdown's default), as everywhere here. */
export function InlineMarkdown({ text }: { text: string }) {
    return (
        <Markdown allowedElements={["p", "strong", "em", "code"]} unwrapDisallowed components={{ p: Fragment }}>
            {text}
        </Markdown>
    );
}

// Private-use characters around the cited quotes in a passage's Markdown
// source; after parsing, the text between them becomes <mark>.
const OPEN = "";
const CLOSE = "";

/** Wraps the text between the quote markers in <mark>, across element
 *  boundaries (a quote can span table cells or bold text). Whitespace alone
 *  is not wrapped, so no <mark> lands between table rows. */
function rehypeQuoteMarks() {
    return (tree: Root) => {
        let inside = false;
        const visit = (node: Root | Element) => {
            const out: ElementContent[] = [];
            for (const child of node.children as ElementContent[]) {
                if (child.type !== "text") {
                    if (child.type === "element") visit(child);
                    out.push(child);
                    continue;
                }
                for (const part of child.value.split(/([])/)) {
                    if (part === OPEN) inside = true;
                    else if (part === CLOSE) inside = false;
                    else if (inside && part.trim())
                        out.push({ type: "element", tagName: "mark", properties: {}, children: [{ type: "text", value: part }] });
                    else if (part) out.push({ type: "text", value: part });
                }
            }
            node.children = out as typeof node.children;
        };
        visit(tree);
    };
}

/** A whole Markdown text, such as a direct batch job's reply. */
export function DocumentMarkdown({ text }: { text: string }) {
    return (
        <div className="markdown">
            <Markdown remarkPlugins={[remarkGfm]}>{text}</Markdown>
        </div>
    );
}

/** A passage as Markdown (tables, lists, emphasis), its cited quotes
 *  highlighted, or the words a keyword search matched (`words`). */
export function PassageMarkdown({ text, quotes, words }: { text: string; quotes: string[]; words?: string[] }) {
    const clean = text.replace(/[]/g, "");
    const source = (words ? markedWords(clean, words) : marked(clean, quotes))
        .map((part) => (part.quote ? OPEN + part.text + CLOSE : part.text))
        .join("");
    return (
        <div className="markdown">
            <Markdown
                remarkPlugins={[remarkGfm]}
                rehypePlugins={[rehypeQuoteMarks]}
                components={{ mark: ({ children }) => <mark className="rounded-sm bg-mark text-inherit">{children}</mark> }}
            >
                {source}
            </Markdown>
        </div>
    );
}

import { ReactNode } from "react";
import { Chat } from "@/components/chat";

/** / and /c/{id} share the chat, which stays mounted between them. */
export default function ChatLayout({ children }: { children: ReactNode }) {
    return (
        <>
            <Chat />
            {children}
        </>
    );
}

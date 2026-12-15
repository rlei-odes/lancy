import { ReactNode, Suspense } from "react";
import { Chat } from "@/components/chat";

/** /, /c/{id} and /search share the chat, which stays mounted between them,
 *  so moving from a chat to a search can animate. It reads the search from
 *  the address (useSearchParams), hence the Suspense boundary. */
export default function ChatLayout({ children }: { children: ReactNode }) {
    return (
        <>
            <Suspense fallback={null}>
                <Chat />
            </Suspense>
            {children}
        </>
    );
}

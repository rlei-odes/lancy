"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError, Me } from "@/lib/api";

/** The logged-in user; without a session, the login page. Any other failure
 *  (the backend away) is thrown while rendering, so the page's error
 *  boundary (app/error.tsx) shows it with a way to try again. */
export function useSession(): { me: Me | null; logout: () => Promise<void> } {
    const router = useRouter();
    const [me, setMe] = useState<Me | null>(null);
    const [error, setError] = useState<unknown>(null);

    useEffect(() => {
        api.me()
            .then(setMe)
            .catch((e) => {
                if (e instanceof ApiError && e.status === 401) router.replace("/login");
                else setError(e);
            });
    }, [router]);

    const logout = useCallback(async () => {
        await api.logout();
        router.replace("/login");
    }, [router]);

    if (error) throw error;
    return { me, logout };
}

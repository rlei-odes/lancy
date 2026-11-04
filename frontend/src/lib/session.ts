"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError, Me } from "@/lib/api";

/** The logged-in user; without a session, the login page. */
export function useSession(): { me: Me | null; logout: () => Promise<void> } {
    const router = useRouter();
    const [me, setMe] = useState<Me | null>(null);

    useEffect(() => {
        api.me()
            .then(setMe)
            .catch((e) => {
                if (e instanceof ApiError && e.status === 401) router.replace("/login");
                else throw e;
            });
    }, [router]);

    const logout = useCallback(async () => {
        await api.logout();
        router.replace("/login");
    }, [router]);

    return { me, logout };
}

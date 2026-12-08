import { useCallback, useRef } from "react";

/** Guards against responses arriving out of order: each call starts a
 *  request and returns a check that stays true only while no later request
 *  has started. A list reloaded for one KB, then another, shows the other's,
 *  whichever answer comes last. */
export function useLatest(): () => () => boolean {
    const latest = useRef(0);
    return useCallback(() => {
        const n = ++latest.current;
        return () => n === latest.current;
    }, []);
}

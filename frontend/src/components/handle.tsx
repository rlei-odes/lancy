/** A passage's handle (S1). The paper theme sets it as a bracketed number, [1] (.handle in globals.css). */
export function Handle({ handle }: { handle: string }) {
    const number = /^S(\d+)$/.exec(handle)?.[1];
    if (!number) return <>{handle}</>;
    return (
        <span className="handle">
            <span className="handle-letter">S</span>
            {number}
        </span>
    );
}

const inbox = "/alerts-workspace";

export function alertLinkId(value: unknown): string | null {
    return typeof value === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value)
        ? value.toLowerCase() : null;
}

export function alertLinkPath(value: unknown): string {
    const id = alertLinkId(value);
    return id ? `${inbox}?alertId=${id}` : inbox;
}

/** Reconstruct only the fixed inbox route and its optional UUID across sign-in. */
export function alertReturnPath(value: unknown): string | null {
    if (value === inbox) return inbox;
    const prefix = inbox + "?alertId=";
    const id = typeof value === "string" && value.startsWith(prefix) ? alertLinkId(value.slice(prefix.length)) : null;
    return id ? alertLinkPath(id) : null;
}

export function alertAuthPath(route: "/auth/sign-in" | "/auth/two-factor" | "/pending-approval", value: unknown): string {
    const next = alertReturnPath(value);
    return next ? `${route}?next=${encodeURIComponent(next)}` : route;
}

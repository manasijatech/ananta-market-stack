import "server-only";

import { createHmac } from "node:crypto";

const identityFields = [
    "x-user-id", "x-user-email", "x-user-name", "x-workspace-id",
    "x-market-stack-session", "x-identity-forwarded-for"
] as const;

export function isInternalIdentityHeader(name: string): boolean {
    return name.startsWith("x-user-") || name.startsWith("x-identity-") ||
        name.startsWith("x-workspace-") || name === "x-market-stack-session";
}

export function signBackendIdentity(headers: Headers, method: string, target: URL): void {
    const secret = process.env.ANANTA_BACKEND_IDENTITY_SECRET ?? "";
    if (!headers.has("x-user-id") || secret.length < 32) return;

    const timestamp = String(Math.floor(Date.now() / 1000));
    const message = JSON.stringify([
        "v1", timestamp, method.toUpperCase(), target.pathname + target.search,
        ...identityFields.map((key) => headers.get(key) ?? "")
    ]);
    headers.set("x-identity-timestamp", timestamp);
    headers.set("x-identity-signature", createHmac("sha256", secret).update(message).digest("hex"));
}

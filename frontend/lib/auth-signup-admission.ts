import "server-only";

import { createHash, timingSafeEqual } from "node:crypto";
import type { AuthContext } from "better-auth";
import { APIError } from "better-auth/api";
import { getInternalApiBaseUrl } from "@/lib/runtime-config";

export const bootstrapClaim = "first-admin";

export async function authorizeSignup(adapter: Pick<AuthContext["adapter"], "findMany">, headers?: Headers) {
    let hasAdmin: boolean;
    try {
        const response = await fetch(`${getInternalApiBaseUrl()}/rbac/signup-status`, {
            cache: "no-store", redirect: "error", signal: AbortSignal.timeout(3000)
        });
        if (!response.ok) throw new Error();
        const payload = await response.json();
        if (typeof payload?.has_admin !== "boolean") throw new Error();
        hasAdmin = payload.has_admin;
    } catch {
        throw new APIError("SERVICE_UNAVAILABLE", { message: "Account setup is unavailable." });
    }
    if (hasAdmin) {
        if ((process.env.AUTH_SIGNUP_MODE ?? "open") === "open" && !headers?.has("x-ananta-bootstrap-token")) return false;
        throw new APIError("FORBIDDEN", { message: "Account creation is closed." });
    }
    const users = await adapter.findMany({ model: "user", select: ["id"], limit: 1 });
    if (users.length) throw new APIError("FORBIDDEN", { message: "The registered administrator must finish setup." });
    const supplied = headers?.get("x-ananta-bootstrap-token") ?? "";
    const expected = process.env.AUTH_BOOTSTRAP_TOKEN ?? "";
    const digest = (value: string) => createHash("sha256").update(value).digest();
    if (expected.length < 32 || supplied.length > 512 || !timingSafeEqual(digest(expected), digest(supplied))) {
        throw new APIError("FORBIDDEN", { message: "A valid administrator setup token is required." });
    }
    return true;
}

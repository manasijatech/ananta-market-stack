import "server-only";

import { alertAuthPath, alertReturnPath } from "@/lib/alert-link";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { resolvePostAuthRoute } from "@/service/actions/auth-routing";
import { getRbacMe } from "@/service/actions/rbac";
import type { RbacPrincipal } from "@/service/types/rbac";

/**
 * Returns the current Better Auth session or `null` when unauthenticated.
 */
export async function getServerSession() {
    return auth.api.getSession({
        headers: await headers()
    });
}

/**
 * Redirects unauthenticated visitors to the sign-in page.
 *
 * @returns The authenticated session (narrowed for TypeScript).
 */
export async function requireSession(next?: string | null) {
    const session = await getServerSession();

    if (!session?.user) {
        redirect(alertAuthPath("/auth/sign-in", alertReturnPath(next) ?? (await headers()).get("x-ananta-alert-return")));
    }

    return session;
}

/**
 * Redirects authenticated users to their RBAC-aware destination (`/broker-connections` or `/pending-approval`).
 * No-op when there is no session.
 */
export async function redirectIfAuthenticated(next?: string | null): Promise<void> {
    const session = await getServerSession();

    if (!session?.user) {
        return;
    }

    const route = await resolvePostAuthRoute(next).catch(() => alertAuthPath("/pending-approval", next));
    redirect(route);
}

/**
 * Ensures the caller has an active workspace principal.
 * Pending or disabled users are sent to `/pending-approval`.
 *
 * @returns RBAC principal when the workspace member is active.
 */
export async function requireActiveWorkspace(): Promise<RbacPrincipal> {
    await requireSession();
    const next = (await headers()).get("x-ananta-alert-return");
    const principal = await getRbacMe().catch(() => null);
    if (principal?.status !== "active") redirect(alertAuthPath("/pending-approval", next));
    if (principal.two_factor_setup_required) redirect(alertAuthPath("/auth/two-factor", next));
    return principal;
}

"use server";

import { alertAuthPath, alertReturnPath } from "@/lib/alert-link";
import { hasRbacPermission } from "@/lib/rbac";
import { getRbacMe, getSignupStatus } from "@/service/actions/rbac";
import { getBrokerAccounts, getSystemConfig } from "@/service/actions/broker";
import { firstIncompleteRequiredStep, getWorkspaceSetupReadiness, onboardingStepPath } from "@/lib/setup-readiness";

const MAX_ATTEMPTS = 5;
const BASE_DELAY_MS = 400;

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => {
        setTimeout(resolve, ms);
    });
}

/**
 * Resolves the sign-in entry route before any admin exists.
 */
export async function getUnauthenticatedAuthRoute(): Promise<"/auth/onboarding" | "/auth/sign-in"> {
    // Fail closed when the backend is unavailable. Treating an API failure as a
    // fresh install sends existing users to first-admin onboarding and invites a
    // duplicate signup that cannot be completed while the backend is offline.
    const signupStatus = await getSignupStatus().catch(() => ({ has_admin: true }));
    return signupStatus.has_admin ? "/auth/sign-in" : "/auth/onboarding";
}

/**
 * Determines where an authenticated user should land after sign-in.
 *
 * Retries RBAC lookups with backoff so a freshly created account can propagate.
 *
 * @throws When RBAC cannot be verified after all retry attempts.
 */
export async function resolvePostAuthRoute(next?: string | null): Promise<string> {
    let lastError: Error | null = null;

    for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt += 1) {
        try {
            const rbac = await getRbacMe();
            if (rbac.status !== "active") {
                return alertAuthPath("/pending-approval", next);
            }
            if (rbac.two_factor_setup_required) {
                return alertAuthPath("/auth/two-factor", next);
            }
            const destination = hasRbacPermission(rbac, "alerts.view")
                ? alertReturnPath(next) ?? "/broker-connections" : "/broker-connections";
            if (!rbac.is_admin) {
                return destination;
            }
            const [accounts, systemConfig] = await Promise.all([getBrokerAccounts(), getSystemConfig()]);
            const readiness = getWorkspaceSetupReadiness(accounts, systemConfig);
            return readiness.requiredReady ? destination : onboardingStepPath(firstIncompleteRequiredStep(readiness));
        } catch (error) {
            lastError = error instanceof Error ? error : new Error("Could not verify workspace access.");
            if (attempt < MAX_ATTEMPTS - 1) {
                await delay(BASE_DELAY_MS * (attempt + 1));
            }
        }
    }

    throw (
        lastError ??
        new Error(
            "Could not verify workspace access. Confirm the backend API is running and NEXT_PUBLIC_API_BASE_URL matches your backend port."
        )
    );
}

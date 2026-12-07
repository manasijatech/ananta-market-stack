import "server-only";

import { createHmac } from "node:crypto";
import { devResetLinksEnabled, storeDevPasswordResetLink } from "@/lib/dev-password-reset-links";

type ResetRequest = {
    user: { email: string; name?: string | null };
    url: string;
    token: string;
};

export function passwordResetDelivery() {
    const configuredUrl = process.env.AUTH_PASSWORD_RESET_WEBHOOK_URL?.trim();
    const secret = process.env.AUTH_PASSWORD_RESET_WEBHOOK_SECRET?.trim();
    if (!configuredUrl) {
        return devResetLinksEnabled()
            ? async ({ user, url }: ResetRequest) => storeDevPasswordResetLink(user.email, url)
            : undefined;
    }

    let deliveryUrl: URL;
    try {
        deliveryUrl = new URL(configuredUrl);
    } catch {
        throw new Error("Configure a valid password reset webhook URL.");
    }
    if (deliveryUrl.protocol !== "https:" || deliveryUrl.username || deliveryUrl.password || deliveryUrl.hash) {
        throw new Error("Configure an HTTPS password reset webhook without URL credentials or a fragment.");
    }
    if (!secret || secret.length < 32) {
        throw new Error("Configure a password reset webhook signing secret of at least 32 characters.");
    }

    return async ({ user, url, token }: ResetRequest) => {
        const body = JSON.stringify({ type: "password_reset", to: user.email, name: user.name, url, token });
        const timestamp = String(Math.floor(Date.now() / 1000));
        const signature = createHmac("sha256", secret).update(`${timestamp}.${body}`).digest("hex");
        try {
            const response = await fetch(deliveryUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Ananta-Timestamp": timestamp,
                    "X-Ananta-Signature": signature
                },
                body,
                redirect: "error",
                signal: AbortSignal.timeout(5000)
            });
            if (response.ok) return;
        } catch {
            // Delivery errors can contain URLs and transport configuration.
        }
        throw new Error("Password reset delivery failed.");
    };
}

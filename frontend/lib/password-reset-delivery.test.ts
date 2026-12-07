import { createHmac } from "node:crypto";
import { afterEach, expect, it, vi } from "vitest";
import { passwordResetDelivery } from "@/lib/password-reset-delivery";
import { devResetLinksEnabled } from "@/lib/dev-password-reset-links";

vi.mock("server-only", () => ({}));

afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
});

it("disables local reset access and email delivery in production without a webhook", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("AUTH_DEV_RESET_LINKS", "true");
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_URL", undefined);
    expect(devResetLinksEnabled()).toBe(false);
    expect(passwordResetDelivery()).toBeUndefined();
});

it("rejects an insecure destination and a webhook without a strong signing key", () => {
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_URL", "http://webhook.example.test/reset");
    expect(() => passwordResetDelivery()).toThrow("HTTPS");
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_URL", "https://webhook.example.test/reset");
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_SECRET", undefined);
    expect(() => passwordResetDelivery()).toThrow("signing secret");
});

it("authenticates the exact request body and protects transport errors", async () => {
    const secret = "a".repeat(40);
    const token = "synthetic-reset-token";
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_URL", "https://webhook.example.test/reset");
    vi.stubEnv("AUTH_PASSWORD_RESET_WEBHOOK_SECRET", secret);
    const fetchStub = vi.fn<typeof fetch>().mockRejectedValue(new Error(token));
    vi.stubGlobal("fetch", fetchStub);
    await expect(passwordResetDelivery()?.({
        user: { email: "fixture@example.test" }, url: `https://app.example.test/reset/${token}`, token
    })).rejects.toThrow(/^Password reset delivery failed\.$/);
    const [, init] = fetchStub.mock.calls[0];
    const headers = new Headers(init?.headers);
    const expected = createHmac("sha256", secret)
        .update(`${headers.get("X-Ananta-Timestamp")}.${init?.body}`).digest("hex");
    expect(headers.get("X-Ananta-Signature")).toBe(expected);
    expect(init?.redirect).toBe("error");
});

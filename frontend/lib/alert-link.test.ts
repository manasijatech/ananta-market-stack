import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";
import { proxy } from "../proxy";
import { alertLinkId, alertLinkPath, alertReturnPath } from "./alert-link";
import { resolvePostAuthRoute } from "@/service/actions/auth-routing";
import { getRbacMe } from "@/service/actions/rbac";

vi.mock("@/service/actions/rbac", () => ({ getRbacMe: vi.fn(), getSignupStatus: vi.fn() }));
vi.mock("@/service/actions/broker", () => ({ getBrokerAccounts: vi.fn(), getSystemConfig: vi.fn() }));

const id = "ca0bad00-0123-4567-89ab-aaaaaaaaaaaa";
const report = alertLinkPath(id);
const member = {
    user_id: "user", workspace: { id: "workspace", name: "Test" }, role: "viewer",
    is_admin: false, status: "active", permissions: ["alerts.view"]
};

describe("desktop alert sign-in", () => {
    it("returns an active reader to the specific report after sign-in", async () => {
        const request = new NextRequest("https://workspace.test" + report + "&unrelated=unused");
        const destination = new URL(proxy(request).headers.get("location")!);
        expect(destination.pathname).toBe("/auth/sign-in");
        expect(destination.searchParams.get("next")).toBe(report);
        vi.mocked(getRbacMe).mockResolvedValue(member);
        expect(await resolvePostAuthRoute(destination.searchParams.get("next"))).toBe(report);
    });

    it("requires active membership and the alerts permission", async () => {
        vi.mocked(getRbacMe).mockResolvedValue({ ...member, status: "pending" });
        expect(await resolvePostAuthRoute(report)).toBe("/pending-approval?next=" + encodeURIComponent(report));
        vi.mocked(getRbacMe).mockResolvedValue({ ...member, permissions: [] });
        expect(await resolvePostAuthRoute(report)).toBe("/broker-connections");
    });

    it.each(["/watchlists?alertId=" + id, "/alerts-workspace?alertId=stream", report + "&alertId=" + id])("isolates %s", path => {
        const location = proxy(new NextRequest("https://workspace.test" + path)).headers.get("location");
        const target = new URL(location!);
        expect(target.pathname).toBe("/auth/sign-in");
        expect(target.searchParams.get("next")).toBe(path.startsWith("/alerts-workspace") ? "/alerts-workspace" : null);
    });

    it("revalidates the carried ID and never treats it as a URL", () => {
        expect(alertReturnPath(report + "&next=https://example.test")).toBeNull();
        expect(alertReturnPath("/alerts-workspace")).toBe("/alerts-workspace");
        expect(alertLinkId(["stream"])).toBeNull();
        expect(alertLinkPath("https://example.test")).toBe("/alerts-workspace");
    });
});

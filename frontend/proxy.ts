import { alertAuthPath, alertLinkId, alertLinkPath, alertReturnPath } from "./lib/alert-link";
import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";

/** Better Auth session cookie names (plain and secure variants). */
const SESSION_COOKIE_NAMES = [
    "ananta-market-stack.session_token",
    "__Secure-ananta-market-stack.session_token",
    "ananta-market-stack-session_token",
    "__Secure-ananta-market-stack-session_token",
    "ananta-market-stack.session_data",
    "__Secure-ananta-market-stack.session_data"
] as const;

/** Routes that require a session cookie before the request reaches the app. */
const PROTECTED_PREFIXES = [
    "/dashboard",
    "/broker-connections",
    "/watchlists",
    "/market-intelligence",
    "/heatmap",
    "/chat",
    "/broker-chat",
    "/adaptive-workspace",
    "/alerts-workspace",
    "/settings",
    "/llm-usage",
    "/onboarding",
    "/docs",
    "/system-config",
    "/alert-channels"
] as const;

const AUTH_ROUTES = ["/auth/sign-in", "/auth/sign-up", "/auth/onboarding"] as const;

function hasSessionCookie(request: NextRequest): boolean {
    return SESSION_COOKIE_NAMES.some((name) => Boolean(request.cookies.get(name)?.value)) ||
        [...request.cookies.getAll()].some((cookie) =>
            cookie.name.startsWith("ananta-market-stack.session_token.") ||
            cookie.name.startsWith("__Secure-ananta-market-stack.session_token.") ||
            cookie.name.startsWith("ananta-market-stack.session_data.") ||
            cookie.name.startsWith("__Secure-ananta-market-stack.session_data.")
        );
}

function isProtectedRoute(pathname: string): boolean {
    return PROTECTED_PREFIXES.some(
        (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
    );
}

function redirectTo(request: NextRequest, pathname: string): NextResponse {
    return NextResponse.redirect(new URL(pathname, request.url));
}

/**
 * Edge proxy for coarse session routing.
 *
 * RBAC-aware redirects (active vs pending) are handled in server components via requireActiveWorkspace.
 */
export function proxy(request: NextRequest): NextResponse {
    const { pathname } = request.nextUrl;
    const hasSession = hasSessionCookie(request);

    const ids = request.nextUrl.searchParams.getAll("alertId");
    const alertId = ids.length === 1 ? alertLinkId(ids[0]) : null;

    const next = pathname === "/alerts-workspace" ? alertLinkPath(alertId) : null;

    if (pathname === "/") {
        return redirectTo(request, hasSession ? "/broker-connections" : "/auth/sign-in");
    }

    if (!hasSession && isProtectedRoute(pathname)) {
        return redirectTo(request, alertAuthPath("/auth/sign-in", next));
    }

    if (pathname === "/pending-approval") {
        return hasSession ? NextResponse.next() : redirectTo(request, alertAuthPath("/auth/sign-in", request.nextUrl.searchParams.get("next")));
    }

    if (pathname === "/auth/sign-in" && alertReturnPath(request.nextUrl.searchParams.get("next"))) {
        // Verify even a stale cookie in the page before deciding where to send the user.
        return NextResponse.next();
    }
    if (hasSession && AUTH_ROUTES.includes(pathname as (typeof AUTH_ROUTES)[number])) {
        return redirectTo(request, "/broker-connections");
    }

    const headers = new Headers(request.headers);
    headers.delete("x-ananta-alert-return");
    if (next) headers.set("x-ananta-alert-return", next);
    return NextResponse.next({ request: { headers } });
}

export const config = {
    matcher: [
        "/",
        "/pending-approval",
        "/auth/sign-in",
        "/auth/sign-up",
        "/auth/onboarding",
        "/onboarding",
        "/dashboard/:path*",
        "/broker-connections/:path*",
        "/watchlists/:path*",
        "/market-intelligence/:path*",
        "/heatmap/:path*",
        "/chat",
        "/chat/:path*",
        "/broker-chat",
        "/broker-chat/:path*",
        "/adaptive-workspace",
        "/adaptive-workspace/:path*",
        "/alerts-workspace/:path*",
        "/settings/:path*",
        "/llm-usage/:path*",
        "/onboarding/:path*",
        "/docs/:path*",
        "/system-config/:path*",
        "/alert-channels/:path*"
    ]
};

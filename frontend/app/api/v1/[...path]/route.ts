import { NextRequest } from "next/server";
import { isInternalIdentityHeader, signBackendIdentity } from "@/lib/backend-identity";
import { getAuthenticatedBackendHeaders } from "@/lib/fastapi";
import { getInternalApiBaseUrl, getPublicAppUrl } from "@/lib/runtime-config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

type RouteContext = {
    params: Promise<{ path?: string[] }>;
};

const BODYLESS_METHODS = new Set(["GET", "HEAD"]);
const HOP_BY_HOP_HEADERS = new Set([
    "connection",
    "content-length",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade"
]);

function shouldForwardHeader(name: string): boolean {
    return !HOP_BY_HOP_HEADERS.has(name.toLowerCase());
}

async function proxyApiRequest(request: NextRequest, context: RouteContext): Promise<Response> {
    const { path = [] } = await context.params;
    const requestUrl = new URL(request.url);
    const targetUrl = new URL(`${getInternalApiBaseUrl()}/${path.map(encodeURIComponent).join("/")}`);
    targetUrl.search = requestUrl.search;

    const isDesktop = path[0] === "desktop-audio";
    const isDesktopRelease = isDesktop && path[1] === "releases";
    const headers = await getAuthenticatedBackendHeaders();
    if (headers.has("x-user-id") && !BODYLESS_METHODS.has(request.method)) {
        const origin = request.headers.get("origin");
        const trustedOrigins = [
            getPublicAppUrl(), process.env.BETTER_AUTH_URL,
            ...(process.env.BETTER_AUTH_TRUSTED_ORIGINS ?? "").split(",")
        ].map((value) => value?.trim().replace(/\/+$/, ""));
        if ((origin && !trustedOrigins.includes(origin)) || request.headers.get("sec-fetch-site") === "cross-site") {
            return Response.json({ detail: "Origin not allowed." }, { status: 403 });
        }
    }
    request.headers.forEach((value, key) => {
        const name = key.toLowerCase();
        if (isInternalIdentityHeader(name) || name.startsWith("x-forwarded-") ||
            name === "host" || name === "cookie" || (!isDesktop && name === "authorization")) return;
        if (isDesktopRelease && !["accept", "range", "if-none-match"].includes(name)) return;
        if (shouldForwardHeader(key)) {
            headers.set(key, value);
        }
    });
    if (BODYLESS_METHODS.has(request.method) && !request.headers.has("content-type")) {
        headers.delete("content-type");
    }

    signBackendIdentity(headers, request.method, targetUrl);
    const upstream = await fetch(targetUrl, {
        method: request.method,
        headers,
        body: BODYLESS_METHODS.has(request.method) ? undefined : await request.arrayBuffer(),
        cache: "no-store",
        redirect: "manual",
        signal: request.signal
    });

    const responseHeaders = new Headers();
    upstream.headers.forEach((value, key) => {
        if (shouldForwardHeader(key)) {
            responseHeaders.set(key, value);
        }
    });

    return new Response(request.method === "HEAD" ? null : upstream.body, {
        status: upstream.status,
        statusText: upstream.statusText,
        headers: responseHeaders
    });
}

export function GET(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function HEAD(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function OPTIONS(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function POST(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function PUT(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function PATCH(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

export function DELETE(request: NextRequest, context: RouteContext): Promise<Response> {
    return proxyApiRequest(request, context);
}

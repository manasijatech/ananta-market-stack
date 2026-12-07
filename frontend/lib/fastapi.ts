import "server-only";

import { headers } from "next/headers";
import { cache } from "react";
import { auth } from "@/lib/auth";
import { isInternalIdentityHeader, signBackendIdentity } from "@/lib/backend-identity";
import { getInternalApiBaseUrl } from "@/lib/runtime-config";

function fetchBackend(path: string, init: RequestInit): Promise<Response> {
    const target = new URL(`${getInternalApiBaseUrl()}${path}`);
    const headers = new Headers(init.headers);
    signBackendIdentity(headers, init.method ?? "GET", target);
    return fetch(target, { ...init, headers, redirect: "manual" });
}

/**
 * Builds headers for authenticated FastAPI requests.
 *
 * Forwards user identity and session headers when a session exists.
 */
export async function getBackendHeadersForRequest(incoming: Headers): Promise<Headers> {
    const session = await auth.api.getSession({
        headers: incoming
    });

    const requestHeaders = new Headers();
    requestHeaders.set("content-type", "application/json");

    if (session?.user) {
        requestHeaders.set("X-User-Id", session.user.id);
    }

    if (session?.session?.token) {
        requestHeaders.set("X-Market-Stack-Session", session.session.token);
    }

    return requestHeaders;
}

const getRequestAuthenticatedBackendHeaders = cache(async () => getBackendHeadersForRequest(new Headers(await headers())));

export async function getAuthenticatedBackendHeaders(): Promise<Headers> {
    return new Headers(await getRequestAuthenticatedBackendHeaders());
}

/**
 * Proxies a request to the internal FastAPI backend with session headers attached.
 *
 * @param path - API path (e.g. `/rbac/me`).
 */
export async function fetchFastApi(path: string, init: RequestInit = {}): Promise<Response> {
    const authHeaders = await getAuthenticatedBackendHeaders();
    return fetchFastApiWithHeaders(path, authHeaders, init);
}

export async function fetchFastApiWithHeaders(
    path: string,
    authenticatedHeaders: Headers,
    init: RequestInit = {}
): Promise<Response> {
    const authHeaders = new Headers(authenticatedHeaders);
    const headersFromInit = new Headers(init.headers);

    headersFromInit.forEach((value, key) => {
        if (!isInternalIdentityHeader(key)) authHeaders.set(key, value);
    });

    return fetchBackend(path, {
        ...init,
        headers: authHeaders,
        cache: init.cache ?? "no-store"
    });
}

export async function fetchFastApiPublic(path: string, init: RequestInit = {}): Promise<Response> {
    return fetchFastApiWithHeaders(path, new Headers(), init);
}

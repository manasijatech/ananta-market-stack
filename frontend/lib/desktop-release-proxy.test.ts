import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET, POST } from "@/app/api/v1/[...path]/route";
import { getAuthenticatedBackendHeaders } from "@/lib/fastapi";

vi.mock("server-only", () => ({}));

vi.mock("@/lib/fastapi", () => ({
    getAuthenticatedBackendHeaders: vi.fn()
}));

const web = "http://localhost:3000/api/v1";
const backend = "http://backend:8000/api/v1";
const fetchUpstream = vi.fn<typeof fetch>();

function request(path: string, init?: ConstructorParameters<typeof NextRequest>[1]) {
    return new NextRequest(`${web}/${path}`, init);
}

function route(path: string) {
    return { params: Promise.resolve({ path: path.split("/") }) };
}

beforeEach(() => {
    fetchUpstream.mockReset();
    vi.stubGlobal("fetch", fetchUpstream);
    vi.stubEnv("MARKET_STACK_API_INTERNAL_URL", backend);
    vi.mocked(getAuthenticatedBackendHeaders).mockImplementation(async () => new Headers());
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
});

describe("desktop companion HTTP proxy", () => {
    it("preserves the partial installer response for a signed-in member", async () => {
        const name = "Ananta-Desktop-0.1.0-linux-x86_64.AppImage";
        const path = `desktop-audio/releases/0.1.0/${name}`;
        const bytes = new Uint8Array([42, 43, 44, 45]);
        const headers = {
            "accept-ranges": "bytes",
            "cache-control": "private, max-age=86400",
            "content-disposition": `attachment; filename="${name}"`,
            "content-range": "bytes 16-19/128",
            "content-type": "application/octet-stream",
            "x-content-type-options": "nosniff"
        };
        vi.mocked(getAuthenticatedBackendHeaders).mockResolvedValueOnce(new Headers({
            "X-User-Id": "viewer",
            "X-Market-Stack-Session": "viewer-session"
        }));
        fetchUpstream.mockResolvedValueOnce(new Response(bytes, { status: 206, headers }));

        const response = await GET(request(path, { headers: { Range: "bytes=16-19" } }), route(path));

        const [target, upstream] = fetchUpstream.mock.calls[0];
        expect(target.toString()).toBe(`${backend}/${path}`);
        expect(new Headers(upstream?.headers).get("Range")).toBe("bytes=16-19");
        expect(new Headers(upstream?.headers).get("X-User-Id")).toBe("viewer");
        expect(response.status).toBe(206);
        for (const [name, value] of Object.entries(headers)) {
            expect(response.headers.get(name)).toBe(value);
        }
        expect(new Uint8Array(await response.arrayBuffer())).toEqual(bytes);
    });

    it("forwards native pairing without an Origin or session cookie", async () => {
        const path = "desktop-audio/pairing/complete";
        const body = { pairing_id: "pairing", secret: "pairing-secret", label: "Test Desktop" };
        fetchUpstream.mockResolvedValueOnce(Response.json({ device_id: "device", device_token: "device-token" }));

        const response = await POST(request(path, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify(body)
        }), route(path));

        const [target, upstream] = fetchUpstream.mock.calls[0];
        expect(target.toString()).toBe(`${backend}/${path}`);
        expect(upstream?.method).toBe("POST");
        const headers = new Headers(upstream?.headers);
        expect(headers.get("content-type")).toBe("application/json");
        expect(headers.has("origin")).toBe(false);
        expect(headers.has("cookie")).toBe(false);
        expect(new TextDecoder().decode(upstream?.body as ArrayBuffer)).toBe(JSON.stringify(body));
        expect(await response.json()).toEqual({ device_id: "device", device_token: "device-token" });
    });

    it("derives desktop member identity from the session", async () => {
        const path = "desktop-audio/pairing/start";
        vi.mocked(getAuthenticatedBackendHeaders).mockResolvedValueOnce(new Headers({ "x-user-id": "viewer" }));
        fetchUpstream.mockResolvedValueOnce(Response.json({}));

        await POST(request(path, {
            method: "POST",
            headers: { "x-user-id": "other-user", "x-market-stack-session": "client-supplied" },
            body: "{}"
        }), route(path));

        const headers = new Headers(fetchUpstream.mock.calls[0][1]?.headers);
        expect(headers.get("x-user-id")).toBe("viewer");
        expect(headers.has("x-market-stack-session")).toBe(false);
    });

    it.each(["pending", "releases/channel.json"])("forwards the device bearer to %s", async (routeName) => {
        const path = `desktop-audio/devices/current/${routeName}`;
        const result = routeName === "pending" ? [] : { payload: "signed-payload", signature: "signature" };
        fetchUpstream.mockResolvedValueOnce(Response.json(result));

        const response = await GET(request(path, {
            headers: { Authorization: "Bearer device-token" }
        }), route(path));

        const [target, upstream] = fetchUpstream.mock.calls[0];
        expect(target.toString()).toBe(`${backend}/${path}`);
        const headers = new Headers(upstream?.headers);
        expect(headers.get("authorization")).toBe("Bearer device-token");
        expect(headers.has("origin")).toBe(false);
        expect(headers.has("cookie")).toBe(false);
        expect(await response.json()).toEqual(result);
    });
});

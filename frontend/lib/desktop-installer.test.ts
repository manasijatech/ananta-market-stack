import type { NextApiRequest, NextApiResponse } from "next";
import { createServer, type Server } from "node:http";
import { once } from "node:events";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { desktopInstaller } from "./desktop-installer";

const mocks = vi.hoisted(() => ({ auth: vi.fn(), fetch: vi.fn<typeof fetch>() }));
vi.mock("server-only", () => ({}));

vi.mock("@/lib/fastapi", () => ({ getBackendHeadersForRequest: mocks.auth }));

const VERSION = "0.1.0";
const NAME = "Ananta-Desktop-0.1.0-linux-x86_64.AppImage";
const wireFetch = globalThis.fetch;
let server: Server;
let url: string;

beforeEach(async () => {
    mocks.auth.mockReset().mockResolvedValue(new Headers({ "x-user-id": "viewer" }));
    mocks.fetch.mockReset();
    vi.stubGlobal("fetch", mocks.fetch);
    vi.stubEnv("MARKET_STACK_API_INTERNAL_URL", "http://backend:8000/api/v1");
    const member = desktopInstaller(false);
    const device = desktopInstaller(true);
    server = createServer((req, res) => {
        const request = Object.assign(req, {
            query: { version: VERSION, name: NAME }, cookies: {}, body: undefined, env: process.env
        }) as NextApiRequest;
        const handler = req.url === "/device" ? device : member;
        void handler(request, res as NextApiResponse);
    });
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Expected a loopback TCP listener");
    url = `http://127.0.0.1:${address.port}`;
});

afterEach(async () => {
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
});

it.each([
    ["member", "GET", 200, null, "4"],
    ["member", "GET", 206, null, "4"],
    ["member", "HEAD", 200, null, "4"],
    ["device", "GET", 200, "identity", "4"],
    ["device", "HEAD", 206, null, "4"],
    ["device", "GET", 200, "gzip", null],
    ["device", "GET", 401, null, null],
    ["member", "GET", 416, null, null]
] as const)("streams %s %s %s (%s) with safe byte count %s", async (scope, method, status, encoding, length) => {
    const headers = new Headers({
        "content-type": "application/octet-stream",
        "content-length": encoding === "gzip" ? "128" : "4"
    });
    if (encoding) headers.set("content-encoding", encoding);
    if (status === 206) headers.set("content-range", "bytes 32-35/128");
    mocks.fetch.mockResolvedValueOnce(new Response(method === "HEAD" ? null : "data", { status, headers }));

    const response = await wireFetch(`${url}/${scope}`, {
        method,
        headers: { Authorization: "Bearer device-token", Cookie: "session=browser", Range: "bytes=32-35" }
    });

    const prefix = scope === "device" ? "devices/current/" : "";
    const [target, init] = mocks.fetch.mock.calls[0];
    const sent = new Headers(init?.headers);
    expect(String(target)).toBe(`http://backend:8000/api/v1/desktop-audio/${prefix}releases/${VERSION}/${NAME}`);
    expect(sent.get("range")).toBe("bytes=32-35");
    expect(sent.get("accept-encoding")).toBe("identity");
    expect(sent.get("cookie")).toBeNull();
    if (scope === "device") {
        expect(mocks.auth).not.toHaveBeenCalled();
        expect(sent.get("authorization")).toBe("Bearer device-token");
    } else {
        expect(mocks.auth.mock.calls[0][0].get("cookie")).toBe("session=browser");
        expect(sent.get("x-user-id")).toBe("viewer");
        expect(sent.get("authorization")).toBeNull();
    }

    expect(response.status).toBe(status);
    expect(response.headers.get("content-length")).toBe(length);
    expect(response.headers.get("content-encoding")).toBeNull();
    expect(response.headers.get("content-range")).toBe(status === 206 ? "bytes 32-35/128" : null);
    expect(await response.text()).toBe(method === "HEAD" ? "" : "data");
});

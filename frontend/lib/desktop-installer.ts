import type { NextApiRequest, NextApiResponse } from "next";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { signBackendIdentity } from "@/lib/backend-identity";
import { getBackendHeadersForRequest } from "@/lib/fastapi";
import { getInternalApiBaseUrl } from "@/lib/runtime-config";

const REQUEST_HEADERS = ["accept", "if-none-match", "if-range", "range"];
const RESPONSE_HEADERS = [
    "accept-ranges", "cache-control", "content-disposition", "content-range",
    "content-type", "etag", "last-modified", "vary", "www-authenticate", "x-content-type-options"
];

// Next's App Router strips Content-Length from web Responses. Use the Node
// response only for installer files so Electron can report download progress.
export function desktopInstaller(device: boolean) {
    return async (req: NextApiRequest, res: NextApiResponse): Promise<void> => {
        if (req.method !== "GET" && req.method !== "HEAD") {
            res.setHeader("Allow", "GET, HEAD");
            res.status(405).end();
            return;
        }

        const { version, name } = req.query;
        if (typeof version !== "string" || !/^\d+\.\d+\.\d+$/.test(version) ||
            typeof name !== "string" || !/^Ananta-Desktop-[A-Za-z0-9._-]+$/.test(name)) {
            res.status(404).end();
            return;
        }

        const abort = new AbortController();
        const onClose = () => abort.abort();
        res.once("close", onClose);

        try {
            const incoming = new Headers();
            for (let i = 0; i < req.rawHeaders.length; i += 2) {
                incoming.append(req.rawHeaders[i], req.rawHeaders[i + 1]);
            }
            const headers = device ? new Headers() : await getBackendHeadersForRequest(incoming);
            headers.delete("content-type");
            for (const name of REQUEST_HEADERS) {
                const value = incoming.get(name);
                if (value) headers.set(name, value);
            }
            const bearer = incoming.get("authorization");
            if (device && bearer) headers.set("authorization", bearer);
            headers.set("accept-encoding", "identity");

            const prefix = device ? "devices/current/" : "";
            const target = new URL(`${getInternalApiBaseUrl()}/desktop-audio/${prefix}releases/${version}/${name}`);
            signBackendIdentity(headers, req.method, target);
            const upstream = await fetch(target, {
                method: req.method, headers, redirect: "manual", cache: "no-store", signal: abort.signal
            });

            res.statusCode = upstream.status;
            for (const name of RESPONSE_HEADERS) {
                const value = upstream.headers.get(name);
                if (value !== null) res.setHeader(name, value);
            }
            // Fetch may decode an upstream response despite the identity request.
            const encoding = upstream.headers.get("content-encoding")?.trim().toLowerCase();
            const length = upstream.headers.get("content-length");
            if ((upstream.status === 200 || upstream.status === 206) &&
                (!encoding || encoding === "identity") && length) {
                res.setHeader("content-length", length);
            }

            if (req.method === "HEAD" || !upstream.body) {
                res.end();
            } else {
                await pipeline(Readable.fromWeb(upstream.body as Parameters<typeof Readable.fromWeb>[0]), res);
            }
        } catch {
            if (!res.headersSent && !res.destroyed) {
                res.status(502).json({ detail: "Could not reach the API." });
            } else {
                res.destroy();
            }
        } finally {
            res.off("close", onClose);
        }
    };
}

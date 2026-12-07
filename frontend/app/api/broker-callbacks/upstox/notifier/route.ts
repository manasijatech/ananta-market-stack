import { NextRequest, NextResponse } from "next/server";
import { getInternalApiBaseUrl } from "@/lib/runtime-config";

export async function POST(request: NextRequest) {
    const input = request.body?.getReader();
    if (!input) return NextResponse.json({ ok: false }, { status: 400 });
    const body = new Uint8Array(16_384);
    let length = 0;
    for (;;) {
        const { value, done } = await input.read();
        if (done) break;
        if (length + value.length > body.length) {
            await input.cancel();
            return NextResponse.json({ ok: false }, { status: 413 });
        }
        body.set(value, length);
        length += value.length;
    }

    const response = await fetch(`${getInternalApiBaseUrl()}/broker-accounts/sessions/upstox/notifier`, {
        method: "POST",
        headers: {
            "content-type": "application/json"
        },
        body: body.subarray(0, length),
        redirect: "error",
        signal: AbortSignal.timeout(10000),
        cache: "no-store"
    });

    const text = await response.text();
    const contentType = response.headers.get("content-type") || "application/json";

    return new NextResponse(text, {
        status: response.status,
        headers: {
            "content-type": contentType
        }
    });
}

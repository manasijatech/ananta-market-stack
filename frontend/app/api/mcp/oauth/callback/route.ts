import { NextResponse, type NextRequest } from "next/server";
import { fetchFastApi } from "@/lib/fastapi";
import { getPublicAppUrl } from "@/lib/runtime-config";

export async function GET(request: NextRequest) {
    const url = new URL(request.url);
    const code = url.searchParams.get("code");
    const state = url.searchParams.get("state");
    const oauthError = url.searchParams.get("error");
    const redirectUrl = new URL("/settings", getPublicAppUrl());
    redirectUrl.hash = "mcp";

    if (oauthError) {
        redirectUrl.searchParams.set("mcp_auth", "error");
        redirectUrl.searchParams.set("message", "The authorization server rejected the request.");
        return NextResponse.redirect(redirectUrl);
    }

    if (!code || !state) {
        redirectUrl.searchParams.set("mcp_auth", "error");
        redirectUrl.searchParams.set("message", "The MCP authorization server did not return code and state.");
        return NextResponse.redirect(redirectUrl);
    }

    const response = await fetchFastApi("/system-config/mcp/oauth/complete", {
        method: "POST",
        body: JSON.stringify({ code, state })
    });

    if (!response.ok) {
        redirectUrl.searchParams.set("mcp_auth", "error");
        redirectUrl.searchParams.set("message", "Could not complete MCP authentication. Restart from Settings.");
        return NextResponse.redirect(redirectUrl);
    }

    redirectUrl.searchParams.set("mcp_auth", "success");
    return NextResponse.redirect(redirectUrl);
}

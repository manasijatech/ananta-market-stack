import { auth, confirmAuthenticatorRecovery } from "@/lib/auth";
import { getPublicAppUrl } from "@/lib/runtime-config";

export async function POST(request: Request) {
    const origin = request.headers.get("origin");
    const trusted = [getPublicAppUrl(), process.env.BETTER_AUTH_URL, ...(process.env.BETTER_AUTH_TRUSTED_ORIGINS ?? "").split(",")];
    if (!origin || !trusted.some((candidate) => candidate?.trim().replace(/\/+$/, "") === origin)) {
        return Response.json({ detail: "Origin not allowed." }, { status: 403 });
    }
    const current = await auth.api.getSession({ headers: request.headers });
    if (!current?.user || !confirmAuthenticatorRecovery(current.user.id, current.session.token)) {
        return Response.json({ detail: "Verify the authenticator first." }, { status: 403 });
    }
    return new Response(null, { status: 204 });
}

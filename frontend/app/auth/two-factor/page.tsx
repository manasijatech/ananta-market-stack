import { AuthSplitLayout } from "@/components/auth/auth-split-layout";
import { AuthenticatorForm } from "@/components/auth/authenticator-form";
import { alertReturnPath } from "@/lib/alert-link";
import { getServerSession } from "@/lib/auth-guards";

export default async function AuthenticatorPage({ searchParams }: { searchParams: Promise<{ next?: string }> }) {
    const [session, params] = await Promise.all([getServerSession(), searchParams]);
    return (
        <AuthSplitLayout>
            <AuthenticatorForm
                challenge={!session}
                enrolled={Boolean(session?.user.twoFactorEnabled)}
                next={alertReturnPath(params.next)}
            />
        </AuthSplitLayout>
    );
}

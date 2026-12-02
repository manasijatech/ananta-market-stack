import { alertReturnPath } from "@/lib/alert-link";
import { AuthSignInView } from "@/components/auth/auth-views";
import { AuthSplitLayout } from "@/components/auth/auth-split-layout";
import { redirect } from "next/navigation";
import { redirectIfAuthenticated } from "@/lib/auth-guards";
import { getSignupStatus } from "@/service/actions/rbac";

export default async function SignInPage({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
    const next = alertReturnPath((await searchParams).next);
    await redirectIfAuthenticated(next);

    const signupStatus = await getSignupStatus().catch(() => ({ has_admin: true }));

    if (!signupStatus.has_admin) {
        redirect("/auth/onboarding");
    }

    return (
        <AuthSplitLayout>
            <AuthSignInView next={next} />
        </AuthSplitLayout>
    );
}

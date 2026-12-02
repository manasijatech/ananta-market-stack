import { alertReturnPath } from "@/lib/alert-link";
import { redirect } from "next/navigation";
import { requireSession } from "@/lib/auth-guards";
import { resolvePostAuthRoute } from "@/service/actions/auth-routing";
import { PendingApprovalView } from "./pending-approval-view";

/** Gate for users with a valid session but inactive RBAC status. */
export default async function PendingApprovalPage({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
    const next = alertReturnPath((await searchParams).next);
    await requireSession(next);

    const route = await resolvePostAuthRoute(next).catch(() => null);
    if (route && route.split("?")[0] !== "/pending-approval") redirect(route);

    return <PendingApprovalView next={next} />;
}

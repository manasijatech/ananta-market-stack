import { redirect } from "next/navigation";

export default async function AlertSubscriptionsPage() {
    redirect("/settings?section=live-subscriptions");
}

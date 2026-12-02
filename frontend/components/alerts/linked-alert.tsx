import { Suspense } from "react";
import Link from "next/link";
import { alertLinkId, alertLinkPath } from "@/lib/alert-link";
import { formatIstDateTime } from "@/lib/datetime";
import { typography } from "@/lib/typography";
import { getAlertNotification, getAlertNotifications } from "@/service/actions/alerts";
import { MarkAlertReadButton } from "./alert-history-list";
import { AlertLlmMarkdown } from "./llm-output-markdown";

async function RelatedAlerts({ id, workflowId }: { id: string; workflowId: string }) {
    const recent = await getAlertNotifications({ workflow_id: workflowId, limit: 6 }).catch(() => []);
    const siblings = recent.filter(item => item.id !== id).slice(0, 5);
    if (!siblings.length) return null;
    return <section className="grid gap-2 border-t pt-4">
        <h3 className="type-label">Recent alerts from this workflow</h3>
        {siblings.map(item => (
            <Link key={item.id} className="text-sm hover:underline" href={alertLinkPath(item.id)}>
                {item.title} · {formatIstDateTime(item.created_at)}
            </Link>
        ))}
    </section>;
}

export async function LinkedAlert({ id }: { id: string | null }) {
    const inbox = <Link className="type-help w-fit underline underline-offset-4" href="/alerts-workspace">Alert inbox</Link>;
    let notification;
    try {
        notification = id ? await getAlertNotification(id) : null;
    } catch {
        return <section className="grid gap-3">
            {inbox}
            <p role="status">The alert could not be loaded.</p>
            <a className="w-fit text-sm underline" href={alertLinkPath(id)}>Try again</a>
        </section>;
    }
    if (!notification) {
        return <section className="grid gap-3">
            {inbox}
            <p role="status">{id ? "This alert is unavailable. Check that you are signed in to the workspace that sent it." : "This alert link is invalid."}</p>
        </section>;
    }
    const workflowId = alertLinkId(notification.workflow_id);
    const analysis = notification.payload.llm_analysis;
    const report = analysis && typeof analysis === "object" && "output" in analysis && typeof analysis.output === "string" ? analysis.output : "";
    return <article className="mx-auto grid w-full max-w-3xl gap-5">
        {inbox}
        <header className="space-y-2">
            <h2 className={typography.h3}>{notification.title}</h2>
            <p className="type-meta">{[notification.symbol, notification.exchange, notification.level, formatIstDateTime(notification.created_at)].filter(Boolean).join(" · ")}</p>
        </header>
        <AlertLlmMarkdown>{notification.message}</AlertLlmMarkdown>
        {report && !notification.message.includes(report) ? <AlertLlmMarkdown>{report}</AlertLlmMarkdown> : null}
        {!notification.is_read ? <MarkAlertReadButton key={notification.id} id={notification.id} /> : null}
        {workflowId ? <>
            <Link className="type-help w-fit underline underline-offset-4" href={`/alerts-workspace/workflows/${workflowId}`}>View workflow</Link>
            <Suspense fallback={null}><RelatedAlerts id={notification.id} workflowId={workflowId} /></Suspense>
        </> : null}
    </article>;
}

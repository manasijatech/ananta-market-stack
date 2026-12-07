import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { getAlertNotification } from "@/service/actions/alerts";
import type { AlertNotification } from "@/service/types/alerts";
import { LinkedAlert } from "./linked-alert";

vi.mock("@/service/actions/alerts", () => ({ getAlertNotification: vi.fn(), getAlertNotifications: vi.fn() }));
vi.mock("./alert-history-list", () => ({ MarkAlertReadButton: () => null }));
vi.mock("./llm-output-markdown", () => ({ AlertLlmMarkdown: ({ children }: { children: string }) => children }));
vi.stubGlobal("React", React);
const id = "ca0bad00-0123-4567-89ab-aaaaaaaaaaaa";

afterEach(() => vi.clearAllMocks());

it("shows the exact historical report with no surviving workflow or audio asset", async () => {
    vi.mocked(getAlertNotification).mockResolvedValue({
        id, user_id: "owner", title: "Historical alert", message: "Saved message", created_at: "2026-01-01",
        level: "info", status: "new", channels: ["desktop_audio"], is_read: true,
        payload: { llm_analysis: { output: "Historical evidence" } }
    } satisfies AlertNotification);
    const html = renderToStaticMarkup(await LinkedAlert({ id }));
    expect(html).toContain("Historical alert");
    expect(html).toContain("Saved message");
    expect(html).toContain("Historical evidence");
    expect(html).not.toContain("View workflow");
    expect(getAlertNotification).toHaveBeenCalledExactlyOnceWith(id);
});

it("distinguishes an unavailable report, a temporary service error, and an invalid link", async () => {
    vi.mocked(getAlertNotification).mockResolvedValueOnce(null).mockRejectedValueOnce(new Error("offline"));
    expect(renderToStaticMarkup(await LinkedAlert({ id }))).toContain("This alert is unavailable.");
    expect(renderToStaticMarkup(await LinkedAlert({ id }))).toContain("Try again");
    expect(renderToStaticMarkup(await LinkedAlert({ id: null }))).toContain("This alert link is invalid.");
    expect(getAlertNotification).toHaveBeenCalledTimes(2);
});

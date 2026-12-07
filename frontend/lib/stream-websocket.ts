"use client";

export async function connectMemberStream(url: string | URL, ticketPath: string, signal?: AbortSignal): Promise<WebSocket> {
    const response = await fetch(`/api/v1/${ticketPath}`, { method: "POST", cache: "no-store", signal });
    if (!response.ok) throw new Error("Could not authorize the live connection.");
    const { ticket } = (await response.json()) as { ticket?: string };
    if (!ticket || typeof ticket !== "string") throw new Error("Live connection credential is unavailable.");
    signal?.throwIfAborted();
    const socket = new WebSocket(url);
    socket.addEventListener("open", () => socket.send(JSON.stringify({ ticket })), { once: true });
    return socket;
}

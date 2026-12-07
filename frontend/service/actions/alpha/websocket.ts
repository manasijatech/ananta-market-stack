"use server";

import { fetchFastApi } from "@/lib/fastapi";
import { getPublicApiWebSocketUrl } from "@/lib/runtime-config";

export async function getAlphaWebSocketConfig(products: string[] = []) {
    const response = await fetchFastApi("/alpha/ws/ticket", { method: "POST" });
    if (!response.ok) throw new Error("Could not authorize the live connection.");
    const { ticket } = await response.json() as { ticket: string };
    const url = getPublicApiWebSocketUrl("alpha/ws");
    if (products.length) url.searchParams.set("products", products.join(","));
    return { url: url.toString(), ticket };
}

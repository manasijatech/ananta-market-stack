"use client";

import { ArrowDownToLine, ChevronDown, Link2, LoaderCircle, Monitor, RefreshCw } from "lucide-react";
import type { DesktopAudioDevice } from "@/service/types/alerts";
import { useEffect, useId, useState } from "react";

type Installer = { platform: string; arch: string; size: number; href: string };
type Release = { version: string; files: Installer[] };
type ReleaseState = { kind: "loading" | "empty" | "error" | "denied" } | { kind: "ready"; release: Release };

const platformNames: Record<string, string> = { win32: "Windows", linux: "Linux", darwin: "macOS" };
const formats: Record<string, string> = { win32: "Installer", linux: "AppImage", darwin: "Disk image" };
const focusRing = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";
const linkStyle = `inline-flex min-h-11 items-center justify-center gap-2 rounded-md px-4 text-sm font-semibold ${focusRing}`;

type Device = Pick<Navigator, "platform" | "maxTouchPoints" | "userAgent"> & { userAgentData?: { platform?: string } };

export function suggestedInstaller(files: Installer[], browser: Device) {
    const platform = browser.userAgentData?.platform || browser.platform;
    if (/Android|CrOS|iPhone|iPad|iPod/i.test(browser.userAgent) || (/Mac/i.test(platform) && browser.maxTouchPoints > 1)) return;
    const os = /Win/i.test(platform) ? "win32" : /Mac/i.test(platform) ? "darwin" : /Linux/i.test(platform) ? "linux" : "";
    if (/armv[5-8]l|i[3-6]86/i.test(platform)) return;
    const candidates = files.filter(file => file.platform === os);
    const universal = candidates.find(file => file.arch === "universal");
    if (universal) return universal;
    const system = platform + " " + browser.userAgent;
    const arch = /arm64|aarch64/i.test(system) ? "arm64" : /x86_64|x64|Win64|WOW64|amd64/i.test(system) ? "x64" : "";
    if (arch) return candidates.find(file => file.arch === arch);
    if (candidates.length === 1) return candidates[0];
}

function versionParts(value: unknown) {
    return typeof value === "string" && /^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$/.test(value) ? value.split(".").map(Number) : null;
}

function before(a: number[], b: number[]) {
    const firstDifference = a.findIndex((part, index) => part !== b[index]);
    return firstDifference >= 0 && a[firstDifference] < b[firstDifference];
}

export function installedDesktopVersion(device: Pick<DesktopAudioDevice, "metadata">) {
    const version = device.metadata.version;
    return typeof version === "string" && versionParts(version) ? version : null;
}

export function availableDeviceUpdate(device: Pick<DesktopAudioDevice, "status" | "metadata">, release: Release) {
    const installed = versionParts(installedDesktopVersion(device));
    const available = versionParts(release.version);
    if (device.status !== "active" || !installed || !available || !before(installed, available)) return;
    const { platform, arch } = device.metadata;
    const files = release.files.filter(file => file.platform === platform);
    const installer = files.find(file => file.arch === "universal" || file.arch === arch);
    if (installer) return installer;
    // Clients before architecture reporting shipped only as x64 on Windows and Linux.
    if (arch == null && before(installed, [0, 1, 2]) && (platform === "win32" || platform === "linux")) {
        return files.find(file => file.arch === "x64");
    }
}

function fileDetails(file: Installer) {
    const size = (file.size / 1048576).toLocaleString(undefined, { maximumFractionDigits: 1 });
    return `${formats[file.platform] || "Installer"} · ${file.arch} · ${size} MiB`;
}

function InstallerList({ files }: { files: Installer[] }) {
    return <ul aria-label="Available installers" className="divide-y divide-border/70">
        {files.map(file => <li key={file.href}>
            <a download href={file.href} className={`group flex min-h-14 items-center gap-3 rounded-sm py-2 text-sm hover:text-primary ${focusRing}`}>
                <Monitor aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1"><span className="block font-semibold">{platformNames[file.platform] || file.platform}</span>
                    <span className="block text-xs text-muted-foreground">{fileDetails(file)}</span></span>
                <ArrowDownToLine aria-hidden className="size-4 shrink-0" /><span className="sr-only">Download</span>
            </a>
        </li>)}
    </ul>;
}

export function DesktopDownloads({ onPair, pairingPending, devices = [] }: {
    onPair: () => void;
    pairingPending: boolean;
    devices?: DesktopAudioDevice[];
}) {
    const [showOthers, setShowOthers] = useState(false);
    const listId = useId();
    const [attempt, setAttempt] = useState(0);
    const [state, setState] = useState<ReleaseState>({ kind: "loading" });

    useEffect(() => {
        const controller = new AbortController();
        async function load() {
            try {
                const response = await fetch("/api/v1/desktop-audio/releases", { cache: "no-store", signal: controller.signal });
                let next: ReleaseState;
                if (response.status === 404) next = { kind: "empty" };
                else if (response.status === 401 || response.status === 403) next = { kind: "denied" };
                else if (!response.ok) next = { kind: "error" };
                else {
                    const release: Release = await response.json();
                    next = release.files.length ? { kind: "ready", release } : { kind: "empty" };
                }
                if (!controller.signal.aborted) setState(next);
            } catch {
                if (!controller.signal.aborted) setState({ kind: "error" });
            }
        }
        void load();
        return () => controller.abort();
    }, [attempt]);

    const release = state.kind === "ready" ? state.release : null;
    const preferred = release && suggestedInstaller(release.files, navigator);
    const others = release?.files.filter(file => file !== preferred) ?? [];

    const updates = release ? devices.flatMap(device => {
        const installer = availableDeviceUpdate(device, release);
        const installed = versionParts(installedDesktopVersion(device));
        if (!installer || !installed) return [];
        return [{ device, installer, nativeLink: preferred === installer && !before(installed, [0, 1, 2]) }];
    }) : [];

    return <section aria-label="Desktop app" className="@container/downloads mb-5 overflow-hidden rounded-xl border border-border bg-card">
        <div className="grid items-center gap-5 bg-linear-to-br from-primary/10 via-card to-card p-4 @min-[36rem]/downloads:grid-cols-[minmax(0,1fr)_minmax(12rem,38%)] @min-[36rem]/downloads:px-5">
            <div className="min-w-0">
                <div className="flex items-center gap-2.5">
                    <span aria-hidden className="size-8 shrink-0 rounded-md bg-[#ffcd2e] bg-[url('/logo-mark.svg')] bg-center bg-no-repeat [background-size:90%]" />
                    <h3 className="font-heading text-base font-semibold tracking-tight text-foreground">Ananta Audio Alerts</h3>
                    {release && <span className="font-mono text-xs text-muted-foreground">v{release.version}</span>}
                </div>
                <p className="mt-2 text-sm text-muted-foreground">Listen to alerts and replay them from your desktop.</p>
                {preferred && <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
                    <a download href={preferred.href} className={`${linkStyle} bg-primary text-primary-foreground hover:bg-primary/90`}>
                        <ArrowDownToLine aria-hidden className="size-4" />Download for {platformNames[preferred.platform]}
                    </a>
                    <span className="text-xs text-muted-foreground">{fileDetails(preferred)}</span>
                </div>}
            </div>
            <figure className="hidden min-w-0 @min-[36rem]/downloads:block">
                <div role="img" aria-label="Sample desktop notification for a new watchlist filing" className="aspect-[736/199] w-full rounded-[0.8rem] bg-[url('/desktop-alert-light.webp')] bg-cover bg-center shadow-sm dark:bg-[url('/desktop-alert-dark.webp')]" />
                <figcaption className="mt-2 text-center text-xs text-muted-foreground">Notification preview</figcaption>
            </figure>
        </div>
        {release && updates.length > 0 && <div className="border-t border-border/70 px-4 py-3 @min-[36rem]/downloads:px-5">
            <h4 className="text-sm font-semibold">Update available · v{release.version}</h4>
            <ul className="mt-1 divide-y divide-border/70">
                {updates.map(({ device, installer }) => <li key={device.id} className="flex flex-wrap items-center justify-between gap-x-3 text-sm">
                    <span className="min-w-0 break-all py-1">{device.label} <span className="text-muted-foreground">· v{installedDesktopVersion(device)}</span></span>
                    <span className="flex flex-wrap items-center">
                        <a download href={installer.href} className={`${linkStyle} px-2 text-primary hover:underline`}>
                            <ArrowDownToLine aria-hidden className="size-4" />Download update<span className="sr-only"> for {device.label}</span>
                        </a>
                    </span>
                </li>)}
            </ul>
            {updates.some(update => update.nativeLink) && (
                <a href="ananta-audio://updates" className={`${linkStyle} px-0 text-primary hover:underline`}>
                    Open this computer’s app to check
                </a>
            )}
        </div>}
        <div className="border-t border-border/70 px-4 @min-[36rem]/downloads:px-5">
            {state.kind !== "ready" && <div className="flex min-h-12 flex-wrap items-center gap-x-3 py-1 text-sm">
                <span role="status" className="inline-flex items-center gap-2 text-muted-foreground">
                    {state.kind === "loading" && <LoaderCircle aria-hidden className="size-4 motion-safe:animate-spin" />}
                    {{ loading: "Checking available installers…", empty: "No installers published on this server yet.", denied: "Installer access is unavailable for this account.", error: "Couldn’t load installers." }[state.kind]}
                </span>
                {(state.kind === "error" || state.kind === "empty") && <button type="button" className={`inline-flex min-h-11 items-center gap-1.5 font-medium underline underline-offset-4 ${focusRing}`}
                    onClick={() => { setState({ kind: "loading" }); setAttempt(value => value + 1); }}>
                    <RefreshCw aria-hidden className="size-3.5" />Try again
                </button>}
            </div>}
            {others.length > 0 && !preferred && <InstallerList files={others} />}
            <div className={`grid grid-cols-[1fr_auto] items-center gap-x-2 text-sm ${!preferred ? "border-t border-border/70" : ""}`}>
                {preferred && others.length > 0 && <button type="button" aria-expanded={showOthers} aria-controls={listId}
                    onClick={() => setShowOthers(value => !value)}
                    className={`col-start-1 row-start-1 inline-flex min-h-11 items-center gap-1.5 justify-self-start font-medium hover:underline ${focusRing}`}>
                    Other installers <span className="text-xs text-muted-foreground">({others.length})</span>
                    <ChevronDown aria-hidden className={`size-4 ${showOthers ? "rotate-180" : ""}`} />
                </button>}
                {preferred && others.length > 0 && <div id={listId} hidden={!showOthers} className="col-span-2 row-start-2 border-t border-border/70"><InstallerList files={others}/></div>}
                <button type="button" disabled={pairingPending} onClick={onPair} className={`row-start-1 inline-flex min-h-11 items-center gap-1.5 justify-self-start font-semibold hover:underline disabled:opacity-50 ${preferred && others.length ? "col-start-2" : "col-span-2"} ${focusRing}`}>
                    <Link2 aria-hidden className="size-4" />Pair desktop app
                </button>
            </div>
        </div>
    </section>;
}

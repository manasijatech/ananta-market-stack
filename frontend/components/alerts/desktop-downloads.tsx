"use client";

import { useState } from "react";
type Installer = { platform: string; arch: string; size: number; href: string };
type Release = {version: string; files: Installer[]};

function localPlatform() {
    if (typeof navigator === "undefined") return "";
    const platform = (navigator as Navigator & {userAgentData?: {platform?: string}}).userAgentData?.platform ?? navigator.platform;
    if (/Win/i.test(platform)) return "win32";
    if (/Mac/i.test(platform) && navigator.maxTouchPoints < 2) return "darwin";
    if (/Linux/i.test(platform) && !/Android/i.test(navigator.userAgent)) return "linux";
    return "";
}

function InstallerLink({file}: {file: Installer}) {
    const name = {win32: "Windows", linux: "Linux AppImage", darwin: "macOS"}[file.platform] ?? file.platform;
    return <a className="font-medium underline underline-offset-4" href={file.href} download>
        {name} · {file.arch} · {Math.ceil(file.size / 1048576)} MB
    </a>;
}

export function DesktopDownloads() {
    const [open, setOpen] = useState(false);
    const [release, setRelease] = useState<Release | null>(null);
    const [error, setError] = useState("");
    const [pending, setPending] = useState(false);
    async function load() {
        setPending(true);
        setError("");
        try {
            const response = await fetch("/api/v1/desktop-audio/releases", { cache: "no-store" });
            if (response.status === 404) { setError("No desktop installer is published on this server yet."); return; }
            if (!response.ok) throw new Error();
            const data: Release = await response.json();
            setRelease(data);
        } catch { setError("Could not load desktop installers."); }
        finally { setPending(false); }
    }
    const platform = open ? localPlatform() : "";
    const matching = release?.files.filter(file => file.platform === platform) ?? [];
    const others = release?.files.filter(file => file.platform !== platform) ?? [];
    return <div className="mb-4 text-sm">
        <button type="button" aria-expanded={open} className="font-medium underline underline-offset-4" onClick={() => {
            setOpen(!open);
            if (!open && !pending && !release) void load();
        }}>Download desktop app</button>
        {open && <div className="mt-2 space-y-1" aria-live="polite">
            {pending && <p>Checking releases…</p>}
            {error && <p>{error} <button type="button" className="underline" onClick={() => void load()}>Try again</button></p>}
            {release && <><p className="text-muted-foreground">Version {release.version}</p>
                {matching.length > 0 && <ul aria-label="For this computer">{matching.map(file =>
                    <li key={file.href}><InstallerLink file={file}/></li>)}</ul>}
                {others.length > 0 && (matching.length ? <details><summary className="cursor-pointer">Other platforms</summary>
                    <ul>{others.map(file => <li key={file.href}><InstallerLink file={file}/></li>)}</ul></details> :
                    <ul>{others.map(file => <li key={file.href}><InstallerLink file={file}/></li>)}</ul>)}</>}
        </div>}
    </div>;
}

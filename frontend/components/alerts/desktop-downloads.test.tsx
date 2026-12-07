import { describe, expect, it } from "vitest";
import { availableDeviceUpdate, installedDesktopVersion, suggestedInstaller } from "./desktop-downloads";

const platform = (name: string, arch = "x64") => ({ platform: name, arch, href: `/${name}-${arch}`, size: 24 });
const device = (platform: string, userAgent: string, maxTouchPoints = 0) => ({ platform, userAgent, maxTouchPoints });

describe("suggested desktop installer", () => {
    const linux = platform("linux");
    const windows = platform("win32");
    const arm = platform("win32", "arm64");
    it("chooses the published build matching the system and architecture", () => {
        expect(suggestedInstaller([linux, arm, windows], device("Win32", "Windows NT 10.0; Win64; x64"))).toBe(windows);
        expect(suggestedInstaller([linux, arm, windows], device("Win32", "Windows ARM64"))).toBe(arm);
        expect(suggestedInstaller([windows, arm], device("Win32", "Windows"))).toBeUndefined();
    });
    it("offers a universal macOS build when one is published", () => {
        const universal = platform("darwin", "universal");
        expect(suggestedInstaller([platform("darwin"), universal], device("MacIntel", "Macintosh"))).toBe(universal);
        expect(suggestedInstaller([linux, windows], device("MacIntel", "Macintosh"))).toBeUndefined();
    });
    it.each([
        device("Linux armv7l", "Linux"), device("Linux aarch64", "Android"), device("Linux aarch64", "Linux"),
        device("MacIntel", "Macintosh", 5), device("iPhone", "iPhone"), device("Linux x86_64", "CrOS")
    ])("keeps the choice explicit on unsupported devices", browser => {
        expect(suggestedInstaller([linux, windows], browser)).toBeUndefined();
    });
});


describe("paired desktop updates", () => {
    const windows = platform("win32");
    const mac = platform("darwin", "universal");
    const release = { version: "0.1.12", files: [windows, mac] };
    const installed = (metadata: Record<string, unknown>, status = "active") => ({ metadata, status });

    it("matches each paired installation and compares versions numerically", () => {
        expect(availableDeviceUpdate(installed({ platform: "win32", version: "0.1.1" }), release)).toBe(windows);
        expect(availableDeviceUpdate(installed({ platform: "darwin", arch: "arm64", version: "0.1.10" }), release)).toBe(mac);
        expect(availableDeviceUpdate(installed({ platform: "win32", arch: "arm64", version: "0.1.2" }), release)).toBeUndefined();
        expect(availableDeviceUpdate(installed({ platform: "linux", version: "0.1.1" }), release)).toBeUndefined();
        expect(availableDeviceUpdate(installed({ platform: "darwin", version: "0.1.13" }), release)).toBeUndefined();
        expect(availableDeviceUpdate(installed({ platform: "darwin", version: "0.1.12" }), release)).toBeUndefined();
        expect(availableDeviceUpdate(installed({ platform: "darwin", version: "0.1.9" }, "revoked"), release)).toBeUndefined();
    });

    it("leaves unreported or malformed versions unavailable", () => {
        expect(installedDesktopVersion(installed({}))).toBeNull();
        expect(installedDesktopVersion(installed({ version: "0.2.0 unexpected" }))).toBeNull();
    });
});

import { describe, expect, it } from "vitest";
import { canonicalSettingsUrl, selectedSettingsSection, settingsSectionUrl } from "./settings-section";

const panels = ["broker-data", "alert-channels", "llm"] as const;

describe("Settings section URLs", () => {
    it("retains the section when a refresh drops the fragment", () => {
        const url = new URL("https://example.test/settings?from=desktop#alert-channels");
        const saved = canonicalSettingsUrl(url, panels);
        expect(saved?.href).toBe("https://example.test/settings?from=desktop&section=alert-channels");
        expect(saved?.hash).toBe("");
        expect(selectedSettingsSection(saved!.searchParams, panels, "broker-data")).toBe("alert-channels");
    });

    it("replaces the selected setting without dropping unrelated parameters", () => {
        const url = new URL("https://example.test/settings?from=desktop&section=alert-channels");
        expect(settingsSectionUrl(url, "llm").searchParams.getAll("section")).toEqual(["llm"]);
        expect(settingsSectionUrl(url, "llm").searchParams.get("from")).toBe("desktop");
    });

    it("uses the first permitted section for unexpected or ambiguous values", () => {
        for (const query of ["section=mcp", "section=alert-channels&section=llm", "section=unknown", ""]) {
            expect(selectedSettingsSection(new URLSearchParams(query), panels, "broker-data")).toBe("broker-data");
        }
        expect(canonicalSettingsUrl(new URL("https://example.test/settings#mcp"), panels)).toBeNull();
        expect(canonicalSettingsUrl(new URL("https://example.test/settings?section=llm#alert-channels"), panels)).toBeNull();
    });
});

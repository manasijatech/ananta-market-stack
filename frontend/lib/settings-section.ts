const sectionParam = "section";

/** Resolve only sections visible to this member. The first visible section is the default. */
export function selectedSettingsSection<Section extends string>(
    params: Pick<URLSearchParams, "getAll">,
    visible: readonly Section[],
    defaultSection: Section,
): Section {
    const sections = params.getAll(sectionParam);
    return (sections.length === 1 ? visible.find(section => section === sections[0]) : undefined)
        ?? visible[0] ?? defaultSection;
}

/** Previous links put the panel in a fragment, which Server Actions can drop. */
export function canonicalSettingsUrl<Section extends string>(url: URL, visible: readonly Section[]): URL | null {
    const section = visible.find(item => "#" + item === url.hash);
    if (url.pathname !== "/settings" || !section || url.searchParams.has(sectionParam)) return null;
    return settingsSectionUrl(url, section);
}

export function settingsSectionUrl(url: URL, section: string): URL {
    const result = new URL(url);
    result.searchParams.set(sectionParam, section);
    result.hash = "";
    return result;
}

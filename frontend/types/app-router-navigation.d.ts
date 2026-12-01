import type { ReadonlyURLSearchParams } from "next/navigation";

// The Pages Router hosts only API handlers. All components use the App Router,
// where these hooks are available without waiting for a legacy router.
declare module "next/navigation" {
    export function usePathname(): string;
    export function useSearchParams(): ReadonlyURLSearchParams;
}

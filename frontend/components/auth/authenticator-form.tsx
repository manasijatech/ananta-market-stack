"use client";

import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { authClient } from "@/lib/auth-client";
import { alertAuthPath } from "@/lib/alert-link";
import { resolvePostAuthRoute } from "@/service/actions/auth-routing";

export function AuthenticatorForm({ challenge, enrolled, next }: { challenge: boolean; enrolled: boolean; next: string | null }) {
    const [password, setPassword] = useState("");
    const [code, setCode] = useState("");
    const [uri, setUri] = useState("");
    const [codes, setCodes] = useState<string[]>([]);
    const [verified, setVerified] = useState(enrolled);
    const [recovery, setRecovery] = useState(false);
    const [saved, setSaved] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");

    async function finish() {
        window.location.assign(await resolvePostAuthRoute(next));
    }

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        setBusy(true);
        setError("");
        try {
            if (challenge) {
                const result = recovery
                    ? await authClient.twoFactor.verifyBackupCode({ code: code.trim() })
                    : await authClient.twoFactor.verifyTotp({ code: code.trim() });
                if (result.error) throw new Error("Verification failed. Check the code or restart sign-in.");
                await finish();
            } else if (!verified && !uri) {
                const result = await authClient.twoFactor.enable({ password });
                if (result.data?.method !== "totp") {
                    throw new Error("Could not set up the authenticator. Check your password.");
                }
                setUri(result.data.totpURI);
                setCodes(result.data.backupCodes);
                setPassword("");
            } else if (!verified) {
                const result = await authClient.twoFactor.verifyTotp({ code: code.trim() });
                if (result.error) throw new Error("That code could not be verified.");
                setVerified(true);
                setCode("");
            } else if (!codes.length) {
                const result = await authClient.twoFactor.generateBackupCodes({ password });
                if (!result.data) throw new Error("Could not generate recovery codes. Check your password.");
                setCodes(result.data.backupCodes);
                setPassword("");
            } else {
                if (!saved) return;
                const response = await fetch("/api/authenticator/confirm", { method: "POST" });
                if (!response.ok) throw new Error("Could not confirm the authenticator.");
                await finish();
            }
        } catch (cause) {
            setError(cause instanceof Error ? cause.message : "The request could not be completed.");
        } finally {
            setBusy(false);
        }
    }

    const showPassword = !challenge && (!uri && !verified || verified && !codes.length);
    const showCode = challenge || (!verified && Boolean(uri));
    const key = uri ? new URL(uri).searchParams.get("secret") : null;

    return (
        <form onSubmit={submit} className="grid gap-4">
            <h1 className="text-2xl font-semibold">{challenge ? "Verify sign-in" : "Set up your authenticator"}</h1>
            {showPassword && (
                <label className="grid gap-2">
                    Password
                    <Input value={password} onChange={(event) => setPassword(event.target.value)} type="password" autoComplete="current-password" required />
                </label>
            )}
            {showCode && (
                <>
                    {!challenge && key && (
                        <div className="grid gap-2">
                            <p>Add a time-based account in your authenticator using this setup key.</p>
                            <code className="break-all rounded border p-2">{key}</code>
                        </div>
                    )}
                    <label className="grid gap-2">
                        {recovery ? "Recovery code" : "Authenticator code"}
                        <Input value={code} onChange={(event) => setCode(event.target.value)} autoComplete="one-time-code"
                            inputMode={recovery ? "text" : "numeric"} pattern={recovery ? undefined : "[0-9]{6}"} required />
                    </label>
                </>
            )}
            {verified && codes.length > 0 && (
                <>
                    <p>Save these single-use recovery codes somewhere private.</p>
                    <pre className="rounded border p-3">{codes.join("\n")}</pre>
                    <label className="flex items-center gap-2">
                        <input type="checkbox" checked={saved} onChange={(event) => setSaved(event.target.checked)} />
                        I saved my recovery codes
                    </label>
                </>
            )}
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <Button type="submit" disabled={busy || (!challenge && verified && codes.length > 0 && !saved)}>
                {challenge || showCode ? "Verify" : verified && codes.length > 0 ? "Finish setup" : "Continue"}
            </Button>
            {challenge && (
                <>
                    <Button type="button" variant="ghost" onClick={() => { setRecovery(!recovery); setCode(""); }}>
                        {recovery ? "Use authenticator code" : "Use a recovery code"}
                    </Button>
                    <a href={alertAuthPath("/auth/sign-in", next)}>Restart sign-in</a>
                </>
            )}
        </form>
    );
}

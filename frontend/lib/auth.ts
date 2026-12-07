/**
 * Better Auth server configuration.
 *
 * Uses a local SQLite database for users, sessions, and credentials.
 * Session cookies are prefixed with `ananta-market-stack`.
 *
 * @see https://www.better-auth.com/docs/installation
 */
import { mkdirSync } from "node:fs";
import { dirname, resolve, sep } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { betterAuth } from "better-auth";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { twoFactor } from "better-auth/plugins";
import { nextCookies } from "better-auth/next-js";
import { authorizeSignup, bootstrapClaim } from "@/lib/auth-signup-admission";
import { passwordResetDelivery } from "@/lib/password-reset-delivery";
import { getPublicAppUrl } from "@/lib/runtime-config";

/** Resolves the SQLite path for standalone and dev runtimes. */
function resolveDefaultAuthDatabasePath(): string {
    const cwd = process.cwd();
    const isStandaloneRuntime = cwd.endsWith(`${sep}.next${sep}standalone`);
    const frontendRoot = isStandaloneRuntime ? resolve(cwd, "../..") : cwd;
    return resolve(frontendRoot, "../backend/data/app.db");
}

const databasePath = process.env.AUTH_DATABASE_PATH ?? resolveDefaultAuthDatabasePath();
mkdirSync(dirname(databasePath), { recursive: true });

const database = new DatabaseSync(databasePath);

database.exec("PRAGMA busy_timeout = 30000;");
database.exec("PRAGMA synchronous = NORMAL;");

database.exec(`
  CREATE TABLE IF NOT EXISTS "user" (
    "id" text PRIMARY KEY NOT NULL,
    "name" text NOT NULL,
    "email" text NOT NULL UNIQUE,
    "emailVerified" integer NOT NULL,
    "image" text,
    "createdAt" date NOT NULL,
    "updatedAt" date NOT NULL
  );

  CREATE TABLE IF NOT EXISTS "session" (
    "id" text PRIMARY KEY NOT NULL,
    "expiresAt" date NOT NULL,
    "token" text NOT NULL UNIQUE,
    "createdAt" date NOT NULL,
    "updatedAt" date NOT NULL,
    "ipAddress" text,
    "userAgent" text,
    "userId" text NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE
  );

  CREATE INDEX IF NOT EXISTS "session_userId_idx" ON "session" ("userId");

  CREATE TABLE IF NOT EXISTS "account" (
    "id" text PRIMARY KEY NOT NULL,
    "accountId" text NOT NULL,
    "providerId" text NOT NULL,
    "userId" text NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE,
    "accessToken" text,
    "refreshToken" text,
    "idToken" text,
    "accessTokenExpiresAt" date,
    "refreshTokenExpiresAt" date,
    "scope" text,
    "password" text,
    "createdAt" date NOT NULL,
    "updatedAt" date NOT NULL
  );

  CREATE INDEX IF NOT EXISTS "account_userId_idx" ON "account" ("userId");

  CREATE TABLE IF NOT EXISTS "verification" (
    "id" text PRIMARY KEY NOT NULL,
    "identifier" text NOT NULL,
    "value" text NOT NULL,
    "expiresAt" date NOT NULL,
    "createdAt" date NOT NULL,
    "updatedAt" date NOT NULL
  );

  CREATE INDEX IF NOT EXISTS "verification_identifier_idx" ON "verification" ("identifier");
`);

database.exec("BEGIN IMMEDIATE");
try {
    const userColumns = new Set(database.prepare('PRAGMA table_info("user")').all().map((column) => column.name));
    if (!userColumns.has("twoFactorEnabled")) {
        database.exec('ALTER TABLE "user" ADD COLUMN "twoFactorEnabled" INTEGER NOT NULL DEFAULT 0');
    }
    if (!userColumns.has("twoFactorRecoveryConfirmed")) {
        database.exec('ALTER TABLE "user" ADD COLUMN "twoFactorRecoveryConfirmed" INTEGER NOT NULL DEFAULT 0');
    }
    if (!userColumns.has("bootstrapClaim")) {
        database.exec('ALTER TABLE "user" ADD COLUMN "bootstrapClaim" TEXT');
    }
    database.exec(`
        CREATE UNIQUE INDEX IF NOT EXISTS "user_bootstrapClaim_key" ON "user" ("bootstrapClaim");
        CREATE TABLE IF NOT EXISTS "twoFactor" (
            "id" text PRIMARY KEY NOT NULL,
            "secret" text NOT NULL,
            "backupCodes" text NOT NULL,
            "userId" text NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE,
            "verified" INTEGER NOT NULL DEFAULT 1,
            "failedVerificationCount" INTEGER NOT NULL DEFAULT 0,
            "lockedUntil" date
        );
        CREATE INDEX IF NOT EXISTS "twoFactor_userId_idx" ON "twoFactor" ("userId");
        CREATE INDEX IF NOT EXISTS "twoFactor_secret_idx" ON "twoFactor" ("secret");
        COMMIT;
    `);
} catch (error) {
    database.exec("ROLLBACK");
    throw error;
}

export function confirmAuthenticatorRecovery(userId: string, sessionToken: string): boolean {
    const active = database.prepare(`
        UPDATE "user" SET "twoFactorRecoveryConfirmed" = 1
        WHERE id = ? AND "twoFactorEnabled" = 1
        AND EXISTS (SELECT 1 FROM "twoFactor" WHERE "userId" = ? AND verified = 1)
        AND EXISTS (SELECT 1 FROM "session" WHERE "userId" = ? AND token = ?)
    `).run(userId, userId, userId, sessionToken);
    return Number(active.changes) === 1;
}

function envValue(name: string): string {
    return (process.env[name] ?? "").trim();
}

function originFromUrl(value: string): string | null {
    const trimmed = value.trim();
    if (!trimmed) return null;
    try {
        return new URL(trimmed).origin;
    } catch {
        return trimmed.replace(/\/+$/, "") || null;
    }
}

const authBaseURL = envValue("BETTER_AUTH_URL") || getPublicAppUrl();

if (!envValue("BETTER_AUTH_SECRET") && process.env.NODE_ENV === "production") {
    throw new Error("BETTER_AUTH_SECRET is required in production.");
}

const listenPort = envValue("PORT") || "3000";
const localListenOrigins = [`http://127.0.0.1:${listenPort}`, `http://localhost:${listenPort}`];
const localDevOrigins =
    process.env.NODE_ENV === "production"
        ? []
        : Array.from({ length: 11 }, (_, index) => 3000 + index).flatMap((port) => [
              `http://127.0.0.1:${port}`,
              `http://localhost:${port}`
          ]);
const trustedOrigins = Array.from(
    new Set(
        [
            originFromUrl(authBaseURL),
            originFromUrl(envValue("NEXT_PUBLIC_APP_URL")),
            originFromUrl(envValue("MARKET_STACK_PUBLIC_APP_URL")),
            ...localListenOrigins,
            ...localDevOrigins,
            ...envValue("BETTER_AUTH_TRUSTED_ORIGINS")
                .split(",")
                .map((origin) => originFromUrl(origin))
        ].filter((origin): origin is string => Boolean(origin))
    )
);

const authorizedSignups = new WeakMap<object, boolean>();

/** Shared Better Auth instance for API routes and server session lookups. */
export const auth = betterAuth({
    appName: "Ananta",
    baseURL: authBaseURL,
    trustedOrigins,
    secret: process.env.BETTER_AUTH_SECRET,
    database,
    emailAndPassword: {
        enabled: true,
        minPasswordLength: 8,
        maxPasswordLength: 128,
        sendResetPassword: passwordResetDelivery(),
        resetPasswordTokenExpiresIn: 15 * 60,
        revokeSessionsOnPasswordReset: true,
        autoSignIn: true
    },
    session: {
        expiresIn: 60 * 60 * 24 * 7,
        updateAge: 60 * 60 * 24
    },
    advanced: {
        cookiePrefix: "ananta-market-stack",
        database: {
            generateId: "uuid"
        }
    },
    user: {
        additionalFields: {
            bootstrapClaim: { type: "string", required: false, input: false, returned: false, unique: true }
        }
    },
    databaseHooks: {
        user: {
            create: {
                before: async (user, context) => {
                    const bootstrap = context && authorizedSignups.get(context.context);
                    if (bootstrap == null) throw new APIError("FORBIDDEN", { message: "Account creation is unavailable." });
                    return { data: { ...user, bootstrapClaim: bootstrap ? bootstrapClaim : null } };
                }
            }
        }
    },
    hooks: {
        before: createAuthMiddleware(async (context) => {
            if (context.path === "/sign-up/email") {
                authorizedSignups.set(context.context, await authorizeSignup(context.context.adapter, context.headers));
                return;
            }
            if (context.path.startsWith("/two-factor/") && context.body?.trustDevice) {
                throw new APIError("BAD_REQUEST", { message: "Trusted-device bypass is unavailable." });
            }
            if (context.path === "/two-factor/disable") {
                const policy = envValue("AUTH_MFA_MINIMUM_POLICY").toLowerCase();
                if (policy && policy !== "off") {
                    throw new APIError("FORBIDDEN", { message: "This deployment requires an authenticator." });
                }
            }
        }),
        after: createAuthMiddleware(async (context) => {
            if (context.path !== "/two-factor/verify-totp" && context.path !== "/two-factor/disable") return;
            const current = context.context.newSession;
            if (!current) return;
            if (context.path === "/two-factor/disable") {
                database.prepare('UPDATE "user" SET "twoFactorRecoveryConfirmed" = 0 WHERE id = ?')
                    .run(current.user.id);
                return;
            }
            // Enrollment rotates the setup session. Older password-only sessions
            // cannot inherit the member's new verification state.
            database.prepare(`
                DELETE FROM "session" WHERE "userId" = ? AND token <> ?
                AND EXISTS (SELECT 1 FROM "user" WHERE id = ? AND "twoFactorRecoveryConfirmed" = 0)
            `).run(current.user.id, current.session.token, current.user.id);
        })
    },
    plugins: [twoFactor({ issuer: "Ananta", skipVerificationOnEnable: false }), nextCookies()]
});

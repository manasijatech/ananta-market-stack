# Security Notes

Ananta Market Stack can store broker credentials, broker session tokens, auth state, and alert delivery configuration. Treat the deployment as sensitive infrastructure.

## Credential Encryption

Broker credentials are encrypted at rest with Fernet using `CREDENTIAL_ENCRYPTION_KEY`.

Important behavior:

- Losing `CREDENTIAL_ENCRYPTION_KEY` makes existing encrypted broker secrets unreadable.
- Rotating `CREDENTIAL_ENCRYPTION_KEY` requires a deliberate migration plan.
- Anyone with both the SQLite database and the encryption key can decrypt stored broker secrets.
- `ALLOW_INSECURE_DEV_CREDENTIALS=true` is only for throwaway local development. It uses a deterministic key derived in code, not a value from the repository.
- Do not put real Fernet keys in `.env.example`, docs, or tests. Secret scanners treat any valid-looking Fernet string as a leak, even in examples.

If GitGuardian or GitHub secret scanning reported a Fernet key in this repository, it was almost certainly from `backend/.env.example` (a sample key committed since the first backend import) or the old hard-coded dev fallback in `backend/broker/crypto.py` — not from `docker build` or `docker push`. Image builds generate secrets at container start into `/data/config/` and do not publish them to GitHub.

If you ever copied the old `.env.example` key into production, generate a new `CREDENTIAL_ENCRYPTION_KEY`, update your config volume or `.env`, and re-enter broker credentials (existing ciphertext cannot be decrypted with a new key).

## Docker Secrets

Docker Compose stores generated secrets in the `ananta-market-stack_ananta_market_stack_config` volume. This includes:

- `CREDENTIAL_ENCRYPTION_KEY`
- `BETTER_AUTH_SECRET`
- `REDIS_PASSWORD`

Compose keeps the API identity key in a separate volume mounted only by bootstrap, the frontend and the backend. The single-image build stores it in its private configuration file. The config volume is preserved across rebuilds. Root `.env` values seed those secrets only on first run unless you deliberately reset the config volume.

## Backups

Back up these volumes together:

- `ananta-market-stack_backend_data`
- `ananta-market-stack_ananta_market_stack_config`

The backend data volume contains SQLite application data. The config volume contains the key needed to decrypt broker credentials in that data.

Do not treat a database backup as complete unless you also have the matching config/secrets backup.

## Auth And Sessions

`BETTER_AUTH_SECRET` signs auth state. Changing it can invalidate existing sessions.

Broker sessions may include short-lived tokens or broker-specific auth material. Do not print, paste, or commit broker tokens, app secrets, passwords, PINs, TOTP secrets, generated session files, SQLite databases, or `.env` files.

Broker web-login automation, where available, should be treated as optional and broker-specific. Official redirect/session flows remain the safer baseline. See [backend/docs/broker_auth_flows.md](../backend/docs/broker_auth_flows.md).

## Redis

Redis is used for quote snapshots, live alert workflows, stream coordination, and broker chat queue/event fanout.

For production:

- Require a Redis password.
- Keep Redis private to the application network where possible.
- Use a managed or separately secured Redis deployment if your hosting environment requires it.
- Make sure app services and Redis agree on the same `REDIS_PASSWORD`.

## Production Hardening

Before exposing a self-hosted instance publicly:

- Use HTTPS for frontend and backend domains.
- Set `BETTER_AUTH_URL`, `BETTER_AUTH_TRUSTED_ORIGINS`, `NEXT_PUBLIC_APP_URL`, and `NEXT_PUBLIC_API_BASE_URL` to real production domains.
- Keep backend access private unless browser-facing websocket features require a public backend URL.
- Restrict access with normal infrastructure controls such as firewall rules, reverse proxy policy, RBAC, and secret management.
- Back up data and config volumes before updates or secret rotation.
- Review logs before sharing them publicly; logs may contain identifiers or operational context.

See [self-hosting.md](self-hosting.md) for Docker setup, updates, backups, and troubleshooting.

## Password reset delivery

Without a configured delivery webhook, email password reset is unavailable in production.
Configure `AUTH_PASSWORD_RESET_WEBHOOK_URL` with an approved HTTPS endpoint and
`AUTH_PASSWORD_RESET_WEBHOOK_SECRET` with a shared random value of at least 32 characters.
The POST contains the recipient, reset URL and token. The receiver should verify the
hexadecimal HMAC-SHA256 in `X-Ananta-Signature` over `X-Ananta-Timestamp`, a period,
and the exact request body. Reject stale timestamps and keep reset links and tokens
out of receiver logs. Reset links expire after 15 minutes and a successful password
reset revokes the account's existing sessions.

For a trusted local development instance, `AUTH_DEV_RESET_LINKS=true` enables the
local reset-link viewer when no webhook is configured. Keep that instance private.


## Member access

The gateway routes member HTTP requests through Next.js. The backend checks a
short-lived signature for the HTTP method, request target and user/session
assertion. Set the same randomly generated `ANANTA_BACKEND_IDENTITY_SECRET`
on both processes for native development. Published images and Compose
generate a persistent signing key at bootstrap. Do not give this key to
browser clients or expose FastAPI directly.

The first administrator uses the operator's one-time `AUTH_BOOTSTRAP_TOKEN`
(minimum 32 characters). Set it before first signup, enter it on the setup
page, and remove it after onboarding. Existing installations with an
administrator can use `AUTH_SIGNUP_MODE=open` for pending access requests or
`closed` to stop new registration. `AUTH_MFA_MINIMUM_POLICY` supports
`admins` or `everyone`; Docker installs default to `admins`. Use `everyone`
for critical access after qualifying member enrollment and recovery.

Member WebSockets use short-lived single-use Redis credentials from an
authenticated HTTP endpoint. Paired devices keep their own credentials.
The gateway excludes queries and auth paths from access logs. Keep external
proxy and telemetry policies aligned, particularly for existing device builds
which can still use query credentials.

## Security telemetry and access history

Backend request receipts record route templates, verified actor IDs and
response status without request bodies, query strings or raw header values.
Workspace administrators can export up to 10,000 access-administration
receipts at `GET /api/v1/rbac/audit/export`. The export includes a hash chain
over the selected rows so an independently retained export can be checked.
This chain is generated at export time. Preserve signed or separately
protected copies if you need durable evidence of what was present at a given
time. Configure the operator's protected log retention and security monitoring
for infrastructure and application logs.

# Desktop companion distribution

Open Settings → Alert delivery → Desktop audio. The Ananta Audio Alerts panel shows the published installers. Choose the download for your computer, then use **Pair desktop app** to connect it. A paired desktop checks the same release channel on startup and every six hours, using its existing device credential. Updating requires an explicit download and restart. A revoked device loses download access. The first upgrade from desktop 0.0.1 uses the installer.

## Mirror the stable release

Install ORAS 1.4, Python 3.11 or newer and cryptography on the operator host. All API replicas need access to the same destination at `/data/desktop-releases`. The default Docker deployment mounts its persistent volume at `/data`. A read-only bind mount also works. Set `ANANTA_DESKTOP_RELEASE_DIR` to use a different API path.

```sh
python3 scripts/sync-desktop-release.py --registry ghcr.io/manasijatech/ananta-desktop --destination /path/to/desktop-releases
```

The standalone GHCR package distributes the signed channel and compiled installers for the private desktop repository. Once its package admin enables public access, ORAS can pull it anonymously. Select a specific signed version with `--tag vX.Y.Z` or omit the tag for `desktop-stable`. The mirror checks the Ed25519 signature and each new file's SHA-512 before atomically promoting the channel. A current mirror checks only the release descriptors.

During migration, keep the existing mirror serving downloads until the standalone package passes a fresh anonymous sync. Then update the operator timer to use the command above. New installations can bootstrap the previous signed release using the legacy public package.

```sh
python3 scripts/sync-desktop-release.py --registry ghcr.io/manasijatech/ananta-market-stack --tag v0.1.0 --destination /path/to/desktop-releases
```

The mirror refuses to replace a newer active release with an older one. An operator can recover the current release offline using `--source /path/to/downloaded-release`, or omit the source options to read private GitHub Releases using an authorized GitHub CLI. GitHub credentials belong on the operator host. Members download through the authenticated stack and paired desktops use their device credentials.

Check `/api/v1/desktop-audio/releases` while signed in, then download an installer from the settings panel. Retain the previous version directory so in-progress downloads can finish.

Desktop alert links verify the Better Auth session in the shared SQLite auth database. If the backend uses a different database or path, mount the frontend's auth database directory read-only at the backend, including any SQLite WAL and shared memory sidecar files and set its `AUTH_DATABASE_PATH` to that file. The single-container and default SQLite Compose deployments already share that database.

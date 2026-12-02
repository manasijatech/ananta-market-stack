# Desktop companion distribution

Open Settings → Alert delivery → Desktop audio. The Ananta Audio Alerts panel shows the published installers. Choose the download for your computer, then use **Pair desktop app** to connect it. A paired desktop checks the same release channel on startup and every six hours, using its existing device credential. Updating requires an explicit download and restart. A revoked device loses download access. The first upgrade from desktop 0.0.1 uses the installer.

The public [desktop companion downloads](https://github.com/manasijatech/ananta-market-stack/releases/tag/desktop-package-v0.1.0) include Linux x64 and Windows x64.

## Mirror the stable release

From this checkout, run the following with Python 3.11 or newer and cryptography installed. The destination must be visible to each API replica as `/data/desktop-releases`. The default Docker deployment already mounts the persistent data volume at `/data`. A read-only bind mount at that subdirectory also works. Set `ANANTA_DESKTOP_RELEASE_DIR` on the API when using another path.

```sh
python3 scripts/sync-desktop-release.py --destination /path/to/desktop-releases
```

The operator's GitHub CLI needs read access to the private desktop release repository. Keep that access on the operator host. For an offline deployment use `--source /path/to/downloaded-release`. The sync checks the Ed25519 signature and each artifact's SHA-512 before publishing the channel atomically. An hourly or daily operator timer can run the same command; when current it skips the download. The app and API need no GitHub token.

Check `/api/v1/desktop-audio/releases` while signed in, then download the installer for the target platform. Keep at least the previous version directory so in-progress downloads can finish.

## GitHub Packages

An operator with ORAS 1.4+ can mirror the public desktop OCI package without a GitHub credential using
`python3 scripts/sync-desktop-release.py --registry ghcr.io/manasijatech/ananta-market-stack --destination /path/to/desktop-releases`.
The stable tag is `desktop-stable`. A specific release uses `--tag vX.Y.Z`. The mirror verifies the signed index before fetching installer layers. A current mirror checks only the small release descriptors. Private packages require an operator registry login. The desktop client always uses the connected server.

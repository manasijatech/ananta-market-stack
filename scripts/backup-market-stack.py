#!/usr/bin/env python3
"""Create a recipient-encrypted, transaction-consistent Market Stack backup."""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import subprocess
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path


def create_backup(database: Path, config: Path, output: Path, recipient: str, identity_key: Path | None) -> None:
    if not re.fullmatch(r"[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64}", recipient):
        raise ValueError("Use the full fingerprint of the approved backup encryption key.")
    if not database.is_file() or not config.is_file():
        raise ValueError("An existing SQLite database and matching configuration file are required.")
    if identity_key is not None and not identity_key.is_file():
        raise ValueError("The supplied backend identity key file does not exist.")
    if output.exists():
        raise FileExistsError("The backup archive already exists.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ananta-backup-", dir=output.parent) as temporary_directory:
        staging = Path(temporary_directory)
        snapshot = staging / "app.db"
        encrypted = staging / "backup.gpg"
        with (
            closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(snapshot)) as target,
        ):
            source.backup(target)
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("The SQLite snapshot failed its integrity check.")
        with encrypted.open("xb") as destination:
            os.chmod(encrypted, 0o600)
            with subprocess.Popen(
                ["gpg", "--batch", "--no-tty", "--trust-model", "always", "--encrypt", "--recipient", recipient],
                stdin=subprocess.PIPE,
                stdout=destination,
            ) as encrypt:
                assert encrypt.stdin is not None
                with encrypt.stdin, tarfile.open(fileobj=encrypt.stdin, mode="w|gz") as archive:
                    archive.add(snapshot, arcname="app.db", recursive=False)
                    archive.add(config, arcname="ananta-market-stack.env", recursive=False)
                    if identity_key is not None:
                        archive.add(identity_key, arcname="backend-secret", recursive=False)
                if encrypt.wait() != 0:
                    raise RuntimeError("Backup encryption failed.")
            destination.flush()
            os.fsync(destination.fileno())
        os.link(encrypted, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--identity-key", type=Path, help="Backend identity key file for Compose installations.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--recipient-fingerprint", required=True)
    args = parser.parse_args()
    create_backup(args.database, args.config, args.output, args.recipient_fingerprint, args.identity_key)


if __name__ == "__main__":
    main()

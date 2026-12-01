#!/usr/bin/env python3
"""Mirror a signed GitHub desktop release. A local directory also works offline."""
import argparse
import base64
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.services.desktop_release_feed import VERSION, read_channel


def stage(source, dest, expected):
    raw, release = read_channel(source / "channel.json")
    version = release["version"]
    if expected and expected != version:
        raise ValueError("Tag and signed release disagree")
    with tempfile.TemporaryDirectory(dir=dest) as scratch:
        directory = Path(scratch) / version
        directory.mkdir(mode=0o755)
        for f in release["files"]:
            target = directory / f["name"]
            with (source / f["name"]).open("rb") as src, target.open("xb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)
            with target.open("rb") as stream:
                digest = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode()
            if target.stat().st_size != f["size"] or digest != f["sha512"]:
                raise ValueError(f"Size or digest mismatch for {target.name}")
            target.chmod(0o644)
        channel = directory / "channel.json"
        channel.write_bytes(raw)
        channel.chmod(0o644)
        if (dest / version).exists():
            old, _ = read_channel(dest / version / "channel.json")
            if old != raw:
                raise ValueError("A different build already occupies this version")
            # Check the retained artifacts before publishing their index.
            for f in release["files"]:
                with (dest / version / f["name"]).open("rb") as stream:
                    if base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode() != f["sha512"]:
                        raise ValueError("Previously mirrored artifact is damaged")
        else:
            directory.rename(dest / version)
        # Do not move a live channel backward when two jobs race.
        if (dest / "channel.json").exists():
            _, current = read_channel(dest / "channel.json")
            if tuple(map(int, current["version"].split("."))) > tuple(map(int, version.split("."))):
                raise ValueError("The active channel already has a newer release")
        pointer = Path(scratch) / "channel.json"
        pointer.write_bytes(raw)
        pointer.chmod(0o644)
        os.replace(pointer, dest / "channel.json")
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=Path("/data/desktop-releases"))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--tag", help="Default: latest stable release on GitHub")
    args = parser.parse_args()
    dest = args.destination
    dest.mkdir(parents=True, exist_ok=True)
    repo = "manasijatech/ananta-electron-app"
    with (dest / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.source:
            print(stage(args.source, dest, args.tag.removeprefix("v") if args.tag else None))
            return
        tag = args.tag or subprocess.check_output(["gh", "release", "view", "-R", repo, "--json", "tagName", "--jq", ".tagName"], text=True).strip()
        if not tag.startswith("v") or not VERSION.fullmatch(tag[1:]):
            raise ValueError("Expected a stable desktop release tag")
        if (dest / "channel.json").exists() and read_channel(dest / "channel.json")[1]["version"] == tag[1:]:
            print(f"{tag} is current")
            return
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["gh", "release", "download", tag, "-R", repo, "-D", tmp, "-p", "channel.json", "-p", "Ananta-Desktop-*"], check=True)
            print(stage(Path(tmp), dest, tag[1:]))


if __name__ == "__main__":
    main()

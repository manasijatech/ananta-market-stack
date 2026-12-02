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
        directory.mkdir()
        directory.chmod(0o755)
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
            (dest / version).chmod(0o755)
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



def sync_registry(registry, dest, expected, *, layout=False):
    """Fetch the signed index first, then only layers named in that index."""
    import json
    import re
    flags = ["--oci-layout"] if layout else []
    tag = "desktop-" + (expected or "stable")
    raw = subprocess.check_output(["oras", "manifest", "fetch", *flags, f"{registry}:{tag}"], timeout=45)
    manifest = json.loads(raw)
    if manifest.get("artifactType") != "application/vnd.manasija.ananta.desktop.release.v1":
        raise ValueError("Expected a desktop installer package")
    layers = {}
    for layer in manifest["layers"]:
        name = layer.get("annotations", {}).get("org.opencontainers.image.title")
        if not name or name in layers or not re.fullmatch(r"sha256:[0-9a-f]{64}", layer["digest"]):
            raise ValueError("Invalid installer package descriptor")
        layers[name] = layer
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        def fetch(name, limit):
            layer = layers[name]
            if not isinstance(layer["size"], int) or not 0 < layer["size"] <= limit:
                raise ValueError("Invalid package layer size")
            subprocess.run(["oras", "blob", "fetch", *flags, "--output", str(source / name),
                            registry + "@" + layer["digest"]], check=True, timeout=600)
        fetch("channel.json", 65536)
        channel, release = read_channel(source / "channel.json")
        if expected and expected != release["version"]:
            raise ValueError("Package and signed version disagree")
        if (dest / "channel.json").exists() and read_channel(dest / "channel.json")[0] == channel:
            return release["version"] + " is current"
        for f in release["files"]:
            if layers[f["name"]]["size"] != f["size"]:
                raise ValueError("Package disagrees with signed file size")
            fetch(f["name"], f["size"])
        return stage(source, dest, expected)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=Path("/data/desktop-releases"))
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source", type=Path)
    source.add_argument("--registry", help="Mirror signed OCI layers using ORAS (for example ghcr.io/manasijatech/ananta-desktop)")
    parser.add_argument("--tag", help="Default: latest stable release on GitHub")
    args = parser.parse_args()
    dest = args.destination
    if not dest.exists():
        dest.mkdir(parents=True, exist_ok=True)
        dest.chmod(0o755)
    repo = "manasijatech/ananta-electron-app"
    with (dest / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.tag and not VERSION.fullmatch(args.tag.removeprefix("v")):
            raise ValueError("Expected a stable desktop release tag")
        if args.registry:
            if args.registry.startswith("-") or ":" in args.registry or "@" in args.registry:
                raise ValueError("Pass a registry repository without a tag or digest")
            print(sync_registry(args.registry, dest, args.tag.removeprefix("v") if args.tag else None))
            return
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

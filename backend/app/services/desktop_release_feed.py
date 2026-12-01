"""Signed desktop releases mirrored by the deployment operator."""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_der_public_key

PUBLIC_KEY = "MCowBQYDK2VwAyEAmYg9L/15xngV9S8xXs77MISQqQP0HUjIThfdAuPjNaI="
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", re.ASCII)
PLATFORMS = {"win32": ("win", {"exe"}), "linux": ("linux", {"AppImage"}), "darwin": ("mac", {"dmg", "zip"})}


def release_root() -> Path:
    return Path(os.environ.get("ANANTA_DESKTOP_RELEASE_DIR", "/data/desktop-releases"))


def read_channel(path: Path, public_key: str = PUBLIC_KEY) -> tuple[bytes, dict]:
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Invalid desktop release manifest")
    envelope = json.loads(raw)
    payload = base64.b64decode(envelope["payload"], validate=True)
    signature = base64.b64decode(envelope["signature"], validate=True)
    load_der_public_key(base64.b64decode(public_key)).verify(signature, payload)
    data = json.loads(payload)
    version = data["version"]
    if not VERSION.fullmatch(version) or not isinstance(data["files"], list) or not data["files"]:
        raise ValueError("Invalid desktop release")
    names = set()
    for item in data["files"]:
        os_name, extensions = PLATFORMS[item["platform"]]
        name, arch = item["name"], item["arch"]
        suffix = "x86_64" if os_name == "linux" and arch == "x64" else arch
        if (arch not in {"x64", "arm64", "universal"} or name in names or not isinstance(item["size"], int)
                or item["size"] <= 0 or len(base64.b64decode(item["sha512"], validate=True)) != 64
                or name not in {f"Ananta-Desktop-{version}-{os_name}-{suffix}.{ext}" for ext in extensions}):
            raise ValueError("Invalid desktop release file")
        names.add(name)
    return raw, data

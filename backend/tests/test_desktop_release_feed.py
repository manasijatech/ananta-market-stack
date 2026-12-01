import base64
import hashlib
import importlib.util
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.v1 import desktop_releases as api
from app.services import desktop_release_feed as feed


def test_release_mirror_and_downloads(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode()
    source = tmp_path / "source"
    dest = tmp_path / "dest"
    source.mkdir()
    dest.mkdir()
    write = source / "Ananta-Desktop-0.1.0-linux-x86_64.AppImage"
    write.write_bytes(b"fake installer")
    payload = json.dumps({"version": "0.1.0", "date": "2026-11-30T00:00:00Z", "files": [{
        "name": write.name, "platform": "linux", "arch": "x64", "size": write.stat().st_size,
        "sha512": base64.b64encode(hashlib.sha512(write.read_bytes()).digest()).decode(),
    }]}).encode()
    raw = json.dumps({"payload": base64.b64encode(payload).decode(),
                      "signature": base64.b64encode(key.sign(payload)).decode()}).encode()
    (source / "channel.json").write_bytes(raw)
    spec = importlib.util.spec_from_file_location("sync_desktop", Path(__file__).resolve().parents[2] / "scripts/sync-desktop-release.py")
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    checked = lambda path: feed.read_channel(path, public_key)
    monkeypatch.setattr(sync, "read_channel", checked)
    monkeypatch.setattr(api, "read_channel", checked)
    monkeypatch.setenv("ANANTA_DESKTOP_RELEASE_DIR", str(dest))
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    assert client.get("/releases").status_code == 404
    assert sync.stage(source, dest, "0.1.0") == "0.1.0"
    assert sync.stage(source, dest, "0.1.0") == "0.1.0"
    assert (dest / "0.1.0").stat().st_mode & 0o005 == 0o005
    assert client.get("/releases/channel.json").content == raw
    href = client.get("/releases").json()["files"][0]["href"].removeprefix("/api/v1/desktop-audio")
    assert client.get(href).content == write.read_bytes()
    assert not client.head(href).content
    assert client.get("/releases/0.1.0/channel.json").status_code == 404
    write.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        sync.stage(source, dest, "0.1.0")
    assert client.get(href).content == b"fake installer"
    tampered = json.loads(raw)
    tampered["signature"] = base64.b64encode(b"0" * 64).decode()
    (dest / "channel.json").write_text(json.dumps(tampered))
    assert client.get("/releases").status_code == 503

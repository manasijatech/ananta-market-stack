from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from cryptography.exceptions import InvalidSignature

from app.services.desktop_release_feed import VERSION, read_channel, release_root

router = APIRouter()


def channel(directory):
    try:
        return read_channel(directory / "channel.json")
    except FileNotFoundError:
        raise HTTPException(404, "No desktop release is available.")
    except (OSError, ValueError, KeyError, TypeError, InvalidSignature):
        raise HTTPException(503, "The desktop release could not be verified.")


@router.get("/releases")
def available_downloads():
    _, manifest = channel(release_root())
    version = manifest["version"]
    return JSONResponse({
        "version": version,
        "files": [{"platform": f["platform"], "arch": f["arch"], "size": f["size"],
                   "href": f'/api/v1/desktop-audio/releases/{version}/{f["name"]}'}
                  for f in manifest["files"] if not f["name"].endswith(".zip")],
    }, headers={"Cache-Control": "no-cache"})


@router.get("/releases/channel.json")
def signed_channel():
    raw, _ = channel(release_root())
    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-cache"})


@router.api_route("/releases/{version}/{name}", methods=["GET", "HEAD"])
def installer(version: str, name: str):
    directory = release_root() / version
    if not VERSION.fullmatch(version) or directory.is_symlink():
        raise HTTPException(404)
    _, manifest = channel(directory)
    file = next((f for f in manifest["files"] if f["name"] == name), None)
    if not file or manifest["version"] != version:
        raise HTTPException(404)
    path = directory / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size != file["size"]:
        raise HTTPException(503, "The installer is unavailable.")
    return FileResponse(path, media_type="application/octet-stream", filename=name,
                        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

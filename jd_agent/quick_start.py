"""Prepare private, unpacked browser copies with short-lived pairing grants."""
import hashlib
import json
import os
import shutil


def extension_folders(root):
    folders = {}
    for browser in ("chrome", "edge"):
        path = (root / "data" / ("extension-" + browser)).resolve()
        if path.parent != (root / "data").resolve():
            raise ValueError("扩展目录必须位于本机 data 文件夹。")
        encoded = str(path).encode("utf-16le" if os.name == "nt" else "utf-8")
        digest = hashlib.sha256(encoded).hexdigest()[:32]
        owner = "".join(chr(97 + int(n, 16)) for n in digest)
        folders[owner] = path
    return folders


def prepare_extensions(root, folders, access, port):
    for owner, folder in folders.items():
        folder.mkdir(parents=True, exist_ok=True)
        for asset in (root / "browser_extension").iterdir():
            if asset.suffix in {".js", ".html", ".css", ".svg"} or asset.name == "manifest.json":
                shutil.copyfile(asset, folder / asset.name)
        grant = access.issue(owner)
        (folder / "local-pair.json").write_text(
            json.dumps({"port": port, "owner": owner, "code": grant["code"]}), encoding="utf-8")
        print(f"本机专属扩展（请勿分发）：{folder}", flush=True)

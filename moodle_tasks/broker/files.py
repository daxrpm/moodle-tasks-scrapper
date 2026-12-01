"""Downloads land in a directory the agent's user can read but not write."""
from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from ..client import Moodle

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_NAME_BYTES = 200


def safe_filename(raw: str) -> str:
    name = PurePosixPath(raw).name
    name = re.sub(r"[^\w .()\-]", "_", name).lstrip(". ")
    if len(name.encode()) <= MAX_NAME_BYTES:
        return name or "archivo"
    suffix = PurePosixPath(name).suffix
    if len(suffix.encode()) > 20:
        suffix = ""
    room = MAX_NAME_BYTES - len(suffix.encode())
    return name.removesuffix(suffix).encode()[:room].decode(errors="ignore") + suffix


class Outbox:
    def __init__(self, root: Path):
        self.root = root

    def fetch(self, m: Moodle, url: str) -> dict:
        name = safe_filename(unquote(urlsplit(url).path.rsplit("/", 1)[-1]))
        folder = self.root / secrets.token_hex(8)
        folder.mkdir(mode=0o750, parents=True)
        try:
            folder.chmod(0o750)  # mkdir's mode is cut down by the service's umask
            partial = folder / ".part"
            size = m.download(url, partial, MAX_FILE_BYTES)
            target = partial.rename(folder / name)
            target.chmod(0o640)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {"path": f"{folder.name}/{name}", "filename": name, "size": size}

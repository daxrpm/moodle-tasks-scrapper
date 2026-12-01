"""Downloads land in a directory the agent's user can read but not write."""
from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from ..client import Moodle

MAX_FILE_BYTES = 50 * 1024 * 1024


def safe_filename(raw: str) -> str:
    name = PurePosixPath(raw).name
    name = re.sub(r"[^\w .()\-]", "_", name).lstrip(". ")
    return name[-150:] or "archivo"


class Outbox:
    def __init__(self, root: Path):
        self.root = root

    def fetch(self, m: Moodle, url: str) -> dict:
        name = safe_filename(unquote(urlsplit(url).path.rsplit("/", 1)[-1]))
        folder = self.root / secrets.token_hex(8)
        folder.mkdir(mode=0o750, parents=True)
        try:
            partial = folder / ".part"
            size = m.download(url, partial, MAX_FILE_BYTES)
            target = partial.rename(folder / name)
            target.chmod(0o640)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {"path": f"{folder.name}/{name}", "filename": name, "size": size}

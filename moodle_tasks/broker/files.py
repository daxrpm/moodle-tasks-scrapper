"""Downloads land in a directory the agent's user can read but not write."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import stat
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Frozen:
    name: str
    path: Path
    size: int
    sha256: str


def _plain_name(name: str) -> bool:
    return bool(name) and name == PurePosixPath(name).name and not name.startswith(".") \
        and "\\" not in name and "\x00" not in name


def freeze(inbox: Path, names: list[str], dest: Path, max_bytes: int = MAX_FILE_BYTES,
           max_files: int = 10) -> list[Frozen]:
    """Copies files out of the agent-writable inbox into a private directory.

    Files are opened relative to the inbox without following links, so a name
    can neither climb out of it nor point at a secret through a symlink. What
    gets uploaded is the copy, never the original.
    """
    if not names:
        raise ValueError("Indica al menos un archivo de la bandeja")
    if len(names) > max_files or len(set(names)) != len(names):
        raise ValueError("Demasiados archivos o nombres repetidos")
    for name in names:
        if not _plain_name(name):
            raise ValueError(f"Nombre de archivo no válido: {name!r}")
    try:
        dir_fd = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise ValueError("La bandeja de entrada no existe") from None
    frozen: list[Frozen] = []
    try:
        dest.mkdir(mode=0o700, parents=True)
        for name in names:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
            except OSError:
                raise ValueError(
                    f"No se puede abrir {name!r} en la bandeja (¿existe? ¿es un enlace?)") from None
            if not stat.S_ISREG(os.fstat(fd).st_mode):  # before wrapping: a directory opens fine
                os.close(fd)
                raise ValueError(f"{name!r} no es un archivo regular")
            with os.fdopen(fd, "rb") as source:
                digest, size, target = hashlib.sha256(), 0, dest / name
                with target.open("xb") as out:
                    while chunk := source.read(65536):
                        size += len(chunk)
                        if size > max_bytes:
                            raise ValueError(f"{name!r} supera {max_bytes} bytes")
                        digest.update(chunk)
                        out.write(chunk)
            frozen.append(Frozen(name, target, size, digest.hexdigest()))
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        os.close(dir_fd)
    return frozen

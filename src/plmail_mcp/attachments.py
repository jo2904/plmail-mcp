"""The one folder attachments go through, and the text of what lands in it.

The server holds the app password and may run outside the agent's sandbox, so
it reads and writes files in `attachments_dir` and nowhere else: otherwise
"attach this file" would mail out any file the server can read, its own config
included. The agent can usually write in that folder, so every step down is
opened with O_NOFOLLOW: a symlink planted there leads nowhere.
"""

from __future__ import annotations

import io
import os
import re
import stat
from pathlib import Path

from .jmap import JmapError

MAX_BYTES = 50_000_000  # plMail's maxSizeUpload


def _open_dir(root: Path, parts: tuple[str, ...], create: bool) -> int:
    """A descriptor on root/parts, following no symlink below root."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def safe_name(name: str | None) -> str:
    """A file name from a mail header, made harmless: no path, no control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", (name or "").replace("\\", "/").rsplit("/", 1)[-1]).lstrip(".")
    stem, ext = os.path.splitext(name)
    # A file name is at most 255 bytes, not characters.
    stem = stem.encode()[:180].decode(errors="ignore")
    ext = ext.encode()[:20].decode(errors="ignore")
    return stem + ext or "attachment"


def save(root: Path, folder: str, name: str, data: bytes) -> Path:
    try:
        fd = _open_dir(root, (folder,), create=True)
        try:
            try:
                os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                pass
            out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            with os.fdopen(out, "wb") as fh:
                fh.write(data)
        finally:
            os.close(fd)
    except OSError as exc:
        raise JmapError(f"cannot save {name!r} in {root}: {exc.strerror}") from exc
    return root / folder / name


def read(root: Path, path: str) -> tuple[str, bytes]:
    """(name, content) of a file given relative to root, or absolute inside it."""
    given = Path(path).expanduser()
    if given.is_absolute():
        for base in (root, root.resolve()):
            if given.is_relative_to(base):
                given = given.relative_to(base)
                break
    if given.is_absolute() or ".." in given.parts or not given.parts:
        raise JmapError(f"{path!r} is outside the attachments folder; put the file in {root} first")
    try:
        fd = _open_dir(root, given.parts[:-1], create=False)
        try:
            # O_NONBLOCK: opening a FIFO would otherwise hang the server.
            src = os.open(given.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        finally:
            os.close(fd)
        with os.fdopen(src, "rb") as fh:
            if not stat.S_ISREG(os.fstat(src).st_mode):
                raise JmapError(f"{path!r} is not a regular file")
            data = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise JmapError(f"cannot read {path!r} in {root} (symlinks are not followed): {exc.strerror}") from exc
    if len(data) > MAX_BYTES:
        raise JmapError(f"{path!r} is over plMail's {MAX_BYTES // 1_000_000} MB limit")
    return given.name, data


def extract_text(data: bytes, content_type: str, name: str) -> str | None:
    """The text of a text or PDF file, or None when there is none to give."""
    if content_type == "application/pdf" or name.lower().endswith(".pdf"):
        from pypdf import PdfReader

        try:
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        except Exception:  # a broken or encrypted PDF is still saved to disk
            return None
        return text.strip() or None
    if content_type.startswith("text/") or content_type in ("application/json", "application/xml"):
        return data.decode("utf-8", errors="replace")
    return None

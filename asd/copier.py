"""Copy one frame with verification. Never overwrites anything.

The frame is read from the ASIAIR once: the data goes to a temporary file on the drive while
a SHA-256 checksum is worked out from the same bytes. The temporary file is then read back from
the drive and checksummed again. Only if both checksums and the size match is it renamed into
place, and only if no file of that name has appeared meanwhile.
"""

import hashlib
import os
import sys

COPIED, ALREADY, CONFLICT, FAILED, MISMATCH = 0, 10, 20, 30, 31
CHUNK = 1024 * 1024


def _tidy_appledouble(path: str):
    """macOS adds a "._name" companion file on drives without Apple metadata support (exFAT,
    FAT32, many network drives). Remove the one for a file or folder this program just made,
    never anything else."""
    if sys.platform != "darwin":
        return
    head, tail = os.path.split(path)
    try:
        os.remove(os.path.join(head, "._" + tail))
    except OSError:
        pass


def _makedirs(destdir: str):
    new = []
    d = destdir
    while d and not os.path.isdir(d):
        new.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    os.makedirs(destdir, exist_ok=True)
    for d in new:
        _tidy_appledouble(d)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                return h.hexdigest()
            h.update(b)


def copy_verify(source, rel: str, size: int, destdir: str) -> int:
    """size -1: the device couldn't say. Then the copy must match the length it gives when sending."""
    name = rel.rsplit("/", 1)[-1]
    dest = os.path.join(destdir, name)
    tmp = os.path.join(destdir, f".{name}.partial")

    if os.path.lexists(dest):
        try:
            return ALREADY if size < 0 or os.path.getsize(dest) == size else CONFLICT
        except OSError:
            return CONFLICT

    try:
        if not os.path.isdir(destdir):
            _makedirs(destdir)
        for p in (tmp,):
            if os.path.lexists(p):
                os.remove(p)
    except OSError:
        return FAILED

    h = hashlib.sha256()
    try:
        with source.open(rel) as src, open(tmp, "wb") as out:
            if size < 0:
                size = getattr(src, "length", None) or -1
            while True:
                b = src.read(CHUNK)
                if not b:
                    break
                h.update(b)
                out.write(b)
            out.flush()
            os.fsync(out.fileno())
    except Exception:
        _remove(tmp)
        return FAILED
    _tidy_appledouble(tmp)

    try:
        ok = os.path.getsize(tmp) == size and _sha256_file(tmp) == h.hexdigest()
    except OSError:
        ok = False
    if not ok:
        _remove(tmp)
        return MISMATCH

    mtime = source.mtime(rel)
    if mtime is not None:
        try:
            os.utime(tmp, (mtime, mtime))
        except OSError:
            pass

    if os.path.lexists(dest):          # appeared while copying: keep whatever is there
        _remove(tmp)
        return CONFLICT
    try:
        if os.name == "nt":
            os.rename(tmp, dest)        # refuses to replace an existing file on Windows
        else:
            os.link(tmp, dest)          # refuses to replace, where the drive supports links
            _remove(tmp)
    except FileExistsError:
        _remove(tmp)
        return CONFLICT
    except OSError:
        # exFAT and some network drives have no hard links: check, then rename.
        try:
            if os.path.lexists(dest):
                _remove(tmp)
                return CONFLICT
            os.rename(tmp, dest)
        except OSError:
            _remove(tmp)
            return FAILED
    _tidy_appledouble(dest)
    return COPIED


def _remove(path: str):
    try:
        os.remove(path)
    except OSError:
        pass
    _tidy_appledouble(path)

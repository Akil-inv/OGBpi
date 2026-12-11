"""Previews of photos on the vault, cached on the boot card.

Raw files carry a JPEG preview inside: for NEF (and other TIFF-based raws) it is
found by reading the TIFF directories, without exiftool. The JPEG is decoded at a
reduced size (libjpeg scaling), so a preview takes a fraction of a second.

Cache: <data>/screen/thumbs/<vault id>/<key>.<size>.jpg, keyed by path, size and
modification time, so a changed or removed file is never shown from the cache.
Before anything is drawn the file must still exist on the vault.
"""

import hashlib
import io
import os
import struct

from PIL import Image

SIZES = {"grid": (192, 128), "view": (960, 640)}


def _tiff_jpegs(f):
    """(offset, length) of every embedded JPEG in a TIFF-based file."""
    f.seek(0)
    head = f.read(8)
    if head[:2] == b"II":
        e = "<"
    elif head[:2] == b"MM":
        e = ">"
    else:
        return []
    if struct.unpack(e + "H", head[2:4])[0] != 42:
        return []
    first = struct.unpack(e + "I", head[4:8])[0]
    found, seen, todo = [], set(), [first]
    while todo and len(seen) < 64:
        off = todo.pop()
        if off in seen or off < 8:
            continue
        seen.add(off)
        f.seek(off)
        n_raw = f.read(2)
        if len(n_raw) < 2:
            continue
        n = struct.unpack(e + "H", n_raw)[0]
        if n > 1000:
            continue
        tags = {}
        for _ in range(n):
            ent = f.read(12)
            if len(ent) < 12:
                break
            tag, typ, cnt = struct.unpack(e + "HHI", ent[:8])
            val = ent[8:12]
            if tag == 0x014A:  # SubIFDs
                if cnt == 1:
                    todo.append(struct.unpack(e + "I", val)[0])
                else:
                    ptr = struct.unpack(e + "I", val)[0]
                    pos = f.tell()
                    f.seek(ptr)
                    todo.extend(struct.unpack(e + "I" * min(cnt, 16), f.read(4 * min(cnt, 16))))
                    f.seek(pos)
            elif tag in (0x0201, 0x0202, 0x0111, 0x0117, 0x0103) and cnt == 1:
                tags[tag] = struct.unpack(e + "I", val)[0] if typ == 4 else struct.unpack(e + "H", val[:2])[0]
        nxt = f.read(4)
        if len(nxt) == 4:
            todo.append(struct.unpack(e + "I", nxt)[0])
        if 0x0201 in tags and 0x0202 in tags:
            found.append((tags[0x0201], tags[0x0202]))
        elif tags.get(0x0103) in (6, 7) and 0x0111 in tags and 0x0117 in tags:
            found.append((tags[0x0111], tags[0x0117]))
    return found


def preview_bytes(path):
    """The largest embedded JPEG, or the file itself if it is a JPEG."""
    with open(path, "rb") as f:
        if f.read(2) == b"\xff\xd8":
            f.seek(0)
            return f.read()
        best = None
        for off, ln in _tiff_jpegs(f):
            if ln > 0 and (best is None or ln > best[1]):
                best = (off, ln)
        if best:
            f.seek(best[0])
            data = f.read(best[1])
            if data[:2] == b"\xff\xd8":
                return data
    return None


def make(path, size):
    data = preview_bytes(path)
    if not data:
        return None
    im = Image.open(io.BytesIO(data))
    im.draft("RGB", size)  # libjpeg scaled decode
    im = im.convert("RGB")
    im.thumbnail(size, Image.Resampling.BILINEAR)
    return im


class Cache:
    def __init__(self, root):
        self.root = root

    def key(self, vault_id, path):
        st = os.stat(path)
        h = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]
        return os.path.join(self.root, vault_id or "none", h)

    def get(self, vault_id, path, kind="grid"):
        """A PIL image, or None if the file is gone or has no preview."""
        if not os.path.isfile(path):
            return None
        try:
            base = self.key(vault_id, path)
        except OSError:
            return None
        cached = f"{base}.{kind}.jpg"
        try:
            return Image.open(cached).convert("RGB")
        except (OSError, ValueError):
            pass
        try:
            im = make(path, SIZES[kind])
        except (OSError, ValueError, struct.error):
            im = None
        if im is not None:
            try:
                os.makedirs(os.path.dirname(cached), exist_ok=True)
                tmp = cached + ".tmp"
                im.save(tmp, "JPEG", quality=82)
                os.replace(tmp, cached)
            except OSError:
                pass
        return im


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def meta(path):
    """Camera, lens and exposure from the file's EXIF (JPEG or TIFF-based raw). {} if none."""
    try:
        with open(path, "rb") as f:
            head = f.read(2)
            f.seek(0)
            if head == b"\xff\xd8":
                with Image.open(f) as im:
                    ex = im.getexif()
            else:  # NEF and other TIFF-based raws: the tags are near the start
                ex = Image.Exif()
                ex.load(f.read(1 << 20))
        sub = ex.get_ifd(0x8769)
    except Exception:  # noqa: BLE001 (unreadable metadata is not an error)
        return {}
    out = {}
    model = str(ex.get(0x0110, "")).strip("\x00 ")
    make = str(ex.get(0x010F, "")).strip("\x00 ").split(" ")[0]
    if model:
        out["camera"] = model if model.upper().startswith(make.upper()) else f"{make} {model}".strip()
    lens = str(sub.get(0xA434, "")).strip("\x00 ")
    if lens:
        out["lens"] = lens
    t = _num(sub.get(0x829A))
    if t:
        out["shutter"] = f"1/{round(1 / t)} s" if t < 1 else f"{t:g} s"
    fn = _num(sub.get(0x829D))
    if fn:
        out["aperture"] = f"f/{fn:g}"
    iso = sub.get(0x8827)
    if isinstance(iso, tuple):
        iso = iso[0] if iso else None
    if iso:
        out["iso"] = f"ISO {iso}"
    fl = _num(sub.get(0x920A))
    if fl:
        out["focal"] = f"{fl:g} mm"
    taken = str(sub.get(0x9003) or ex.get(0x0132) or "").strip("\x00 ")
    if taken:
        out["taken"] = taken[:16].replace(":", "-", 2)
    return out

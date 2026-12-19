"""
EPUB editor — edits title, author, cover image, and strips OceanofPDF watermark
blocks.

All writes operate on the EPUB *as a ZIP archive*: only the entries that need
changing are transformed, every other entry is copied byte-for-byte, the result
is written to a temp file in the same directory, and the original is replaced
atomically only on success. This avoids the data-destruction failure mode of
ebooklib's whole-book `write_epub` (which truncates the target before a fragile
re-serialization that can fail on real-world EPUBs).
"""

import html
import io
import os
import posixpath
import re
import shutil
import zipfile
from pathlib import Path
from typing import Callable

from lxml import etree
from PIL import Image

import opf

_SUPPORTED_FORMATS = {"JPEG", "PNG", "WEBP"}

MAX_COVER_SIZE = (600, 900)

# Cover entry extension → (Pillow format, media-type). A replaced cover is
# re-encoded in the format its archive entry already declares, so the bytes
# always match the entry's name and manifest media-type.
_COVER_FORMATS = {
    ".jpg":  ("JPEG", "image/jpeg"),
    ".jpeg": ("JPEG", "image/jpeg"),
    ".png":  ("PNG",  "image/png"),
    ".webp": ("WEBP", "image/webp"),
}

# Match a <div>/<p> block that contains an oceanofpdf.com reference WITHOUT
# crossing into any nested block of the same type (the negative lookahead keeps
# the match isolated to the single watermark block, so surrounding content is
# left byte-for-byte untouched). DOTALL lets the block span multiple lines.
#
# A match is only a *candidate*: a chapter wrapped in one <div> with the
# watermark in a <p> inside it also matches the div pattern, so every candidate
# must additionally pass _is_watermark_only() before it is removed.
_OCEAN_DIV_RE = re.compile(
    r"<div\b(?:(?!</?div\b).)*?oceanofpdf\.com(?:(?!</?div\b).)*?</div\s*>",
    re.IGNORECASE | re.DOTALL,
)
_OCEAN_P_RE = re.compile(
    r"<p\b(?:(?!</?p\b).)*?oceanofpdf\.com(?:(?!</?p\b).)*?</p\s*>",
    re.IGNORECASE | re.DOTALL,
)

_TAG_RE = re.compile(r"<[^>]+>")
_OCEAN_TEXT_RE = re.compile(r"(?:https?://)?(?:www\.)?oceanofpdf\.com/?", re.IGNORECASE)

# A genuine watermark block holds nothing but the site reference and maybe a
# few words ("Downloaded from ..."). Anything with more visible text than this
# is real book content that merely contains the watermark, and is left alone.
_MAX_WATERMARK_RESIDUE = 40


def _is_watermark_only(block: str) -> bool:
    """Return True if an HTML block's visible text is essentially just the watermark."""
    text = html.unescape(_TAG_RE.sub("", block))
    text = _OCEAN_TEXT_RE.sub("", text)
    residue = re.sub(r"[\W_]+", "", text)
    return len(residue) <= _MAX_WATERMARK_RESIDUE


def _strip_watermark_blocks(text: str) -> "tuple[str, int]":
    """Remove watermark-only <div>/<p> blocks from text; return (new_text, removed)."""
    removed = 0

    def _drop(match: "re.Match[str]") -> str:
        nonlocal removed
        if not _is_watermark_only(match.group(0)):
            return match.group(0)
        removed += 1
        return ""

    # Divs first so a wrapper div that holds only the watermark goes as a unit;
    # a div holding real content is kept and its watermark <p> is caught next.
    text = _OCEAN_DIV_RE.sub(_drop, text)
    text = _OCEAN_P_RE.sub(_drop, text)
    return text, removed


# transform(name, data) -> (new_data, changed)
Transform = Callable[[str, bytes], "tuple[bytes, bool]"]


# ---------------------------------------------------------------------------
# Safe ZIP-level rewrite core
# ---------------------------------------------------------------------------


def _rewrite_epub(
    book_path: Path,
    transform: Transform,
    extra_entries: dict[str, bytes] | None = None,
) -> int:
    """Rewrite an EPUB zip entry-by-entry, atomically and with a backup.

    `extra_entries` (archive name → bytes) are appended as new entries; each
    counts as a change.

    `transform(name, data)` is called for every entry and must return
    `(possibly_modified_bytes, changed_flag)`. The new archive is written to a
    sibling temp file; only if it completes is a `.bak` copy made (unless one
    already exists — the first backup is kept forever) and the temp
    `os.replace`d over the original (atomic on the same volume). On any error the
    temp file is removed and the original is left untouched.

    Returns the number of entries reported as changed. If nothing changed, the
    original file is left exactly as-is (no rewrite, no backup).

    Raises FileNotFoundError if the EPUB does not exist.
    """
    if not book_path.exists():
        raise FileNotFoundError(f"EPUB not found: {book_path}")

    tmp_path = book_path.with_name(book_path.name + ".tmp")
    changed_count = 0

    try:
        with zipfile.ZipFile(book_path, "r") as zin:
            infos = zin.infolist()
            # Read everything first so a failure mid-stream can't touch the live
            # file (we only open the temp for writing after this succeeds).
            entries = [(info, zin.read(info.filename)) for info in infos]

        # Apply the transform, recording the new bytes per entry.
        new_entries: list[tuple[zipfile.ZipInfo, bytes]] = []
        for info, data in entries:
            new_data, changed = transform(info.filename, data)
            if changed:
                changed_count += 1
            else:
                new_data = data
            new_entries.append((info, new_data))

        extra_entries = extra_entries or {}
        changed_count += len(extra_entries)

        if changed_count == 0:
            return 0

        # Write the new archive. `mimetype` must be the first entry and stored
        # uncompressed for the EPUB to be valid.
        with zipfile.ZipFile(tmp_path, "w") as zout:
            ordered = sorted(
                new_entries,
                key=lambda pair: 0 if pair[0].filename == "mimetype" else 1,
            )
            for info, data in ordered:
                if info.filename == "mimetype":
                    zout.writestr("mimetype", data, compress_type=zipfile.ZIP_STORED)
                else:
                    zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
            for name, data in extra_entries.items():
                zout.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)

        # Success: back up the original, then atomically swap in the new file.
        # An existing .bak is never overwritten — it is the pristine original
        # from before Libby's first edit, and a later edit must not replace it
        # with an already-modified copy.
        bak_path = book_path.with_name(book_path.name + ".bak")
        if not bak_path.exists():
            shutil.copy2(book_path, bak_path)
        os.replace(tmp_path, book_path)
    except Exception:
        # Never leave a partial temp file behind, and never touch the original.
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return changed_count


# ---------------------------------------------------------------------------
# Public editors
# ---------------------------------------------------------------------------


def strip_oceanofpdf(book_path: Path) -> int:
    """Remove OceanofPDF watermark blocks from every (X)HTML content document.

    Targets <div>/<p> blocks whose visible text is essentially only an
    'oceanofpdf.com' reference (the advertisement OceanofPDF injects into each
    chapter). A block that also holds real content is never removed. All other entries —
    images, CSS, OPF, fonts — are preserved byte-for-byte. Writes a `.bak`
    backup and replaces the file atomically. Returns the total blocks removed.
    """
    total = 0

    def _transform(name: str, data: bytes) -> "tuple[bytes, bool]":
        nonlocal total
        if not name.lower().endswith((".xhtml", ".html", ".htm")):
            return data, False
        text = data.decode("utf-8", errors="surrogateescape")
        text, removed = _strip_watermark_blocks(text)
        if not removed:
            return data, False
        total += removed
        return text.encode("utf-8", errors="surrogateescape"), True

    _rewrite_epub(book_path, _transform)
    return total


def write_metadata(book_path: Path, title: str | None, author: str | None) -> None:
    """Overwrite dc:title and/or dc:creator in the EPUB's OPF metadata.

    None leaves a field alone. An empty author removes every dc:creator.
    Edits only the OPF entry via lxml; all other entries are untouched.
    Writes a `.bak` backup and replaces the file atomically.
    """
    if title is None and author is None:
        return

    opf_name = opf.read_package(book_path).opf_name

    def _transform(name: str, data: bytes) -> "tuple[bytes, bool]":
        if name != opf_name:
            return data, False

        root = etree.fromstring(data)
        metadata = opf.child(root, "metadata")
        if metadata is None:
            raise ValueError("OPF has no <metadata> element")

        def _set(tag: str, value: str) -> None:
            el = metadata.find(f"{{{opf.DC_NS}}}{tag}")
            if el is None:
                el = etree.SubElement(metadata, f"{{{opf.DC_NS}}}{tag}")
            el.text = value

        if title is not None:
            _set("title", title)
        if author == "":
            for el in metadata.findall(f"{{{opf.DC_NS}}}creator"):
                metadata.remove(el)
        elif author is not None:
            _set("creator", author)

        new_data = etree.tostring(
            root, xml_declaration=True, encoding="utf-8", standalone=True
        )
        return new_data, True

    _rewrite_epub(book_path, _transform)


def replace_cover(book_path: Path, image_path: Path) -> None:
    """Set the book's cover to a resized (max 600×900) copy of image_path.

    If the EPUB already has a cover (as resolved by opf.find_cover_entry — the
    same choice the library thumbnail uses), that entry's bytes are replaced,
    re-encoded in the entry's own format. If it has none, a new JPEG entry is
    added and declared as the cover in the OPF. Writes a `.bak` backup and
    replaces the file atomically.

    Raises:
      FileNotFoundError – EPUB or source image missing
      ValueError        – unsupported image format, or unreadable EPUB
    """
    if not book_path.exists():
        raise FileNotFoundError(f"EPUB not found: {book_path}")

    img = Image.open(image_path)
    if img.format not in _SUPPORTED_FORMATS:
        raise ValueError(
            f"Unsupported image format: {img.format!r}. Accepted: JPEG, PNG, WEBP."
        )
    img.thumbnail(MAX_COVER_SIZE)

    package = opf.read_package(book_path)

    if package.cover_entry is None:
        _add_cover(book_path, package.opf_name, _encode_cover(img, "JPEG"))
        return

    cover_entry = package.cover_entry
    extension = posixpath.splitext(cover_entry)[1].lower()
    image_format, _ = _COVER_FORMATS.get(extension, _COVER_FORMATS[".jpg"])
    cover_bytes = _encode_cover(img, image_format)

    def _transform(name: str, data: bytes) -> "tuple[bytes, bool]":
        if name != cover_entry:
            return data, False
        return cover_bytes, True

    _rewrite_epub(book_path, _transform)


def _encode_cover(img: Image.Image, image_format: str) -> bytes:
    """Encode a (pre-sized) image as JPEG, PNG or WEBP bytes."""
    buf = io.BytesIO()
    if image_format == "JPEG":
        img.convert("RGB").save(buf, "JPEG", quality=85)
    else:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        img.save(buf, image_format)
    return buf.getvalue()


def _add_cover(book_path: Path, opf_name: str, jpeg_bytes: bytes) -> None:
    """Add a new JPEG cover entry to an EPUB that has none and declare it in the OPF.

    The image is stored next to the OPF. It is declared both ways readers look
    for a cover: a manifest item with properties="cover-image" (EPUB 3) and a
    <meta name="cover"> pointing at it (EPUB 2, and what Kobo uses).
    """
    with zipfile.ZipFile(book_path, "r") as zf:
        names = set(zf.namelist())

    opf_dir = posixpath.dirname(opf_name)
    stem, n = "libby-cover", 1
    while posixpath.join(opf_dir, f"{stem}.jpg") in names:
        n += 1
        stem = f"libby-cover-{n}"
    href = f"{stem}.jpg"

    def _transform(name: str, data: bytes) -> "tuple[bytes, bool]":
        if name != opf_name:
            return data, False

        root = etree.fromstring(data)
        manifest = opf.child(root, "manifest")
        if manifest is None:
            raise ValueError("OPF has no <manifest> element")

        # Match the manifest's own namespace (bare in sloppy OPFs)
        namespace = etree.QName(manifest).namespace
        def _tag(local: str) -> str:
            """Qualify a tag name with the manifest's namespace, if it has one."""
            return f"{{{namespace}}}{local}" if namespace else local

        item_id = stem
        used_ids = {item.get("id") for item in opf.children(manifest, "item")}
        while item_id in used_ids:
            item_id += "-x"

        item = etree.SubElement(manifest, _tag("item"))
        item.set("id", item_id)
        item.set("href", href)
        item.set("media-type", "image/jpeg")
        if (root.get("version") or "").startswith("3"):
            item.set("properties", "cover-image")

        metadata = opf.child(root, "metadata")
        if metadata is not None:
            for stale in opf.children(metadata, "meta"):
                if stale.get("name") == "cover":
                    metadata.remove(stale)
            meta = etree.SubElement(metadata, _tag("meta"))
            meta.set("name", "cover")
            meta.set("content", item_id)

        new_data = etree.tostring(
            root, xml_declaration=True, encoding="utf-8", standalone=True
        )
        return new_data, True

    _rewrite_epub(
        book_path, _transform,
        extra_entries={posixpath.join(opf_dir, href): jpeg_bytes},
    )

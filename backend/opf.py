"""
Read-only access to an EPUB's package document (OPF).

This is the single place that knows how to find the OPF inside the ZIP, read
Dublin Core metadata from it, and decide which archive entry is the cover
image. Both scanner.py (thumbnails) and editor.py (cover replacement) use it,
so the cover shown in the library is always the one an edit replaces.

Only the entries that are needed (container.xml, the OPF, the cover) are ever
read — chapters, fonts and other images are never loaded.
"""

import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from lxml import etree

DC_NS = "http://purl.org/dc/elements/1.1/"
OPF_NS = "http://www.idpf.org/2007/opf"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

# Lenient parser for *reading* real-world OPFs: recovers from minor
# malformations, never expands entities or touches the network.
_READ_PARSER = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)


class EpubReadError(ValueError):
    """Raised when a file cannot be read as an EPUB (bad ZIP, missing/broken OPF)."""


@dataclass
class Package:
    """The parts of an EPUB's package document that Libby uses."""

    opf_name: str                    # Archive-internal path of the OPF
    title: str | None = None
    author: str | None = None        # First dc:creator
    publisher: str | None = None
    language: str | None = None
    description: str | None = None
    identifier: str | None = None
    cover_entry: str | None = None   # Archive-internal path of the cover image


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def read_package(book_path: Path) -> Package:
    """Open an EPUB and return its metadata and cover entry.

    Raises:
      FileNotFoundError – the file does not exist
      EpubReadError     – not a ZIP, or the container/OPF is missing or unparseable
    """
    if not book_path.exists():
        raise FileNotFoundError(f"EPUB not found: {book_path}")

    try:
        with zipfile.ZipFile(book_path, "r") as zf:
            opf_name = opf_path(zf)
            names = frozenset(zf.namelist())
            root = parse_opf(zf.read(opf_name))
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError, OSError) as exc:
        raise EpubReadError(f"Not a readable EPUB: {book_path.name} ({exc})") from exc

    return Package(
        opf_name=opf_name,
        title=dc_text(root, "title"),
        author=dc_text(root, "creator"),
        publisher=dc_text(root, "publisher"),
        language=dc_text(root, "language"),
        description=dc_text(root, "description"),
        identifier=dc_text(root, "identifier"),
        cover_entry=find_cover_entry(root, opf_name, names),
    )


def read_entry(book_path: Path, name: str) -> bytes:
    """Return the raw bytes of one archive entry."""
    with zipfile.ZipFile(book_path, "r") as zf:
        return zf.read(name)


def opf_path(zf: zipfile.ZipFile) -> str:
    """Return the archive-internal path of the OPF, from META-INF/container.xml."""
    root = etree.fromstring(zf.read("META-INF/container.xml"), _READ_PARSER)
    if root is None:
        raise EpubReadError("EPUB container.xml is empty or unparseable")
    rootfile = root.find(f".//{{{CONTAINER_NS}}}rootfile")
    if rootfile is None:
        rootfile = root.find(".//rootfile")
    if rootfile is None or not rootfile.get("full-path"):
        raise EpubReadError("EPUB container.xml has no rootfile full-path")
    return rootfile.get("full-path")


def parse_opf(data: bytes) -> etree._Element:
    """Parse OPF bytes leniently for reading; raises EpubReadError if hopeless."""
    root = etree.fromstring(data, _READ_PARSER)
    if root is None:
        raise EpubReadError("OPF package document is empty or unparseable")
    return root


def child(root: etree._Element, tag: str) -> etree._Element | None:
    """Return root's direct child <tag>, namespaced or (for sloppy OPFs) bare."""
    el = root.find(f"{{{OPF_NS}}}{tag}")
    if el is None:
        el = root.find(tag)
    return el


def children(parent: etree._Element, tag: str) -> list[etree._Element]:
    """Return parent's direct children <tag>, namespaced and bare."""
    return parent.findall(f"{{{OPF_NS}}}{tag}") + parent.findall(tag)


def dc_text(root: etree._Element, field: str) -> str | None:
    """Return the first non-empty dc:<field> value in the metadata, or None."""
    metadata = child(root, "metadata")
    if metadata is None:
        return None
    for el in metadata.iter(f"{{{DC_NS}}}{field}"):
        text = "".join(el.itertext()).strip()
        if text:
            return text
    return None


_NAME_SUFFIXES = frozenset({"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"})
_NAME_PARTICLES = frozenset({
    "le", "la", "de", "del", "della", "di", "da", "du", "des", "van", "von",
    "der", "den", "ten", "ter", "st.", "st", "mac", "bin", "ibn", "al",
})
_CO_AUTHOR_RE = re.compile(r"\s*(?:&|;|\band\b)\s*", re.IGNORECASE)


def author_sort_key(author: str | None) -> str | None:
    """Return the string to sort an author by ("Herbert, Frank"), or None.

    Derived only from the displayed name, so every book by one author sorts
    together. (The file-as value inside EPUBs is deliberately ignored: in
    real libraries it is often junk such as "Unknown", which scattered an
    author's books across the list.)

    Takes the first listed author and puts the surname first: the last word,
    skipping Jr./III etc. and keeping particles ("Le Guin", "van der Berg").
    Names already written "Last, First" and single-word names are kept as-is.
    """
    if not author or not author.strip():
        return None

    name = _CO_AUTHOR_RE.split(author.strip(), maxsplit=1)[0].strip() or author.strip()
    if "," in name:
        return name
    parts = name.split()
    end = len(parts)                      # surname is parts[start:end]
    if end > 2 and parts[-1].lower() in _NAME_SUFFIXES:
        end -= 1
    start = end - 1
    while start > 1 and parts[start - 1].lower() in _NAME_PARTICLES:
        start -= 1
    if start < 1:
        return name
    rest = parts[:start] + parts[end:]
    return f"{' '.join(parts[start:end])}, {' '.join(rest)}"


def find_cover_entry(
    root: etree._Element, opf_name: str, names: frozenset[str]
) -> str | None:
    """Return the archive-internal path of the cover image, or None.

    Priority (first candidate that exists in the archive and is an image wins):
      1. manifest item with properties="cover-image"            (EPUB 3)
      2. item referenced by <meta name="cover" content="id">    (EPUB 2)
      3. image item whose id or href contains "cover"
      4. first image item in the manifest
    Hrefs are resolved relative to the OPF's directory and URL-decoded.
    """
    manifest = child(root, "manifest")
    if manifest is None:
        return None
    items = children(manifest, "item")
    opf_dir = posixpath.dirname(opf_name)

    def _entry(item: etree._Element) -> str | None:
        """Resolve an image item's href to an existing archive entry."""
        if not _is_image(item):
            return None
        href = (item.get("href") or "").split("#")[0]
        if not href:
            return None
        for candidate in (unquote(href), href):
            name = posixpath.normpath(posixpath.join(opf_dir, candidate))
            if name in names:
                return name
        return None

    # 1. properties="cover-image"
    for item in items:
        if "cover-image" in (item.get("properties") or "").split():
            entry = _entry(item)
            if entry:
                return entry

    # 2. <meta name="cover" content="<manifest id>">
    metadata = child(root, "metadata")
    if metadata is not None:
        by_id = {item.get("id"): item for item in items}
        for meta in children(metadata, "meta"):
            if meta.get("name") == "cover" and meta.get("content") in by_id:
                entry = _entry(by_id[meta.get("content")])
                if entry:
                    return entry

    # 3. id/href containing "cover"   4. first image
    fallback: str | None = None
    for item in items:
        entry = _entry(item)
        if entry is None:
            continue
        if "cover" in f"{item.get('id', '')} {item.get('href', '')}".lower():
            return entry
        if fallback is None:
            fallback = entry
    return fallback


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def _is_image(item: etree._Element) -> bool:
    """True if a manifest item is a raster image (by media-type, else extension)."""
    media_type = (item.get("media-type") or "").lower()
    if media_type:
        return media_type.startswith("image/") and "svg" not in media_type
    return (item.get("href") or "").lower().endswith(_IMAGE_EXTENSIONS)

"""Upload validation. Nothing client-supplied (filename, MIME type) is trusted."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass

EXTENSIONS = {"pdf": "pdf", "txt": "txt", "md": "md", "markdown": "md", "csv": "csv"}
MAX_FILENAME = 200


class InvalidUpload(ValueError):
    pass


@dataclass(frozen=True)
class ValidatedFile:
    filename: str
    source_type: str
    data: bytes
    content_hash: str


def safe_filename(raw: str) -> str:
    """The name is only displayed (bytes live in Postgres), but we still reject anything
    that could become a path, a header injection or a spoofed extension later."""
    name = unicodedata.normalize("NFKC", raw or "").strip()
    if not name or len(name) > MAX_FILENAME:
        raise InvalidUpload("Filename is empty or too long")
    if "/" in name or "\\" in name or name.startswith("."):
        raise InvalidUpload("Filename must not contain a path or start with a dot")
    # Cc = control characters (incl. NUL, CR, LF); Cf = invisible (e.g. right-to-left override).
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in name):
        raise InvalidUpload("Filename contains control or invisible characters")
    if re.search(r'[<>:"|?*]', name):
        raise InvalidUpload("Filename contains reserved characters")
    return name


def validate_upload(raw_name: str, data: bytes, max_bytes: int) -> ValidatedFile:
    filename = safe_filename(raw_name)
    stem, dot, extension = filename.rpartition(".")
    source_type = EXTENSIONS.get(extension.lower()) if dot and stem else None
    if source_type is None:
        raise InvalidUpload("Only .pdf, .txt, .md and .csv files are supported")
    if not data:
        raise InvalidUpload("The file is empty")
    if len(data) > max_bytes:
        raise InvalidUpload(f"The file is larger than {max_bytes // 1024} KB")
    if source_type == "pdf":
        if not data.startswith(b"%PDF-"):
            raise InvalidUpload("The file is not a PDF")
    else:
        if b"\x00" in data:
            raise InvalidUpload("The file looks binary, not text")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise InvalidUpload("Text files must be UTF-8 encoded") from None
        if not text.strip():
            raise InvalidUpload("The file has no text")
    return ValidatedFile(filename, source_type, data, hashlib.sha256(data).hexdigest())

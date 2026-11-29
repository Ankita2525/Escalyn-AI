"""Source-manifest packaging for a workspace that is not a git checkout (Phase 8A closeout).

    python3 -I scripts/package_manifest.py OUT.zip        (normally via `make package OUT=...`)

Builds escalyn-ai/ + MANIFEST.sha256 into a ZIP from the working tree, then proves the archive
survives a clean extraction. Standard library only. Exits non-zero (and deletes OUT) if anything
is wrong. Reproducible: same tree -> byte-identical ZIP (sorted entries, fixed timestamps).

Never packaged: .env files (except .env.example), database dumps, keys and certificates,
dependencies, virtualenvs, build output, caches, test and browser artifacts, evaluation reports,
OS junk. Symlinks and special files are refused, not followed.
"""

import hashlib
import os
import re
import stat
import sys
import tempfile
import zipfile
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

ROOT_NAME = "escalyn-ai"
FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # the ZIP epoch: no build-time leakage, reproducible
MAX_FILE_BYTES = 20 * 1024 * 1024

# Directory names excluded wherever they appear.
EXCLUDED_DIR_NAMES = {
    ".git", "node_modules", ".venv", "venv", ".next", "__pycache__", ".pytest_cache",
    ".ruff_cache", ".mypy_cache", ".turbo", "coverage", ".idea", ".vscode", ".secrets",
}  # fmt: skip
# Directories excluded at these exact paths (relative to the project root).
EXCLUDED_DIR_PATHS = {
    "web/test-results", "web/playwright-report", "eval-results", "backend/eval-results",
    "web/blob-report", "web/out", "web/e2e-voice/fixtures",
}  # fmt: skip
# File name patterns excluded anywhere.
EXCLUDED_FILE_PATTERNS = [
    ".env", ".env.*", "*.dump", "*.sql", "*.sql.gz", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa*", "id_ed25519*", "*.tsbuildinfo", "next-env.d.ts", ".DS_Store", "*.pyc",
    "*.log", "*.zip", "*.sqlite", "*.sqlite3", "*.trace.zip", "error-context.md",
    "MANIFEST.sha256",
    # Phase 8C: never package audio (recordings or generated clips) or speech model files.
    "*.wav", "*.wave", "*.mp3", "*.ogg", "*.opus", "*.webm", "*.m4a", "*.flac", "*.aac",
    "*.onnx",
]  # fmt: skip
ALLOWED_DESPITE_PATTERN = {".env.example"}
# Content that must never ship. Fakes in tests are built at runtime and do not match.
SECRET_CONTENT = re.compile(
    rb"gsk_[A-Za-z0-9]{40,}|esk_mcp_[A-Za-z0-9_-]{40,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{40,}"
)


class PackagingError(Exception):
    pass


def excluded(rel: PurePosixPath, is_dir: bool) -> bool:
    if is_dir:
        return rel.name in EXCLUDED_DIR_NAMES or str(rel) in EXCLUDED_DIR_PATHS
    if rel.name in ALLOWED_DESPITE_PATTERN:
        return False
    return any(fnmatch(rel.name, p) for p in EXCLUDED_FILE_PATTERNS)


def collect(root: Path) -> list[tuple[str, int]]:
    """(relative posix path, mode) of every file to package, sorted."""
    files: list[tuple[str, int]] = []
    problems: list[str] = []
    for current, dirs, names in os.walk(root, followlinks=False):
        here = Path(current)
        rel_here = PurePosixPath(here.relative_to(root).as_posix())
        kept_dirs = []
        for d in sorted(dirs):
            rel = rel_here / d if str(rel_here) != "." else PurePosixPath(d)
            if (here / d).is_symlink():
                problems.append(f"symlink refused: {rel}")
            elif not excluded(rel, is_dir=True):
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for name in sorted(names):
            rel = rel_here / name if str(rel_here) != "." else PurePosixPath(name)
            if excluded(rel, is_dir=False):
                continue
            info = (here / name).lstat()
            if stat.S_ISLNK(info.st_mode):
                problems.append(f"symlink refused: {rel}")
            elif not stat.S_ISREG(info.st_mode):
                problems.append(f"special file refused: {rel}")
            elif info.st_size > MAX_FILE_BYTES:
                problems.append(f"file too large ({info.st_size} bytes): {rel}")
            else:
                executable = bool(info.st_mode & stat.S_IXUSR)
                files.append((rel.as_posix(), 0o755 if executable else 0o644))
    if problems:
        raise PackagingError("\n".join(problems))
    return sorted(files)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(root: Path, out: Path) -> dict[str, tuple[int, str]]:
    files = collect(root)
    manifest: dict[str, tuple[int, str]] = {}
    leaks: list[str] = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, mode in files:
            data = (root / rel).read_bytes()
            if SECRET_CONTENT.search(data):
                leaks.append(rel)
                continue
            manifest[rel] = (mode, sha256(data))
            entry = zipfile.ZipInfo(f"{ROOT_NAME}/{rel}", date_time=FIXED_TIME)
            entry.external_attr = (stat.S_IFREG | mode) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(entry, data)
        text = "".join(f"{h}  {m:o}  {p}\n" for p, (m, h) in sorted(manifest.items()))
        entry = zipfile.ZipInfo(f"{ROOT_NAME}/MANIFEST.sha256", date_time=FIXED_TIME)
        entry.external_attr = (stat.S_IFREG | 0o644) << 16
        z.writestr(entry, text.encode())
    if leaks:
        raise PackagingError("key-like content (file names only):\n" + "\n".join(leaks))
    return manifest


def verify(out: Path, manifest: dict[str, tuple[int, str]]) -> None:
    """Clean extraction into an empty directory, then compare everything with the manifest."""
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(out) as z:
        for info in z.infolist():
            name = PurePosixPath(info.filename)
            if name.is_absolute() or ".." in name.parts or name.parts[0] != ROOT_NAME:
                raise PackagingError(f"unsafe path in archive: {info.filename}")
        z.extractall(tmp)
        for info in z.infolist():  # zipfile does not restore modes; apply them as unzip does
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(Path(tmp) / info.filename, mode)
        base = Path(tmp) / ROOT_NAME
        listed = (base / "MANIFEST.sha256").read_text().splitlines()
        if len(listed) != len(manifest):
            raise PackagingError("MANIFEST.sha256 does not match the packaged files")
        extracted = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
        if extracted - {"MANIFEST.sha256"} != set(manifest):
            raise PackagingError("extracted files differ from the manifest")
        for rel, (mode, digest) in manifest.items():
            path = base / rel
            if sha256(path.read_bytes()) != digest:
                raise PackagingError(f"content changed in extraction: {rel}")
            if bool(path.stat().st_mode & stat.S_IXUSR) != (mode == 0o755):
                raise PackagingError(f"executable bit lost or gained: {rel}")
            rel_path = PurePosixPath(rel)
            if excluded(rel_path, is_dir=False) or any(
                excluded(PurePosixPath(*rel_path.parts[: i + 1]), is_dir=True)
                for i in range(len(rel_path.parts) - 1)
            ):
                raise PackagingError(f"excluded file present after extraction: {rel}")
        for script in (base / "scripts").glob("*.sh"):
            if not script.stat().st_mode & stat.S_IXUSR:
                raise PackagingError(f"script lost its executable bit: {script.name}")


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parent.parent
    out = Path(argv[1] if len(argv) > 1 else "/tmp/escalyn-ai.zip").resolve()
    if out.is_relative_to(root):
        print("Refused: write the ZIP outside the project folder.", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    try:
        manifest = build(root, out)
        verify(out, manifest)
    except PackagingError as exc:
        out.unlink(missing_ok=True)
        print(f"Packaging failed:\n{exc}", file=sys.stderr)
        return 1
    digest = sha256(out.read_bytes())
    print(f"Packaged and verified ({len(manifest)} files, manifest mode): {out}")
    print(f"sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

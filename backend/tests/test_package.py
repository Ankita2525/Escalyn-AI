"""Phase 8A closeout: source-manifest packaging (no git). The real script runs against a
synthetic project tree; nothing here touches the real workspace."""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "package_manifest.py"
SHELL = REPO / "scripts" / "package.sh"
KEEP = {
    ".env.example": "KEY=placeholder\n", "Makefile": "all:\n", "README.md": "# x\n",
    "backend/app/main.py": "print('ok')\n", "backend/tests/test_mcp_credentials.py": "x = 1\n",
    "web/app/page.tsx": "export {}\n", "docs/screenshots/demo/01.png": "png",
}  # fmt: skip
DROP = {
    ".env": "SECRET=1\n", ".env.local": "x\n", "backup/phase6.dump": "PGDMP",
    "certs/server.pem": "x", "certs/server.key": "x", "web/node_modules/pkg/index.js": "x",
    "backend/.venv/lib/x.py": "x", "web/.next/cache/x": "x", "backend/app/__pycache__/m.pyc": "x",
    "web/test-results/run/error-context.md": "x", "web/playwright-report/index.html": "x",
    "eval-results/eval-real.json": "{}", "backend/eval-results/r.json": "{}",
    "web/tsconfig.tsbuildinfo": "x", "web/next-env.d.ts": "x", ".DS_Store": "x",
    "backend/.pytest_cache/v": "x", "backend/.mypy_cache/x": "x", "backend/.ruff_cache/x": "x",
    "notes/server.log": "x", "old/escalyn-ai.zip": "PK", "x/MANIFEST.sha256": "x",
    ".secrets/crawl_db_password": "0123456789abcdef",
    "web/e2e-voice/fixtures/question.wav": "RIFF", "notes/call.ogg": "OggS",
    "backend/speech-models/model.onnx": "x",
}  # fmt: skip


def module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("package_manifest", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    for rel, text in {**KEEP, **DROP}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (root / "scripts").mkdir()
    shutil.copy(SCRIPT, root / "scripts" / SCRIPT.name)
    shutil.copy(SHELL, root / "scripts" / SHELL.name)
    run = root / "scripts" / "run.sh"
    run.write_text("#!/bin/sh\necho ok\n")
    run.chmod(0o755)
    return root


def package(root: Path, out: Path, *, shell: bool = False) -> subprocess.CompletedProcess[str]:
    scripts = root / "scripts"
    command = (
        ["sh", str(scripts / "package.sh"), str(out)]
        if shell
        else [sys.executable, "-I", str(scripts / SCRIPT.name), str(out)]
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(command, cwd=root, capture_output=True, text=True, env=env, timeout=120)  # noqa: S603


def entries(out: Path) -> dict[str, int]:
    with zipfile.ZipFile(out) as z:
        return {i.filename.split("/", 1)[1]: (i.external_attr >> 16) & 0o777 for i in z.infolist()}


def test_includes_sources_excludes_everything_sensitive_or_generated(
    tree: Path, tmp_path: Path
) -> None:
    out = tmp_path / "dist" / "escalyn-ai.zip"
    result = package(tree, out)
    assert result.returncode == 0, result.stderr
    names = entries(out)
    for rel in KEEP:
        assert rel in names, rel
    for rel in DROP:
        assert rel not in names, rel
    assert names["scripts/run.sh"] & 0o100 and not names["README.md"] & 0o100
    manifest = zipfile.ZipFile(out).read("escalyn-ai/MANIFEST.sha256").decode().splitlines()
    assert len(manifest) == len(names) - 1  # every file except the manifest itself
    digest, mode, path = manifest[0].split("  ")
    assert digest == hashlib.sha256((tree / path).read_bytes()).hexdigest() and mode in {
        "644",
        "755",
    }


def test_the_archive_is_reproducible(tree: Path, tmp_path: Path) -> None:
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    assert package(tree, first).returncode == 0 and package(tree, second).returncode == 0
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as z:
        assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}


def test_key_like_content_fails_without_printing_it(tree: Path, tmp_path: Path) -> None:
    key = "gsk_" + "Zq7vR2xK" * 6  # built at runtime: the test file itself holds no key
    (tree / "backend" / "app" / "settings_local.py").write_text(f"KEY = '{key}'\n")
    out = tmp_path / "escalyn-ai.zip"
    result = package(tree, out)
    assert result.returncode == 1 and not out.exists()
    assert "backend/app/settings_local.py" in result.stderr
    if key in result.stderr + result.stdout:
        raise AssertionError("the packager printed the key")


def test_symlinks_and_output_inside_the_project_are_refused(tree: Path, tmp_path: Path) -> None:
    (tree / "docs" / "link").symlink_to("/etc/hosts")
    result = package(tree, tmp_path / "x.zip")
    assert result.returncode == 1 and "symlink refused: docs/link" in result.stderr
    (tree / "docs" / "link").unlink()
    inside = package(tree, tree / "escalyn-ai.zip")
    assert inside.returncode == 2 and not (tree / "escalyn-ai.zip").exists()


def test_package_sh_uses_the_manifest_mode_outside_git(tree: Path, tmp_path: Path) -> None:
    out = tmp_path / "via-make.zip"
    result = package(tree, out, shell=True)
    assert result.returncode == 0, result.stderr
    assert "manifest mode" in result.stdout and out.exists()


def test_every_gitignore_pattern_is_excluded() -> None:
    """Drift guard: anything git would ignore must also stay out of a manifest package."""
    mod = module()
    for line in (REPO / ".gitignore").read_text().splitlines():
        pattern = line.strip()
        if not pattern or pattern.startswith(("#", "!")):
            continue
        rel = PurePosixPath(pattern.rstrip("/").replace("*", "sample"))
        if pattern.endswith("/"):
            assert mod.excluded(rel, is_dir=True) or mod.excluded(
                PurePosixPath(rel.name), is_dir=True
            ), pattern
        else:
            assert mod.excluded(rel, is_dir=False), pattern
    assert not mod.excluded(PurePosixPath(".env.example"), is_dir=False)

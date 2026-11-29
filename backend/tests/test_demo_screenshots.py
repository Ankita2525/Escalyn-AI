"""Phase 8.0: `make demo-screenshots` must be safe to dry-run, must always put the api back on
its original provider (verified from the running api), and must never replace the existing
screenshots with an incomplete set.

The real script runs against fake `docker` and `pnpm` executables that log every call and keep
the api's provider in a state file; nothing here touches Docker, the database or a model."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "demo_screenshots.sh"
NAMES = ["01-grounded-answer", "02-awaiting-approval", "03-approval-queue",
         "04-verified-in-widget", "05-operator-inbox", "06-human-reply", "07-mobile",
         "08-analytics"]  # fmt: skip

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "compose ps --status running -q api") [ -n "${FAKE_API_DOWN:-}" ] || echo cid ;;
  "compose exec -T api python -c "*) echo "${FAKE_ENV:-development} $(cat "$FAKE_STATE")" ;;
  "compose up -d --wait api") echo "${LLM_PROVIDER:-$FAKE_DOTENV}" > "$FAKE_STATE" ;;
  "compose run --rm migrate python -m sandbox.seed --reset") echo "SANDBOX reset" ;;
  *) echo "unexpected docker call: $*" >&2; exit 99 ;;
esac
"""
FAKE_PNPM = r"""#!/usr/bin/env bash
echo "pnpm $* provider=$(cat "$FAKE_STATE")" >> "$FAKE_LOG"
[ -n "${FAKE_SLEEP:-}" ] && sleep "$FAKE_SLEEP"
count=${FAKE_SHOTS:-8}
i=0
for n in 01-grounded-answer 02-awaiting-approval 03-approval-queue 04-verified-in-widget \
         05-operator-inbox 06-human-reply 07-mobile 08-analytics; do
  [ "$i" -lt "$count" ] && echo png > "$E2E_SCREENSHOTS/$n.png"
  i=$((i + 1))
done
exit "${FAKE_PNPM_EXIT:-0}"
"""


@pytest.fixture
def sandbox(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts" / SCRIPT.name)
    (root / "web").mkdir()
    shots = root / "docs" / "screenshots" / "demo"
    shots.mkdir(parents=True)
    (shots / "previous.png").write_text("old")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("pnpm", FAKE_PNPM)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    state = tmp_path / "provider"
    state.write_text("groq\n")
    return {"root": root, "bin": bin_dir, "log": tmp_path / "calls.log", "state": state,
            "shots": shots}  # fmt: skip


def env(s: dict[str, Path], **extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k != "LLM_PROVIDER"}
    base.update(PATH=f"{s['bin']}:{base['PATH']}", FAKE_LOG=str(s["log"]),
                FAKE_STATE=str(s["state"]), FAKE_DOTENV="groq")  # fmt: skip
    base.update(extra)
    return base


def run(s: dict[str, Path], **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed script path
        ["bash", str(s["root"] / "scripts" / SCRIPT.name)], env=env(s, **extra),
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip


def calls(s: dict[str, Path]) -> list[str]:
    return s["log"].read_text().splitlines() if s["log"].exists() else []


def provider(s: dict[str, Path]) -> str:
    return s["state"].read_text().strip()


def test_dry_run_changes_nothing(sandbox: dict[str, Path]) -> None:
    result = run(sandbox, DRY_RUN="1")
    assert result.returncode == 0 and "dry run: nothing was changed" in result.stdout
    assert calls(sandbox) == []  # not even a status query
    assert provider(sandbox) == "groq"
    assert [p.name for p in sandbox["shots"].iterdir()] == ["previous.png"]


def test_make_n_only_prints(sandbox: dict[str, Path]) -> None:
    for target in ("demo-screenshots", "demo-screenshots-dry-run"):
        result = subprocess.run(  # noqa: S603
            ["make", "-n", "-C", str(REPO), target], env=env(sandbox),  # noqa: S607
            capture_output=True, text=True, timeout=60,
        )  # fmt: skip
        assert result.returncode == 0, result.stderr
        assert "demo_screenshots.sh" in result.stdout
    assert calls(sandbox) == []  # make -n executed nothing


def test_success_installs_screenshots_and_restores_the_provider(sandbox: dict[str, Path]) -> None:
    result = run(sandbox)
    assert result.returncode == 0, result.stderr
    log = calls(sandbox)
    assert any(c.startswith("pnpm ") and c.endswith("provider=mock") for c in log)
    assert "docker compose run --rm migrate python -m sandbox.seed --reset" in log
    assert provider(sandbox) == "groq"
    assert "verified: the running api reports provider 'groq'" in result.stdout
    assert sorted(p.stem for p in sandbox["shots"].iterdir()) == NAMES  # replaced as a set


@pytest.mark.parametrize("extra", [{"FAKE_PNPM_EXIT": "1"}, {"FAKE_SHOTS": "3"}])
def test_failure_keeps_old_screenshots_and_restores(
    sandbox: dict[str, Path], extra: dict[str, str]
) -> None:
    result = run(sandbox, **extra)
    assert result.returncode != 0
    assert provider(sandbox) == "groq"
    assert "verified: the running api reports provider 'groq'" in result.stdout
    assert [p.name for p in sandbox["shots"].iterdir()] == ["previous.png"]


def test_interrupt_restores_the_provider(sandbox: dict[str, Path]) -> None:
    process = subprocess.Popen(  # noqa: S603
        ["bash", str(sandbox["root"] / "scripts" / SCRIPT.name)], env=env(sandbox, FAKE_SLEEP="20"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
    )  # fmt: skip
    deadline = time.time() + 20
    while time.time() < deadline and not any(c.startswith("pnpm ") for c in calls(sandbox)):
        time.sleep(0.1)
    assert provider(sandbox) == "mock"  # interrupted while the journey runs
    os.killpg(process.pid, signal.SIGINT)  # what Ctrl-C does: the whole process group
    out, _ = process.communicate(timeout=30)
    assert process.returncode != 0
    assert provider(sandbox) == "groq" and "verified" in out
    assert [p.name for p in sandbox["shots"].iterdir()] == ["previous.png"]


def test_a_restore_that_does_not_match_is_reported(sandbox: dict[str, Path]) -> None:
    # .env now says something else than what was running: the script must not claim success.
    result = run(sandbox, FAKE_DOTENV="mock")
    assert result.returncode != 0
    assert "provider NOT restored (expected 'groq', got 'mock')" in result.stderr


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"FAKE_ENV": "production"}, "ENV=production"),
        ({"LLM_PROVIDER": "groq"}, "LLM_PROVIDER is exported"),
        ({"FAKE_API_DOWN": "1"}, "not running"),
    ],
)
def test_refuses_before_changing_anything(
    sandbox: dict[str, Path], extra: dict[str, str], message: str
) -> None:
    result = run(sandbox, **extra)
    assert result.returncode != 0 and message in result.stderr
    log = calls(sandbox)
    assert not any("up -d" in c or "seed" in c or c.startswith("pnpm") for c in log)
    assert provider(sandbox) == "groq"

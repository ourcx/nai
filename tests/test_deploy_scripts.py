from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from scripts.check_architecture import (
    FEATURES_DIR,
    check_all_boundaries,
    check_architecture,
    check_mods_architecture,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FAST_DEPLOY = PROJECT_ROOT / "scripts/fast_deploy.sh"
LEGACY_DEPLOY = PROJECT_ROOT / "scripts/deploy.sh"
CHECK_ARCH = PROJECT_ROOT / "scripts/check_architecture.py"


def test_fast_deploy_script_is_executable_and_valid_bash() -> None:
    assert FAST_DEPLOY.is_file()
    assert os.access(FAST_DEPLOY, os.X_OK), "scripts/fast_deploy.sh must be executable"

    result = subprocess.run(
        ["bash", "-n", str(FAST_DEPLOY)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    legacy_result = subprocess.run(
        ["bash", "-n", str(LEGACY_DEPLOY)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert legacy_result.returncode == 0, legacy_result.stderr


def test_fast_deploy_dry_run_modes_succeed_without_ssh() -> None:
    cases = [
        (
            ["--dry-run"],
            [
                "Step 1/5",
                "voice-releases/",
                "90-voice-client.conf",
                "Feishu gateway startup fast-forward",
            ],
        ),
        (["--dry-run", "--skip-checks", "tx"], ["Skipping local preflight", "current-src"]),
        (["--rollback", "--dry-run", "tx"], ["Mode: rollback on tx", "previous-src"]),
        (["--status", "--dry-run", "tx"], ["Mode: status on tx", "PYTHONPATH"]),
        (
            ["--qwen", "qwen-test-host", "--dry-run"],
            ["Mode: qwen deploy to qwen-test-host", "nailong-qwen"],
        ),
        (["--help"], ["--rollback", "--status", "--qwen", "--dry-run", "--skip-checks"]),
    ]
    for args, expected_snippets in cases:
        result = subprocess.run(
            [str(FAST_DEPLOY), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"args={args} failed: {result.stderr}"
        for snippet in expected_snippets:
            assert snippet in result.stdout, (
                f"missing {snippet!r} for args={args}:\n{result.stdout}"
            )


def test_check_architecture_cli_passes_by_default_and_supports_strict() -> None:
    result = subprocess.run(
        [sys.executable, str(CHECK_ARCH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Architecture boundaries passed" in result.stdout

    assert check_architecture(FEATURES_DIR) == []
    assert check_all_boundaries() == []

    strict_result = subprocess.run(
        [sys.executable, str(CHECK_ARCH), "--strict"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert strict_result.returncode == 1
    assert "drift_bottle.py" in strict_result.stderr


def test_check_mods_architecture_enforces_no_bot_or_adapters_imports(tmp_path: Path) -> None:
    clean_mod = tmp_path / "good_mod.py"
    clean_mod.write_text(
        "from nailong_classifier.application.runtime import BotRuntime\n"
        "def run(runtime: BotRuntime) -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    assert check_mods_architecture(tmp_path) == []

    bad_mod = tmp_path / "bad_mod.py"
    bad_mod.write_text(
        "from nailong_classifier.application import bot\n"
        "from nailong_classifier.adapters.feishu import FeishuAdapter\n",
        encoding="utf-8",
    )
    violations = check_mods_architecture(tmp_path)
    assert len(violations) == 2
    formatted = "\n".join(v.format(tmp_path) for v in violations)
    assert "bot" in formatted
    assert "adapters" in formatted

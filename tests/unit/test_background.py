"""The windowless launcher that Task Scheduler uses (``marketintel.background``)."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from marketintel import background, cli


@pytest.fixture
def no_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """pythonw.exe gives a program no console: both output streams are None."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)


@pytest.mark.usefixtures("no_console")
def test_output_goes_to_the_log_and_the_folder_is_created(tmp_path: Path) -> None:
    log = tmp_path / "not-made-yet" / "logs" / "collect.log"

    code = background.main(["--log", str(log), "collect", "--help"])

    assert code == 0
    assert "usage: mi collect" in log.read_text(encoding="utf-8")


@pytest.mark.usefixtures("no_console")
def test_bad_arguments_are_logged_and_keep_their_exit_code(tmp_path: Path) -> None:
    log = tmp_path / "collect.log"

    code = background.main(["--log", str(log), "no-such-command"])

    assert code == 2
    assert "no-such-command" in log.read_text(encoding="utf-8")


@pytest.mark.usefixtures("no_console")
def test_a_crash_is_logged_as_a_traceback_and_exit_code_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(argv: Sequence[str] | None = None) -> int:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(cli, "main", boom)
    log = tmp_path / "collect.log"

    code = background.main(["--log", str(log), "collect", "--source", "synthetic"])

    text = log.read_text(encoding="utf-8")
    assert code == 1
    assert "Traceback" in text
    assert "disk on fire" in text


@pytest.mark.usefixtures("no_console")
def test_each_run_appends_and_gets_the_command_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake(argv: Sequence[str] | None = None) -> int:
        seen.append(list(argv or []))
        print(f"run {len(seen)}")
        return 0

    monkeypatch.setattr(cli, "main", fake)
    log = tmp_path / "collect.log"

    assert background.main(["--log", str(log), "collect", "--source", "synthetic"]) == 0
    assert background.main(["--log", str(log), "backup", "create", "--db", "live"]) == 0

    assert seen == [["collect", "--source", "synthetic"], ["backup", "create", "--db", "live"]]
    assert log.read_text(encoding="utf-8").splitlines() == ["run 1", "run 2"]

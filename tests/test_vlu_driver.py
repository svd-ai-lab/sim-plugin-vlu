from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from sim.testing import assert_protocol_conformance

from sim_plugin_vlu import VluDriver
from sim_plugin_vlu import driver as drv


FIXTURES = Path(__file__).parent / "fixtures"


class FakeBackEndService:
    close_calls = 0

    def __init__(self):
        self.projects = [types.SimpleNamespace(name="demo")]

    def get_projects_lst(self):
        return self.projects

    def close(self):
        type(self).close_calls += 1
        return True


def install_fake_vlu_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeBackEndService.close_calls = 0
    vlu_sdk = types.ModuleType("vlu_sdk")
    vlu_sdk.__version__ = "1.0.0-test"
    vlu_sdk.init_called = 0

    def vlu_init():
        vlu_sdk.init_called += 1

    vlu_sdk.init_tools = types.SimpleNamespace(vlu_init=vlu_init)
    common = types.ModuleType("vlu_sdk.common")
    common.BackEndService = FakeBackEndService
    vlu_sdk.common = common

    monkeypatch.setitem(sys.modules, "vlu_sdk", vlu_sdk)
    monkeypatch.setitem(sys.modules, "vlu_sdk.common", common)


def test_protocol_conformance() -> None:
    assert_protocol_conformance(VluDriver)


def test_detects_vlu_import() -> None:
    driver = VluDriver()
    assert driver.detect(FIXTURES / "vlu_ok.py") is True
    assert driver.detect(FIXTURES / "named.vlu.py") is True
    assert driver.detect(FIXTURES / "not_vlu.py") is False
    assert driver.detect(FIXTURES / "missing.py") is False


def test_lint_requires_import_for_regular_python() -> None:
    driver = VluDriver()
    result = driver.lint(FIXTURES / "not_vlu.py")
    assert result.ok is False
    assert "vlu_sdk" in result.diagnostics[0].message


def test_lint_accepts_named_convention() -> None:
    result = VluDriver().lint(FIXTURES / "named.vlu.py")
    assert result.ok is True


def test_connect_reports_missing_sdk_and_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drv, "_sdk_version", lambda: None)
    monkeypatch.setattr(drv, "_ROOT_FINDERS", [lambda: []])
    info = VluDriver().connect()
    assert info.status == "not_installed"
    assert "vlu_sdk" in info.message


def test_connect_requires_both_sdk_and_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "VirtualLab"
    root.mkdir()
    (root / "VirtualLab-Unity.exe").write_text("", encoding="utf-8")

    monkeypatch.setattr(drv, "_sdk_version", lambda: "1.0.0")
    monkeypatch.setattr(drv, "_ROOT_FINDERS", [lambda: [(root, "test")]])
    info = VluDriver().connect()

    assert info.status == "ok"
    assert info.version == "1.0.0"


def test_detect_installed_uses_root_finders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "VirtualLab"
    root.mkdir()
    (root / "VirtualLab-Unity.exe").write_text("", encoding="utf-8")

    monkeypatch.setattr(drv, "_sdk_version", lambda: "1.0.0")
    monkeypatch.setattr(drv, "_ROOT_FINDERS", [lambda: [(root, "test:root")]])
    installs = VluDriver().detect_installed()

    assert len(installs) == 1
    assert installs[0].name == "vlu"
    assert installs[0].version == "1.0.0"
    assert installs[0].source == "test:root"
    assert installs[0].extra["sdk_version"] == "1.0.0"


def test_launch_run_query_disconnect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    install_fake_vlu_sdk(monkeypatch)
    monkeypatch.setattr(drv, "_sdk_version", lambda: "1.0.0-test")
    monkeypatch.setattr(drv, "_ROOT_FINDERS", [lambda: []])

    driver = VluDriver()
    launch = driver.launch(workspace=str(tmp_path))
    assert launch["ok"] is True
    assert launch["sdk_version"] == "1.0.0-test"

    result = driver.run(
        "print('hello from vlu')\n_result = {'ok': True, 'workspace': workspace}",
        label="smoke",
    )
    assert result["ok"] is True
    assert "hello from vlu" in result["stdout"]
    assert result["result"]["ok"] is True
    assert result["result"]["workspace"] == str(tmp_path)

    summary = driver.query("session.summary")
    assert summary["connected"] is True
    assert summary["run_count"] == 1

    last = driver.query("last.result")
    assert last["has_last_run"] is True
    assert last["label"] == "smoke"

    projects = driver.query("vlu.projects")
    assert projects["ok"] is True
    assert projects["count"] == 1
    assert projects["projects"][0]["name"] == "demo"

    disconnected = driver.disconnect()
    assert disconnected["ok"] is True
    assert FakeBackEndService.close_calls == 1
    assert driver.disconnect()["disconnected"] is True


def test_run_without_session_returns_error() -> None:
    result = VluDriver().run("_result = {'ok': True}")
    assert result["ok"] is False
    assert "No active VLU session" in result["error"]


def test_run_captures_traceback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    install_fake_vlu_sdk(monkeypatch)
    driver = VluDriver()
    driver.launch(workspace=str(tmp_path), initialize=False)
    result = driver.run("raise RuntimeError('boom')")
    assert result["ok"] is False
    assert "RuntimeError: boom" in result["error"]

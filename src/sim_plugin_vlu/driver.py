"""VirtualLab Unity driver for sim.

The driver deliberately avoids importing the vendor SDK at module import time.
This keeps discovery, `sim check`, and CI safe on machines that do not have
VirtualLab Unity or `vlu_sdk` installed.
"""
from __future__ import annotations

import ast
import importlib
import importlib.metadata
import io
import json
import os
import re
import sys
import time
import traceback
import uuid
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable, Iterator

from sim.driver import ConnectionInfo, Diagnostic, LintResult, SolverInstall
from sim.runner import run_subprocess


_SDK_PACKAGE = "vlu_sdk"
_DRIVER_NAME = "vlu"
_VLU_EXE_NAMES = ("VirtualLab-Unity.exe", "VirtualLab Unity.exe")
_ROOT_ENV_VARS = ("SIM_VLU_ROOT", "VLU_ROOT", "VIRTUAL_LAB_UNITY_ROOT")
_IMPORT_RE = re.compile(
    r"^\s*(?:import\s+vlu_sdk\b|from\s+vlu_sdk\b)",
    re.MULTILINE,
)


def _sdk_version() -> str | None:
    """Return installed `vlu_sdk` distribution version without importing it."""
    try:
        return importlib.metadata.version(_SDK_PACKAGE)
    except importlib.metadata.PackageNotFoundError:
        return None


def _root_from_path(value: str | os.PathLike[str]) -> Path | None:
    raw = Path(value).expanduser()
    candidates = [raw]
    if raw.name in _VLU_EXE_NAMES:
        candidates.insert(0, raw.parent)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if _is_vlu_root(resolved):
            return resolved
    return None


def _is_vlu_root(path: Path) -> bool:
    if not path.exists():
        return False
    if path.is_file() and path.name in _VLU_EXE_NAMES:
        return True
    for exe_name in _VLU_EXE_NAMES:
        if (path / exe_name).is_file():
            return True
    return False


def _roots_from_env() -> list[tuple[Path, str]]:
    roots: list[tuple[Path, str]] = []
    for var in _ROOT_ENV_VARS:
        value = os.environ.get(var)
        if not value:
            continue
        root = _root_from_path(value)
        if root is not None:
            roots.append((root, f"env:{var}"))
    return roots


def _extract_ini_candidate(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", ";", "[")):
        return None
    if "=" in stripped:
        _, stripped = stripped.split("=", 1)
    stripped = stripped.strip().strip("'\"")
    return stripped or None


def _roots_from_config() -> list[tuple[Path, str]]:
    paths = [Path.cwd() / "config" / "install_path.ini"]
    if extra := os.environ.get("SIM_VLU_INSTALL_PATH_INI"):
        paths.insert(0, Path(extra))

    roots: list[tuple[Path, str]] = []
    for ini in paths:
        try:
            lines = ini.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            candidate = _extract_ini_candidate(line)
            if candidate is None:
                continue
            root = _root_from_path(candidate)
            if root is not None:
                roots.append((root, f"config:{ini}"))
                break
    return roots


_ROOT_FINDERS: list[Callable[[], list[tuple[Path, str]]]] = [
    _roots_from_env,
    _roots_from_config,
]


def _discover_install_roots() -> list[tuple[Path, str]]:
    seen: set[str] = set()
    roots: list[tuple[Path, str]] = []
    for finder in _ROOT_FINDERS:
        try:
            found = finder()
        except Exception:
            continue
        for root, source in found:
            key = str(root).lower()
            if key in seen:
                continue
            seen.add(key)
            roots.append((root, source))
    return roots


def _jsonable(value):
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


@contextmanager
def _temporary_cwd(path: Path) -> Iterator[None]:
    old = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


class VluDriver:
    """Persistent VLU SDK session driver."""

    def __init__(self) -> None:
        self._srv = None
        self._vlu_sdk = None
        self._session_id: str | None = None
        self._workspace: Path | None = None
        self._connected_at: float | None = None
        self._run_count = 0
        self._last_run: dict | None = None
        self._namespace: dict | None = None
        self._sdk_version: str | None = None
        self._install_root: str | None = None
        self._launch_options: dict = {}

    @property
    def name(self) -> str:
        return _DRIVER_NAME

    @property
    def supports_session(self) -> bool:
        return True

    def detect(self, script: Path) -> bool:
        try:
            if not script.is_file() or script.suffix.lower() != ".py":
                return False
            if script.name.lower().endswith(".vlu.py"):
                return True
            text = script.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return bool(_IMPORT_RE.search(text))

    def lint(self, script: Path) -> LintResult:
        if script.suffix.lower() != ".py":
            return LintResult(
                ok=False,
                diagnostics=[Diagnostic(level="error", message="VLU scripts must be Python `.py` files")],
            )
        try:
            text = script.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeDecodeError) as exc:
            return LintResult(
                ok=False,
                diagnostics=[Diagnostic(level="error", message=f"cannot read file: {exc}")],
            )

        diagnostics: list[Diagnostic] = []
        try:
            ast.parse(text)
        except SyntaxError as exc:
            diagnostics.append(
                Diagnostic(level="error", message=f"Syntax error: {exc.msg}", line=exc.lineno)
            )

        if not script.name.lower().endswith(".vlu.py") and not _IMPORT_RE.search(text):
            diagnostics.append(
                Diagnostic(level="error", message="No `vlu_sdk` import found")
            )

        return LintResult(
            ok=not any(d.level == "error" for d in diagnostics),
            diagnostics=diagnostics,
        )

    def detect_installed(self) -> list[SolverInstall]:
        sdk_version = _sdk_version()
        installs: list[SolverInstall] = []
        for root, source in _discover_install_roots():
            exe = None
            for exe_name in _VLU_EXE_NAMES:
                candidate = root / exe_name
                if candidate.is_file():
                    exe = candidate
                    break
            installs.append(
                SolverInstall(
                    name=self.name,
                    version=sdk_version or "unknown",
                    path=str(root),
                    source=source,
                    extra={
                        "sdk_package": _SDK_PACKAGE,
                        "sdk_version": sdk_version,
                        "exe": str(exe) if exe else None,
                    },
                )
            )
        return installs

    def connect(self) -> ConnectionInfo:
        sdk_version = _sdk_version()
        installs = self.detect_installed()
        if not sdk_version and not installs:
            return ConnectionInfo(
                solver=self.name,
                version=None,
                status="not_installed",
                message=(
                    "vlu_sdk is not installed and no VirtualLab Unity root was found. "
                    "Install the vendor SDK and set SIM_VLU_ROOT."
                ),
            )
        if not sdk_version:
            return ConnectionInfo(
                solver=self.name,
                version=None,
                status="not_installed",
                message="VirtualLab Unity root found, but vlu_sdk is not installed in this Python environment.",
            )
        if not installs:
            return ConnectionInfo(
                solver=self.name,
                version=sdk_version,
                status="not_installed",
                message="vlu_sdk is installed, but no VirtualLab Unity root was found. Set SIM_VLU_ROOT.",
                solver_version=sdk_version,
            )
        top = installs[0]
        return ConnectionInfo(
            solver=self.name,
            version=sdk_version,
            status="ok",
            message=f"VirtualLab Unity root at {top.path}; vlu_sdk {sdk_version}",
            solver_version=sdk_version,
        )

    def parse_output(self, stdout: str) -> dict:
        for line in reversed(stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
        return {}

    def run_file(self, script: Path):
        return run_subprocess(
            [sys.executable, str(script)],
            script=script,
            solver=self.name,
        )

    def launch(
        self,
        mode: str = "sdk",
        ui_mode: str = "no_gui",
        workspace: str | None = None,
        cwd: str | None = None,
        initialize: bool = True,
        **kwargs,
    ) -> dict:
        workspace_path = Path(workspace or cwd or Path.cwd()).resolve()
        workspace_path.mkdir(parents=True, exist_ok=True)

        try:
            vlu_sdk = importlib.import_module(_SDK_PACKAGE)
            common = importlib.import_module(f"{_SDK_PACKAGE}.common")
        except ImportError as exc:
            raise RuntimeError(
                "vlu_sdk is not importable. Install the vendor-provided wheel "
                "in the same Python environment as sim."
            ) from exc

        init_called = False
        if initialize and hasattr(vlu_sdk, "init_tools"):
            init = getattr(getattr(vlu_sdk, "init_tools"), "vlu_init", None)
            if callable(init):
                with _temporary_cwd(workspace_path):
                    init()
                init_called = True

        backend_cls = getattr(common, "BackEndService", None)
        if backend_cls is None:
            raise RuntimeError("vlu_sdk.common.BackEndService is not available")

        srv = backend_cls()
        roots = _discover_install_roots()
        self._srv = srv
        self._vlu_sdk = vlu_sdk
        self._session_id = str(uuid.uuid4())
        self._workspace = workspace_path
        self._connected_at = time.time()
        self._run_count = 0
        self._last_run = None
        self._sdk_version = getattr(vlu_sdk, "__version__", None) or _sdk_version()
        self._install_root = str(roots[0][0]) if roots else None
        self._launch_options = {
            "mode": mode,
            "ui_mode": ui_mode,
            "workspace": str(workspace_path),
            "initialize": initialize,
            "init_called": init_called,
            **kwargs,
        }
        self._namespace = {
            "vlu_sdk": vlu_sdk,
            "srv": srv,
            "workspace": str(workspace_path),
            "_result": None,
        }
        return {
            "ok": True,
            "session_id": self._session_id,
            "mode": mode,
            "ui_mode": ui_mode,
            "workspace": str(workspace_path),
            "sdk_version": self._sdk_version,
            "install_root": self._install_root,
            "launch_options": dict(self._launch_options),
        }

    def run(self, code: str, label: str = "vlu-snippet") -> dict:
        if self._srv is None or self._namespace is None:
            return {
                "run_id": str(uuid.uuid4()),
                "ok": False,
                "label": label,
                "stdout": "",
                "stderr": "",
                "error": "No active VLU session. Run `sim connect --solver vlu` first.",
                "result": None,
                "elapsed_s": 0,
            }

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        started_at = time.time()
        ok = True
        error = None
        self._namespace["_result"] = None

        try:
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                exec(code, self._namespace)  # noqa: S102
        except Exception as exc:  # noqa: BLE001 - user snippets can raise anything
            ok = False
            error = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

        ended_at = time.time()
        self._run_count += 1
        record = {
            "run_id": str(uuid.uuid4()),
            "ok": ok,
            "session_id": self._session_id,
            "label": label,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "error": error,
            "result": _jsonable(self._namespace.get("_result")),
            "started_at": started_at,
            "ended_at": ended_at,
            "elapsed_s": round(ended_at - started_at, 4),
        }
        self._last_run = record
        return record

    def query(self, name: str) -> dict:
        if name == "session.summary":
            return {
                "connected": self._srv is not None,
                "session_id": self._session_id,
                "solver_kind": self.name,
                "mode": self._launch_options.get("mode"),
                "ui_mode": self._launch_options.get("ui_mode"),
                "run_count": self._run_count,
                "connected_at": self._connected_at,
                "has_last_run": self._last_run is not None,
                "session_alive": self._srv is not None,
                "workspace": str(self._workspace) if self._workspace else None,
                "sdk_version": self._sdk_version,
                "install_root": self._install_root,
            }
        if name == "last.result":
            if self._last_run is None:
                return {"has_last_run": False}
            return {"has_last_run": True, **self._last_run}
        if name == "vlu.config":
            roots = _discover_install_roots()
            return {
                "ok": True,
                "sdk_package": _SDK_PACKAGE,
                "sdk_version": _sdk_version() or self._sdk_version,
                "roots": [
                    {"path": str(root), "source": source}
                    for root, source in roots
                ],
                "workspace": str(self._workspace) if self._workspace else None,
                "config_path": str((self._workspace or Path.cwd()) / "config" / "install_path.ini"),
            }
        if name == "vlu.projects":
            if self._srv is None:
                return {"ok": False, "error": "no active VLU session"}
            get_projects = getattr(self._srv, "get_projects_lst", None)
            if not callable(get_projects):
                return {"ok": False, "error": "BackEndService.get_projects_lst is not available"}
            try:
                projects = get_projects() or []
            except Exception as exc:  # noqa: BLE001 - SDK exceptions vary
                return {"ok": False, "error": f"get_projects_lst failed: {exc}"}
            return {
                "ok": True,
                "count": len(projects),
                "projects": [_describe_project(project) for project in projects],
            }
        return {"ok": False, "error": f"unknown inspect target: {name}"}

    def disconnect(self) -> dict:
        srv = self._srv
        self._srv = None
        self._vlu_sdk = None
        self._namespace = None
        self._session_id = None
        self._connected_at = None
        self._workspace = None
        self._install_root = None
        self._run_count = 0
        self._last_run = None
        close_result = None
        close_error = None
        if srv is not None:
            close = getattr(srv, "close", None)
            if callable(close):
                try:
                    close_result = close()
                except Exception as exc:  # noqa: BLE001
                    close_error = str(exc)
        return {
            "ok": close_error is None,
            "disconnected": True,
            "close_result": close_result,
            "error": close_error,
        }


def _describe_project(project) -> dict:
    out: dict = {"repr": repr(project)}
    for attr in ("name", "id", "proj_name", "project_name"):
        try:
            value = getattr(project, attr)
        except Exception:
            continue
        if callable(value):
            continue
        if value is not None:
            out[attr] = _jsonable(value)
    return out


__all__ = ["VluDriver"]

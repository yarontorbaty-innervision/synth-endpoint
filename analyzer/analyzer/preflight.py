"""Fail-closed viability probes for synthetic endpoint workers.

The probes in this module deliberately return controlled, serializable messages
instead of propagating network or operating-system exception text. Credentials
are resolved only from environment variables and are never included in a URL or
probe result.
"""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import platform
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, Union, cast  # noqa: UP035 - local test runner uses Python 3.9
from urllib.parse import quote, urlsplit

import httpx

GIBIBYTE = 1024**3
DEFAULT_MIN_FREE_GB = 10.0
DEFAULT_MIN_DISPLAY_WIDTH = 1920
DEFAULT_MIN_DISPLAY_HEIGHT = 1080
DEFAULT_TIMEOUT_SECONDS = 5.0
TARGET_AUTH_TOKEN_ENV = "SYNTH_TARGET_AUTH_TOKEN"
_CHILD_ENVIRONMENT_NAMES = frozenset(
    {
        "APPDATA",
        "COMSPEC",
        "DISPLAY",
        "HOME",
        "HOMEDRIVE",
        "HOMEPATH",
        "LANG",
        "LC_ALL",
        "LOCALAPPDATA",
        "PATH",
        "PATHEXT",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "WAYLAND_DISPLAY",
        "WINDIR",
        "XAUTHORITY",
    }
)
_PROVIDER_CREDENTIAL_ENVIRONMENT_NAMES = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AZURE_OPENAI_API_KEY",
        "COHERE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GROQ_API_KEY",
        "HF_TOKEN",
        "HUGGINGFACE_HUB_TOKEN",
        "MISTRAL_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "XAI_API_KEY",
    }
)
RESERVED_TARGET_AUTH_ENVIRONMENT_NAMES = frozenset(
    name.casefold()
    for name in _CHILD_ENVIRONMENT_NAMES | _PROVIDER_CREDENTIAL_ENVIRONMENT_NAMES
)

DetailValue = Union[str, int, float, bool, None]  # noqa: UP007


class ProbeStatus(str, Enum):  # noqa: UP042 - keep test tooling compatible with Python 3.9
    """Possible outcomes for one preflight probe."""

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"


class Provider(str, Enum):  # noqa: UP042 - keep test tooling compatible with Python 3.9
    """Providers supported by the metadata-only model probe."""

    OLLAMA = "ollama"
    OPENAI = "openai"
    GEMINI = "gemini"


DEFAULT_MODELS: Mapping[Provider, str] = {
    Provider.OLLAMA: "moondream",
    Provider.OPENAI: "gpt-4o",
    Provider.GEMINI: "gemini-3.5-flash-lite",
}


@dataclass(frozen=True)
class ProbeResult:
    """A typed probe result containing only JSON-compatible values."""

    name: str
    status: ProbeStatus
    required: bool
    summary: str
    details: Mapping[str, DetailValue] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """Return whether the probe positively established viability."""

        return self.status is ProbeStatus.PASS

    @property
    def blocking(self) -> bool:
        """Return whether this result must block startup."""

        return self.required and not self.passed

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable representation."""

        return {
            "name": self.name,
            "status": self.status.value,
            "required": self.required,
            "passed": self.passed,
            "summary": self.summary,
            "details": dict(self.details),
        }

    def to_json(self) -> str:
        """Serialize this result as deterministic JSON."""

        return json.dumps(self.to_dict(), sort_keys=True)


@dataclass(frozen=True)
class PreflightReport:
    """The complete set of preflight results."""

    results: tuple[ProbeResult, ...]

    @property
    def passed(self) -> bool:
        """Return whether every required probe passed."""

        return not any(result.blocking for result in self.results)

    @property
    def failures(self) -> tuple[ProbeResult, ...]:
        """Return required probes that did not pass."""

        return tuple(result for result in self.results if result.blocking)

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable representation."""

        return {
            "passed": self.passed,
            "results": [result.to_dict() for result in self.results],
        }

    def to_json(self) -> str:
        """Serialize this report as deterministic JSON."""

        return json.dumps(self.to_dict(), sort_keys=True)


@dataclass(frozen=True)
class DisplayInfo:
    """Non-secret display measurements returned by an OS-specific reader."""

    platform: str
    interactive: bool
    width: int
    height: int
    dpi: int | None = None


class DiskUsage(Protocol):
    """Subset of ``shutil.disk_usage`` used by the disk probe."""

    @property
    def total(self) -> int:
        """Total filesystem bytes."""

    @property
    def free(self) -> int:
        """Free filesystem bytes."""


class HTTPResponse(Protocol):
    """Small response interface required by HTTP probes."""

    status_code: int

    def json(self) -> object:
        """Decode a JSON response."""


class HTTPGet(Protocol):
    """Injectable synchronous GET operation."""

    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HTTPResponse:
        """Issue one GET request."""


DiskUsageReader = Callable[[Path], DiskUsage]
DisplayReader = Callable[[], DisplayInfo]
PathIsFile = Callable[[Path], bool]


def _default_disk_usage(path: Path) -> DiskUsage:
    return shutil.disk_usage(path)


def _default_http_get(
    url: str,
    *,
    headers: Mapping[str, str],
    timeout: float,
) -> HTTPResponse:
    return cast(
        HTTPResponse,
        httpx.get(url, headers=headers, timeout=timeout, follow_redirects=False),
    )


def _default_path_is_file(path: Path) -> bool:
    return path.is_file()


@dataclass(frozen=True)
class PreflightDependencies:
    """System and network boundaries that tests can replace."""

    disk_usage: DiskUsageReader = _default_disk_usage
    display_reader: DisplayReader = lambda: read_display_info()
    path_is_file: PathIsFile = _default_path_is_file
    http_get: HTTPGet = _default_http_get


@dataclass(frozen=True)
class PreflightConfig:
    """Configuration for a complete preflight run."""

    disk_path: Path = Path(".")
    minimum_free_gb: float = DEFAULT_MIN_FREE_GB
    minimum_display_width: int = DEFAULT_MIN_DISPLAY_WIDTH
    minimum_display_height: int = DEFAULT_MIN_DISPLAY_HEIGHT
    desktop_executable: Path | None = None
    target_auth_url: str | None = None
    target_auth_token_env: str = TARGET_AUTH_TOKEN_ENV
    provider: Provider | None = None
    model: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    ollama_host: str | None = None


def _pass(
    name: str,
    summary: str,
    details: Mapping[str, DetailValue],
    *,
    required: bool = True,
) -> ProbeResult:
    return ProbeResult(name, ProbeStatus.PASS, required, summary, details)


def _fail(
    name: str,
    summary: str,
    details: Mapping[str, DetailValue],
    *,
    required: bool = True,
) -> ProbeResult:
    return ProbeResult(name, ProbeStatus.FAIL, required, summary, details)


def _skip(name: str, summary: str) -> ProbeResult:
    return ProbeResult(name, ProbeStatus.SKIP, False, summary)


def probe_free_disk(
    path: Path,
    minimum_free_gb: float = DEFAULT_MIN_FREE_GB,
    *,
    disk_usage: DiskUsageReader = _default_disk_usage,
) -> ProbeResult:
    """Require at least ``minimum_free_gb`` free on the filesystem for ``path``."""

    details: dict[str, DetailValue] = {
        "path": str(path),
        "minimum_free_gb": minimum_free_gb,
    }
    if minimum_free_gb < 0:
        return _fail("free_disk", "Minimum free disk must be non-negative.", details)

    try:
        usage = disk_usage(path)
        free_gb = usage.free / GIBIBYTE
        total_gb = usage.total / GIBIBYTE
    except Exception:
        return _fail("free_disk", "Free disk space could not be measured.", details)

    details.update(
        {
            "free_gb": round(free_gb, 3),
            "total_gb": round(total_gb, 3),
        }
    )
    if free_gb < minimum_free_gb:
        return _fail("free_disk", "Free disk space is below the required minimum.", details)
    return _pass("free_disk", "Free disk space meets the required minimum.", details)


def _windows_session_is_interactive(
    *,
    session_id: int,
    window_station_visible: bool,
    thread_desktop_present: bool,
    session_name: str,
) -> bool:
    """Recognize a usable per-session desktop without requiring global input focus."""

    return (
        session_id > 0
        and window_station_visible
        and thread_desktop_present
        and session_name.strip().casefold() != "services"
    )


def _read_windows_display_info() -> DisplayInfo:
    win_dll: Any = getattr(ctypes, "WinDLL")
    user32: Any = win_dll("user32", use_last_error=True)
    kernel32: Any = win_dll("kernel32", use_last_error=True)
    gdi32: Any = win_dll("gdi32", use_last_error=True)

    class UserObjectFlags(ctypes.Structure):
        _fields_ = (
            ("inherit", ctypes.c_int),
            ("reserved", ctypes.c_int),
            ("flags", ctypes.c_uint),
        )

    user32.GetProcessWindowStation.restype = ctypes.c_void_p
    user32.GetThreadDesktop.argtypes = (ctypes.c_uint,)
    user32.GetThreadDesktop.restype = ctypes.c_void_p
    user32.GetUserObjectInformationW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_uint),
    )
    user32.GetUserObjectInformationW.restype = ctypes.c_int
    kernel32.ProcessIdToSessionId.argtypes = (
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_uint),
    )
    kernel32.ProcessIdToSessionId.restype = ctypes.c_int
    user32.GetDC.argtypes = (ctypes.c_void_p,)
    user32.GetDC.restype = ctypes.c_void_p
    user32.ReleaseDC.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    gdi32.GetDeviceCaps.argtypes = (ctypes.c_void_p, ctypes.c_int)

    window_station = user32.GetProcessWindowStation()
    flags = UserObjectFlags()
    needed = ctypes.c_uint()
    flags_read = bool(
        window_station
        and user32.GetUserObjectInformationW(
            window_station,
            1,  # UOI_FLAGS
            ctypes.byref(flags),
            ctypes.sizeof(flags),
            ctypes.byref(needed),
        )
    )
    window_station_visible = flags_read and bool(flags.flags & 0x0001)
    thread_desktop_present = bool(
        user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    )
    session_id = ctypes.c_uint()
    session_known = bool(
        kernel32.ProcessIdToSessionId(
            kernel32.GetCurrentProcessId(),
            ctypes.byref(session_id),
        )
    )
    interactive = _windows_session_is_interactive(
        session_id=int(session_id.value) if session_known else 0,
        window_station_visible=window_station_visible,
        thread_desktop_present=thread_desktop_present,
        session_name=os.environ.get("SESSIONNAME", ""),
    )

    width = int(user32.GetSystemMetrics(0))
    height = int(user32.GetSystemMetrics(1))
    device_context = user32.GetDC(None)
    if device_context:
        try:
            physical_width = int(gdi32.GetDeviceCaps(device_context, 118))
            physical_height = int(gdi32.GetDeviceCaps(device_context, 117))
            if physical_width > 0 and physical_height > 0:
                width = physical_width
                height = physical_height
        finally:
            user32.ReleaseDC(None, device_context)

    dpi: int | None = None
    if hasattr(user32, "GetDpiForSystem"):
        measured_dpi = int(user32.GetDpiForSystem())
        if measured_dpi > 0:
            dpi = measured_dpi
    return DisplayInfo("Windows", interactive, width, height, dpi)


def _read_macos_display_info() -> DisplayInfo:
    quartz: Any = importlib.import_module("Quartz")
    session_object = quartz.CGSessionCopyCurrentDictionary()
    session = session_object if isinstance(session_object, Mapping) else {}
    on_console = bool(
        session.get("kCGSessionOnConsoleKey", session.get("CGSSessionOnConsoleKey", False))
    )
    login_done = bool(
        session.get("kCGSessionLoginDoneKey", session.get("CGSSessionLoginDoneKey", True))
    )
    display_id = quartz.CGMainDisplayID()
    width = int(quartz.CGDisplayPixelsWide(display_id))
    height = int(quartz.CGDisplayPixelsHigh(display_id))
    return DisplayInfo("macOS", on_console and login_done, width, height)


def read_display_info(system_name: str | None = None) -> DisplayInfo:
    """Read interactive-session and primary-display state for Windows or macOS."""

    current_system = system_name or platform.system()
    if current_system == "Windows":
        return _read_windows_display_info()
    if current_system == "Darwin":
        return _read_macos_display_info()
    raise RuntimeError("Unsupported GUI platform")


def probe_gui_display(
    minimum_width: int = DEFAULT_MIN_DISPLAY_WIDTH,
    minimum_height: int = DEFAULT_MIN_DISPLAY_HEIGHT,
    *,
    display_reader: DisplayReader = lambda: read_display_info(),
) -> ProbeResult:
    """Require a visible interactive GUI and a sufficiently large display."""

    thresholds: dict[str, DetailValue] = {
        "minimum_width": minimum_width,
        "minimum_height": minimum_height,
    }
    if minimum_width <= 0 or minimum_height <= 0:
        return _fail("gui_display", "Display minimums must be positive.", thresholds)

    try:
        display = display_reader()
    except Exception:
        return _fail(
            "gui_display",
            "Interactive GUI and display dimensions could not be measured.",
            thresholds,
        )

    details: dict[str, DetailValue] = {
        **thresholds,
        "platform": display.platform,
        "interactive": display.interactive,
        "width": display.width,
        "height": display.height,
        "dpi": display.dpi,
    }
    if not display.interactive:
        return _fail("gui_display", "No visible interactive GUI session is available.", details)
    if display.width < minimum_width or display.height < minimum_height:
        return _fail("gui_display", "Display dimensions are below the required minimum.", details)
    return _pass("gui_display", "Interactive GUI and display dimensions are viable.", details)


def probe_display(
    minimum_width: int = DEFAULT_MIN_DISPLAY_WIDTH,
    minimum_height: int = DEFAULT_MIN_DISPLAY_HEIGHT,
    *,
    display_reader: DisplayReader = lambda: read_display_info(),
) -> ProbeResult:
    """Compatibility alias for :func:`probe_gui_display`."""

    return probe_gui_display(
        minimum_width,
        minimum_height,
        display_reader=display_reader,
    )


def default_desktop_executable(
    system_name: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Return the conventional Innervision Desktop executable for this OS."""

    current_system = system_name or platform.system()
    environment = os.environ if environ is None else environ
    if current_system == "Windows":
        local_app_data = environment.get("LOCALAPPDATA")
        if not local_app_data:
            return None
        return (
            Path(local_app_data)
            / "InnervisionDesktop"
            / "app-0.3.5"
            / "Innervision Desktop.exe"
        )
    if current_system == "Darwin":
        return Path(
            "/Applications/Innervision Desktop.app/Contents/MacOS/Innervision Desktop"
        )
    return None


def probe_desktop_executable(
    executable: Path | None,
    *,
    path_is_file: PathIsFile = _default_path_is_file,
) -> ProbeResult:
    """Require the configured Innervision Desktop executable to exist."""

    if executable is None:
        return _fail(
            "desktop_executable",
            "Innervision Desktop executable is not configured for this platform.",
            {"configured": False},
        )

    details: dict[str, DetailValue] = {
        "configured": True,
        "path": str(executable),
    }
    try:
        exists = path_is_file(executable)
    except Exception:
        return _fail(
            "desktop_executable",
            "Innervision Desktop executable could not be inspected.",
            details,
        )
    details["exists"] = exists
    if not exists:
        return _fail(
            "desktop_executable",
            "Innervision Desktop executable does not exist.",
            details,
        )
    return _pass(
        "desktop_executable",
        "Innervision Desktop executable exists.",
        details,
    )


_ENVIRONMENT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_reserved_target_auth_environment_name(value: str) -> bool:
    """Return whether *value* has a child-runtime or provider-secret role."""

    return value.casefold() in RESERVED_TARGET_AUTH_ENVIRONMENT_NAMES


def _safe_http_url(
    value: str,
    *,
    require_secure_transport: bool,
) -> str | None:
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return None

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment:
        return None
    if (
        require_secure_transport
        and parsed.scheme != "https"
        and parsed.hostname.lower() not in _LOOPBACK_HOSTS
    ):
        return None
    return value.rstrip("/")


def probe_target_auth(
    url: str | None,
    token_env: str = TARGET_AUTH_TOKEN_ENV,
    *,
    environ: Mapping[str, str] | None = None,
    http_get: HTTPGet = _default_http_get,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> ProbeResult:
    """Probe target authentication with an environment-only bearer token."""

    if url is None:
        return _skip("target_auth", "Target authentication probe was not requested.")

    details: dict[str, DetailValue] = {"credential_env": token_env}
    safe_url = _safe_http_url(url, require_secure_transport=True)
    if safe_url is None:
        return _fail(
            "target_auth",
            "Target authentication probe URL is invalid or unsafe.",
            details,
        )
    if not isinstance(token_env, str) or not _ENVIRONMENT_NAME.fullmatch(token_env):
        return _fail(
            "target_auth",
            "Target authentication credential environment name is invalid.",
            details,
        )
    if is_reserved_target_auth_environment_name(token_env):
        return _fail(
            "target_auth",
            "Target authentication credential environment name is reserved.",
            details,
        )
    if timeout_seconds <= 0:
        return _fail("target_auth", "HTTP timeout must be positive.", details)

    environment = os.environ if environ is None else environ
    token = environment.get(token_env, "").strip()
    if not token:
        return _fail(
            "target_auth",
            "Target authentication credential is not configured in the environment.",
            details,
        )
    if token in safe_url:
        return _fail(
            "target_auth",
            "Target authentication credential must not appear in the probe URL.",
            details,
        )

    try:
        response = http_get(
            safe_url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {token}",
            },
            timeout=timeout_seconds,
        )
        status_code = int(response.status_code)
    except Exception:
        return _fail(
            "target_auth",
            "Target authentication request failed.",
            details,
        )

    details["http_status"] = status_code
    if not 200 <= status_code < 300:
        return _fail(
            "target_auth",
            "Target authentication was rejected or unavailable.",
            details,
        )
    return _pass("target_auth", "Target authentication succeeded.", details)


def _response_json(response: HTTPResponse) -> Mapping[str, object] | None:
    try:
        payload = response.json()
    except Exception:
        return None
    return payload if isinstance(payload, Mapping) else None


def _model_matches(requested: str, available: str) -> bool:
    return available == requested or (
        ":" not in requested and available.startswith(f"{requested}:")
    )


def probe_ollama_model(
    model: str,
    *,
    environ: Mapping[str, str] | None = None,
    http_get: HTTPGet = _default_http_get,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    host: str | None = None,
) -> ProbeResult:
    """Check Ollama's model list without running inference."""

    details: dict[str, DetailValue] = {
        "provider": Provider.OLLAMA.value,
        "model": model,
        "request_kind": "model_list",
    }
    if not model.strip():
        return _fail("provider_model", "A model name is required.", details)
    if timeout_seconds <= 0:
        return _fail("provider_model", "HTTP timeout must be positive.", details)

    environment = os.environ if environ is None else environ
    configured_host = host or environment.get("OLLAMA_HOST") or "http://localhost:11434"
    if "://" not in configured_host:
        configured_host = f"http://{configured_host}"
    safe_host = _safe_http_url(configured_host, require_secure_transport=False)
    if safe_host is None:
        return _fail("provider_model", "Ollama host URL is invalid or unsafe.", details)

    try:
        response = http_get(
            f"{safe_host}/api/tags",
            headers={"Accept": "application/json"},
            timeout=timeout_seconds,
        )
        status_code = int(response.status_code)
    except Exception:
        return _fail("provider_model", "Ollama model-list request failed.", details)

    details["http_status"] = status_code
    if status_code != 200:
        return _fail("provider_model", "Ollama model list is unavailable.", details)
    payload = _response_json(response)
    models = payload.get("models") if payload is not None else None
    if not isinstance(models, list):
        return _fail("provider_model", "Ollama returned an invalid model list.", details)

    available_names: list[str] = []
    for item in models:
        if not isinstance(item, Mapping):
            continue
        name = item.get("name", item.get("model"))
        if isinstance(name, str):
            available_names.append(name)
    details["available_model_count"] = len(available_names)
    if not any(_model_matches(model, available) for available in available_names):
        return _fail("provider_model", "Requested Ollama model is unavailable.", details)
    return _pass("provider_model", "Requested Ollama model is available.", details)


def probe_openai_model(
    model: str,
    *,
    environ: Mapping[str, str] | None = None,
    http_get: HTTPGet = _default_http_get,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> ProbeResult:
    """Check OpenAI's model list without running inference."""

    details: dict[str, DetailValue] = {
        "provider": Provider.OPENAI.value,
        "model": model,
        "credential_env": "OPENAI_API_KEY",
        "request_kind": "model_list",
    }
    if not model.strip():
        return _fail("provider_model", "A model name is required.", details)
    if timeout_seconds <= 0:
        return _fail("provider_model", "HTTP timeout must be positive.", details)

    environment = os.environ if environ is None else environ
    api_key = environment.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        return _fail(
            "provider_model",
            "OPENAI_API_KEY is not configured in the environment.",
            details,
        )

    try:
        response = http_get(
            "https://api.openai.com/v1/models",
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            timeout=timeout_seconds,
        )
        status_code = int(response.status_code)
    except Exception:
        return _fail("provider_model", "OpenAI model-list request failed.", details)

    details["http_status"] = status_code
    if status_code != 200:
        return _fail("provider_model", "OpenAI model list is unavailable.", details)
    payload = _response_json(response)
    model_data = payload.get("data") if payload is not None else None
    if not isinstance(model_data, list):
        return _fail("provider_model", "OpenAI returned an invalid model list.", details)

    available_ids = [
        item.get("id")
        for item in model_data
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    ]
    details["available_model_count"] = len(available_ids)
    if model not in available_ids:
        return _fail("provider_model", "Requested OpenAI model is unavailable.", details)
    return _pass("provider_model", "Requested OpenAI model is available.", details)


def probe_gemini_model(
    model: str,
    *,
    environ: Mapping[str, str] | None = None,
    http_get: HTTPGet = _default_http_get,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> ProbeResult:
    """Check Gemini model metadata without running inference."""

    normalized_model = model.removeprefix("models/")
    details: dict[str, DetailValue] = {
        "provider": Provider.GEMINI.value,
        "model": normalized_model,
        "credential_env": "GEMINI_API_KEY",
        "request_kind": "model_metadata",
    }
    if not normalized_model.strip():
        return _fail("provider_model", "A model name is required.", details)
    if timeout_seconds <= 0:
        return _fail("provider_model", "HTTP timeout must be positive.", details)

    environment = os.environ if environ is None else environ
    api_key = environment.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return _fail(
            "provider_model",
            "GEMINI_API_KEY is not configured in the environment.",
            details,
        )

    encoded_model = quote(normalized_model, safe="-._")
    try:
        response = http_get(
            f"https://generativelanguage.googleapis.com/v1beta/models/{encoded_model}",
            headers={
                "Accept": "application/json",
                "X-goog-api-key": api_key,
            },
            timeout=timeout_seconds,
        )
        status_code = int(response.status_code)
    except Exception:
        return _fail("provider_model", "Gemini model-metadata request failed.", details)

    details["http_status"] = status_code
    if status_code != 200:
        return _fail("provider_model", "Gemini model metadata is unavailable.", details)
    payload = _response_json(response)
    returned_name = payload.get("name") if payload is not None else None
    if not isinstance(returned_name, str):
        return _fail("provider_model", "Gemini returned invalid model metadata.", details)
    if returned_name.removeprefix("models/") != normalized_model:
        return _fail("provider_model", "Requested Gemini model is unavailable.", details)
    return _pass("provider_model", "Requested Gemini model is available.", details)


def probe_provider_model(
    provider: Provider | str | None,
    model: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    http_get: HTTPGet = _default_http_get,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ollama_host: str | None = None,
) -> ProbeResult:
    """Dispatch a metadata-only model-availability probe."""

    if provider is None:
        return _skip("provider_model", "Provider/model probe was not requested.")
    try:
        selected_provider = provider if isinstance(provider, Provider) else Provider(provider)
    except ValueError:
        return _fail(
            "provider_model",
            "Provider is unsupported.",
            {"provider": str(provider)},
        )

    selected_model = model or DEFAULT_MODELS[selected_provider]
    if selected_provider is Provider.OLLAMA:
        return probe_ollama_model(
            selected_model,
            environ=environ,
            http_get=http_get,
            timeout_seconds=timeout_seconds,
            host=ollama_host,
        )
    if selected_provider is Provider.OPENAI:
        return probe_openai_model(
            selected_model,
            environ=environ,
            http_get=http_get,
            timeout_seconds=timeout_seconds,
        )
    return probe_gemini_model(
        selected_model,
        environ=environ,
        http_get=http_get,
        timeout_seconds=timeout_seconds,
    )


def run_preflight(
    config: PreflightConfig,
    *,
    dependencies: PreflightDependencies | None = None,
    environ: Mapping[str, str] | None = None,
) -> PreflightReport:
    """Run all core probes and configured remote probes in fail-closed order."""

    deps = dependencies or PreflightDependencies()
    environment = os.environ if environ is None else environ
    desktop_executable = config.desktop_executable or default_desktop_executable(
        environ=environment
    )
    results = (
        probe_free_disk(
            config.disk_path,
            config.minimum_free_gb,
            disk_usage=deps.disk_usage,
        ),
        probe_gui_display(
            config.minimum_display_width,
            config.minimum_display_height,
            display_reader=deps.display_reader,
        ),
        probe_desktop_executable(
            desktop_executable,
            path_is_file=deps.path_is_file,
        ),
        probe_target_auth(
            config.target_auth_url,
            config.target_auth_token_env,
            environ=environment,
            http_get=deps.http_get,
            timeout_seconds=config.timeout_seconds,
        ),
        probe_provider_model(
            config.provider,
            config.model,
            environ=environment,
            http_get=deps.http_get,
            timeout_seconds=config.timeout_seconds,
            ollama_host=config.ollama_host,
        ),
    )
    return PreflightReport(results)


def format_human_report(report: PreflightReport) -> str:
    """Render a concise human-readable report without external error text."""

    lines = ["Innervision preflight"]
    for result in report.results:
        marker = {
            ProbeStatus.PASS: "PASS",
            ProbeStatus.FAIL: "FAIL",
            ProbeStatus.SKIP: "SKIP",
        }[result.status]
        requirement = "required" if result.required else "optional"
        lines.append(f"[{marker}] {result.name} ({requirement}): {result.summary}")
        if result.details:
            measurements = ", ".join(
                f"{key}={value}" for key, value in sorted(result.details.items())
            )
            lines.append(f"       {measurements}")
    lines.append("Preflight passed." if report.passed else "Preflight failed.")
    return "\n".join(lines)

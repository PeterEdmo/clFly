"""Runtime configuration and stdlib .env loading."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PROVIDER_ORDER: tuple[str, ...] = ("aeroapi", "aviationstack", "adsblol")
VALID_PROVIDERS: frozenset[str] = frozenset(DEFAULT_PROVIDER_ORDER)
PROVIDER_KEY_ENV: dict[str, str] = {
    "aeroapi": "AEROAPI_API_KEY",
    "aviationstack": "AVIATIONSTACK_API_KEY",
}
DEFAULT_AEROAPI_MONTHLY_CAP = 500
DEFAULT_AVIATIONSTACK_MONTHLY_CAP = 95

_SAFE_UNQUOTED_VALUE_RE = re.compile(r"^[A-Za-z0-9._:/+-]+$")
_VALID_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return max(0, parsed)


def _parse_provider_order(value: str | None) -> tuple[str, ...]:
    if not value:
        return DEFAULT_PROVIDER_ORDER
    items: list[str] = []
    for raw in value.split(","):
        name = raw.strip().lower()
        if name in VALID_PROVIDERS and name not in items:
            items.append(name)
    return tuple(items) if items else DEFAULT_PROVIDER_ORDER


def read_dotenv(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE entries from a local .env file without extra dependencies."""
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def default_cache_dir(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    xdg = source.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "clfly"
    if sys.platform == "win32":
        local_app_data = source.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "clfly"
    return Path.home() / ".cache" / "clfly"


def default_config_dir(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    xdg = source.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "clfly"
    if sys.platform == "win32":
        app_data = source.get("APPDATA")
        if app_data:
            return Path(app_data) / "clfly"
    return Path.home() / ".config" / "clfly"


def default_user_dotenv_path(env: Mapping[str, str] | None = None) -> Path:
    return default_config_dir(env) / ".env"


def format_dotenv_value(value: str) -> str:
    """Format a secret/config value so read_dotenv() round-trips it verbatim."""
    if not value:
        raise ValueError("Value cannot be empty.")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValueError("Value cannot contain newlines or null bytes.")
    if _SAFE_UNQUOTED_VALUE_RE.match(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    raise ValueError("Value cannot contain both single and double quotes.")


def _extract_dotenv_key(raw_line: str) -> str | None:
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    if line.startswith("export "):
        line = line[7:].strip()
    key, _ = line.split("=", 1)
    key = key.strip()
    return key or None


def upsert_dotenv_key(path: Path, key: str, value: str) -> None:
    """Atomically set or update KEY=VALUE in a dotenv file with 0700 dir / 0600 file perms."""
    clean_key = key.strip()
    if not _VALID_KEY_RE.match(clean_key):
        raise ValueError(f"Invalid environment variable name: {key!r}")
    clean_value = value.strip()
    formatted = format_dotenv_value(clean_value)
    new_line = f"{clean_key}={formatted}"

    dir_existed = path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not dir_existed and os.name == "posix":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass

    existing_lines: list[str] = []
    if path.is_file():
        existing_lines = path.read_text(encoding="utf-8").splitlines()

    updated_lines: list[str] = []
    replaced = False
    for line in existing_lines:
        if _extract_dotenv_key(line) == clean_key:
            if not replaced:
                updated_lines.append(new_line)
                replaced = True
            continue
        updated_lines.append(line)
    if not replaced:
        updated_lines.append(new_line)

    payload = "\n".join(updated_lines) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix="env-", dir=path.parent)
    try:
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def detect_key_override(
    env_var: str,
    target_path: Path,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Return a human-readable source name if env or ./.env shadows target_path for env_var."""
    source_env = os.environ if env is None else env
    if (source_env.get(env_var) or "").strip():
        return "environment variable"

    local_dotenv = (cwd or Path.cwd()) / ".env"
    try:
        same_file = local_dotenv.resolve() == target_path.resolve()
    except OSError:
        same_file = False
    if not same_file and local_dotenv.is_file():
        if (read_dotenv(local_dotenv).get(env_var) or "").strip():
            return str(local_dotenv)
    return None


@dataclass(frozen=True, slots=True)
class Settings:
    aeroapi_key: str | None = None
    aviationstack_key: str | None = None
    aviationstack_https: bool = False
    provider_order: tuple[str, ...] = DEFAULT_PROVIDER_ORDER
    aeroapi_monthly_cap: int = DEFAULT_AEROAPI_MONTHLY_CAP
    aviationstack_monthly_cap: int = DEFAULT_AVIATIONSTACK_MONTHLY_CAP
    timeout_s: float = 10.0
    cache_dir: Path = default_cache_dir()
    config_sources: tuple[Path, ...] = ()

    @property
    def aviationstack_base_url(self) -> str:
        scheme = "https" if self.aviationstack_https else "http"
        return f"{scheme}://api.aviationstack.com/v1"

    def monthly_cap_for(self, provider: str) -> int | None:
        if provider == "aeroapi":
            return self.aeroapi_monthly_cap
        if provider == "aviationstack":
            return self.aviationstack_monthly_cap
        return None


def _resolve_dotenv_candidates(
    *,
    dotenv_path: Path | None,
    user_dotenv_path: Path | None,
    source_env: Mapping[str, str],
) -> tuple[Path, ...]:
    # Preserve test isolation: passing only dotenv_path skips the real user config file.
    if dotenv_path is not None and user_dotenv_path is None:
        return (dotenv_path,)

    local_path = dotenv_path if dotenv_path is not None else (Path.cwd() / ".env")
    user_path = user_dotenv_path if user_dotenv_path is not None else default_user_dotenv_path(source_env)

    ordered: list[Path] = []
    seen: set[Path] = set()
    for candidate in (local_path, user_path):
        try:
            key = candidate.resolve()
        except OSError:
            key = candidate
        if key not in seen:
            seen.add(key)
            ordered.append(candidate)
    return tuple(ordered)


def load_settings(
    *,
    aviationstack_https: bool | None = None,
    dotenv_path: Path | None = None,
    user_dotenv_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    source_env = dict(os.environ if env is None else env)
    candidates = _resolve_dotenv_candidates(
        dotenv_path=dotenv_path,
        user_dotenv_path=user_dotenv_path,
        source_env=source_env,
    )
    loaded_sources = tuple(path for path in candidates if path.is_file())
    dotenv_values: dict[str, str] = {}
    # Merge lowest-priority first so ./.env overrides ~/.config/clfly/.env.
    for path in reversed(loaded_sources):
        dotenv_values.update(read_dotenv(path))

    def _get(name: str) -> str | None:
        val = source_env.get(name)
        if val is not None and val.strip():
            return val.strip()
        dot_val = dotenv_values.get(name)
        if dot_val is not None and dot_val.strip():
            return dot_val.strip()
        return None

    use_https = (
        aviationstack_https
        if aviationstack_https is not None
        else _parse_bool(_get("CLFLY_AVIATIONSTACK_USE_HTTPS"), default=False)
    )

    return Settings(
        aeroapi_key=_get("AEROAPI_API_KEY"),
        aviationstack_key=_get("AVIATIONSTACK_API_KEY"),
        aviationstack_https=use_https,
        provider_order=_parse_provider_order(_get("CLFLY_PROVIDER_ORDER")),
        aeroapi_monthly_cap=_parse_int(
            _get("CLFLY_AEROAPI_MAX_CALLS_PER_MONTH"),
            DEFAULT_AEROAPI_MONTHLY_CAP,
        ),
        aviationstack_monthly_cap=_parse_int(
            _get("CLFLY_AVIATIONSTACK_MAX_CALLS_PER_MONTH"),
            DEFAULT_AVIATIONSTACK_MONTHLY_CAP,
        ),
        cache_dir=default_cache_dir(source_env),
        config_sources=loaded_sources,
    )

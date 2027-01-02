"""Shared provider protocol, exception hierarchy, and identifier parsing."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal, Protocol

from clfly.models import AirspaceSnapshot, Coord, TrackedFlight

FEET_TO_METERS = 0.3048
KNOTS_TO_KMH = 1.852
NM_TO_KM = 1.852
STATUTE_MILES_TO_KM = 1.609344
FPM_TO_MPS = 0.00508

_ICAO_IDENT_RE = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]?$")
_IATA_IDENT_RE = re.compile(r"^[A-Z0-9]{2}\d{1,4}[A-Z]?$")
_REG_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,11}$")


class ProviderError(Exception):
    """Base exception for flight data providers."""


class MissingApiKeyError(ProviderError):
    """Raised when a provider requires an API key that is not configured."""


class AuthError(ProviderError):
    """Raised when API authentication fails (401/403/invalid_access_key)."""


class HttpsRestrictedError(ProviderError):
    """Raised when a free-tier endpoint rejects HTTPS."""


class QuotaExceededError(ProviderError):
    """Raised when local budget guard or remote rate/usage limit is hit."""


class FlightNotFoundError(ProviderError):
    """Raised when a provider returns no matching flight."""


class FlightProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def fetch_flight(
        self,
        ident: str,
        *,
        force_icao: bool = False,
        include_track: bool = True,
    ) -> TrackedFlight: ...


class RegistrationProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def fetch_by_registration(
        self,
        reg: str,
        *,
        include_track: bool = True,
    ) -> TrackedFlight: ...


class AirspaceProvider(Protocol):
    name: str

    def fetch_nearby(
        self,
        center: Coord,
        radius_nm: float,
        *,
        center_label: str = "",
    ) -> AirspaceSnapshot: ...


def normalize_registration(reg: str) -> str:
    """Normalize an aircraft tail number / registration for API lookup."""
    clean = re.sub(r"\s+", "", reg.strip().upper())
    if not clean or not _REG_RE.match(clean):
        raise ValueError(f"Invalid aircraft registration: {reg!r}")
    return clean


def parse_flight_ident(code: str, *, force_icao: bool = False) -> tuple[str, Literal["iata", "icao"]]:
    """Normalize a flight code and classify whether it looks like IATA or ICAO."""
    clean = re.sub(r"\s+", "", code.strip().upper())
    if not clean:
        raise ValueError("Flight identifier cannot be empty.")
    if force_icao:
        return clean, "icao"
    if _ICAO_IDENT_RE.match(clean):
        return clean, "icao"
    if _IATA_IDENT_RE.match(clean):
        return clean, "iata"
    return clean, "icao" if len(clean) >= 5 and clean[:3].isalpha() else "iata"


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def parse_unix_datetime(value: int | float | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        dt = parse_iso_datetime(value)
        if dt is not None:
            return dt
        try:
            value = float(value)
        except ValueError:
            return None
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def redact_secret(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "***")

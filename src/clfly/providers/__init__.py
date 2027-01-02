"""Flight data providers and automatic fallback chain."""

from clfly.providers.adsblol import AdsbLolProvider
from clfly.providers.aeroapi import AeroAPIProvider
from clfly.providers.aviationstack import AviationstackProvider
from clfly.providers.base import (
    AirspaceProvider,
    AuthError,
    FlightNotFoundError,
    FlightProvider,
    HttpsRestrictedError,
    MissingApiKeyError,
    ProviderError,
    QuotaExceededError,
    RegistrationProvider,
    normalize_registration,
    parse_flight_ident,
)
from clfly.providers.chain import ProviderChain

__all__ = [
    "AdsbLolProvider",
    "AeroAPIProvider",
    "AirspaceProvider",
    "AuthError",
    "AviationstackProvider",
    "FlightNotFoundError",
    "FlightProvider",
    "HttpsRestrictedError",
    "MissingApiKeyError",
    "ProviderChain",
    "ProviderError",
    "QuotaExceededError",
    "RegistrationProvider",
    "normalize_registration",
    "parse_flight_ident",
]

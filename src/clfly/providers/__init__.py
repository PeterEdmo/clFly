"""Flight data providers and automatic fallback chain."""

from clfly.providers.adsblol import AdsbLolProvider
from clfly.providers.aeroapi import AeroAPIProvider
from clfly.providers.aviationstack import AviationstackProvider
from clfly.providers.base import (
    AuthError,
    FlightNotFoundError,
    FlightProvider,
    HttpsRestrictedError,
    MissingApiKeyError,
    ProviderError,
    QuotaExceededError,
    parse_flight_ident,
)
from clfly.providers.chain import ProviderChain

__all__ = [
    "AdsbLolProvider",
    "AeroAPIProvider",
    "AuthError",
    "AviationstackProvider",
    "FlightNotFoundError",
    "FlightProvider",
    "HttpsRestrictedError",
    "MissingApiKeyError",
    "ProviderChain",
    "ProviderError",
    "QuotaExceededError",
    "parse_flight_ident",
]

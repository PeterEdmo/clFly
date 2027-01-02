"""Ordered provider fallback chain."""

from __future__ import annotations

from collections.abc import Sequence

from clfly.models import TrackedFlight
from clfly.providers.base import FlightProvider, ProviderError


class ProviderChain:
    """Tries configured providers in order, recording fallback reasons transparently."""

    def __init__(self, providers: Sequence[FlightProvider]) -> None:
        self.providers = list(providers)

    def fetch_flight(
        self,
        ident: str,
        *,
        force_icao: bool = False,
        include_track: bool = True,
    ) -> TrackedFlight:
        notes: list[str] = []
        for provider in self.providers:
            if not provider.is_configured():
                notes.append(f"{provider.name}: no API key")
                continue
            try:
                flight = provider.fetch_flight(
                    ident,
                    force_icao=force_icao,
                    include_track=include_track,
                )
            except ProviderError as exc:
                notes.append(f"{provider.name}: {exc}")
                continue
            flight.fallback_notes = notes
            return flight

        summary = "; ".join(notes) if notes else "no providers configured"
        raise ProviderError(f"Could not fetch {ident} from any provider ({summary})")

    def fetch_by_registration(
        self,
        reg: str,
        *,
        include_track: bool = True,
    ) -> TrackedFlight:
        notes: list[str] = []
        for provider in self.providers:
            if not provider.is_configured():
                notes.append(f"{provider.name}: no API key")
                continue
            fetch_reg = getattr(provider, "fetch_by_registration", None)
            if not callable(fetch_reg):
                notes.append(f"{provider.name}: registration lookup unsupported")
                continue
            try:
                flight = fetch_reg(reg, include_track=include_track)
            except ProviderError as exc:
                notes.append(f"{provider.name}: {exc}")
                continue
            flight.fallback_notes = notes
            return flight

        summary = "; ".join(notes) if notes else "no providers configured"
        raise ProviderError(f"Could not fetch registration {reg} from any provider ({summary})")

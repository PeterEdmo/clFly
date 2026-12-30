"""Static airline IATA <-> ICAO mapping for seamless callsign conversion."""

from __future__ import annotations

import json
import re
from importlib import resources

_FLIGHT_RE = re.compile(r"^([A-Z0-9]{2,3}?)(\d{1,4}[A-Z]?)$")
_ICAO_FLIGHT_RE = re.compile(r"^([A-Z]{3})(\d{1,4}[A-Z]?)$")
_IATA_FLIGHT_RE = re.compile(r"^([A-Z0-9]{2})(\d{1,4}[A-Z]?)$")


class AirlineDirectory:
    """Maps IATA airline prefixes (e.g. BA) to ICAO prefixes (e.g. BAW) and names."""

    def __init__(self) -> None:
        self._by_iata: dict[str, dict[str, str]] | None = None
        self._by_icao: dict[str, dict[str, str]] | None = None

    def _ensure_loaded(self) -> None:
        if self._by_iata is not None and self._by_icao is not None:
            return
        by_iata: dict[str, dict[str, str]] = {}
        by_icao: dict[str, dict[str, str]] = {}
        try:
            raw = (
                resources.files("clfly.data")
                .joinpath("airlines.json")
                .read_text(encoding="utf-8")
            )
            data = json.loads(raw)
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict):
            for iata, entry in data.items():
                if not isinstance(entry, dict):
                    continue
                code_iata = iata.upper()
                icao = str(entry.get("icao", "")).upper()
                name = str(entry.get("name", ""))
                record = {"iata": code_iata, "icao": icao, "name": name}
                by_iata[code_iata] = record
                if icao:
                    by_icao[icao] = record
        self._by_iata = by_iata
        self._by_icao = by_icao

    def iata_to_icao(self, prefix: str) -> str | None:
        self._ensure_loaded()
        assert self._by_iata is not None
        entry = self._by_iata.get(prefix.strip().upper())
        return entry["icao"] if entry and entry.get("icao") else None

    def name_for(self, *, iata: str | None = None, icao: str | None = None) -> str | None:
        self._ensure_loaded()
        assert self._by_iata is not None and self._by_icao is not None
        if icao:
            entry = self._by_icao.get(icao.strip().upper())
            if entry and entry.get("name"):
                return entry["name"]
        if iata:
            entry = self._by_iata.get(iata.strip().upper())
            if entry and entry.get("name"):
                return entry["name"]
        return None

    def to_icao_callsign(self, ident: str, *, force_icao: bool = False) -> str:
        """Convert an IATA flight number (e.g. BA177) to an ICAO callsign (BAW177) if known."""
        clean = re.sub(r"\s+", "", ident.strip().upper())
        if force_icao:
            return clean
        # Already looks like a 3-letter ICAO callsign (e.g. BAW177, DAL1)
        if _ICAO_FLIGHT_RE.match(clean):
            return clean
        match = _IATA_FLIGHT_RE.match(clean)
        if match:
            prefix, number = match.groups()
            icao = self.iata_to_icao(prefix)
            if icao:
                return f"{icao}{number}"
        return clean

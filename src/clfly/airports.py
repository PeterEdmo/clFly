"""Static airport coordinate lookup with optional on-disk fallback cache."""

from __future__ import annotations

import json
import os
import tempfile
from importlib import resources
from pathlib import Path
from typing import Any

from clfly.models import Coord


class AirportDirectory:
    """Resolves IATA/ICAO airport codes to coordinates and display names."""

    def __init__(self, cache_path: Path | None = None) -> None:
        self._cache_path = cache_path
        self._by_iata: dict[str, dict[str, Any]] | None = None
        self._by_icao: dict[str, dict[str, Any]] | None = None
        self._cache: dict[str, dict[str, Any]] | None = None

    def _ensure_loaded(self) -> None:
        if self._by_iata is not None and self._by_icao is not None:
            return
        by_iata: dict[str, dict[str, Any]] = {}
        by_icao: dict[str, dict[str, Any]] = {}
        try:
            raw = (
                resources.files("clfly.data")
                .joinpath("airports.json")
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
                by_iata[code_iata] = entry
                code_icao = entry.get("icao")
                if isinstance(code_icao, str) and code_icao:
                    by_icao[code_icao.upper()] = {**entry, "iata": code_iata}
        self._by_iata = by_iata
        self._by_icao = by_icao

    def _ensure_cache(self) -> dict[str, dict[str, Any]]:
        if self._cache is not None:
            return self._cache
        cache: dict[str, dict[str, Any]] = {}
        if self._cache_path and self._cache_path.is_file():
            try:
                loaded = json.loads(self._cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cache = {
                        str(k).upper(): v for k, v in loaded.items() if isinstance(v, dict)
                    }
            except (OSError, json.JSONDecodeError):
                cache = {}
        self._cache = cache
        return cache

    def _save_cache(self) -> None:
        if not self._cache_path or self._cache is None:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix="airports-", suffix=".json", dir=self._cache_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh, separators=(",", ":"), sort_keys=True)
            os.replace(tmp_name, self._cache_path)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    def lookup(
        self,
        *,
        iata: str | None = None,
        icao: str | None = None,
    ) -> dict[str, Any] | None:
        self._ensure_loaded()
        assert self._by_iata is not None and self._by_icao is not None
        cache = self._ensure_cache()

        if iata:
            key = iata.strip().upper()
            if key in cache:
                return cache[key]
            if key in self._by_iata:
                return {"iata": key, **self._by_iata[key]}

        if icao:
            key = icao.strip().upper()
            if key in cache:
                return cache[key]
            if key in self._by_icao:
                return self._by_icao[key]

        return None

    def lookup_coord(self, *, iata: str | None = None, icao: str | None = None) -> Coord | None:
        entry = self.lookup(iata=iata, icao=icao)
        if not entry:
            return None
        try:
            return Coord(lat=float(entry["lat"]), lon=float(entry["lon"]))
        except (KeyError, TypeError, ValueError):
            return None

    def store(
        self,
        *,
        iata: str | None,
        icao: str | None,
        lat: float,
        lon: float,
        name: str | None = None,
        city: str | None = None,
    ) -> None:
        cache = self._ensure_cache()
        record: dict[str, Any] = {"lat": round(float(lat), 4), "lon": round(float(lon), 4)}
        if iata:
            record["iata"] = iata.strip().upper()
        if icao:
            record["icao"] = icao.strip().upper()
        if name:
            record["name"] = name
        if city:
            record["city"] = city
        changed = False
        for key in (iata, icao):
            if key:
                norm = key.strip().upper()
                cache[norm] = record
                changed = True
        if changed:
            self._save_cache()

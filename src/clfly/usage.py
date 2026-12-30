"""Local monthly API call tracker to guard free/card-backed quotas."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def current_month_key(now: datetime | None = None) -> str:
    ts = now or datetime.now(UTC)
    return ts.strftime("%Y-%m")


class UsageTracker:
    """Persists per-month API request counts by provider and endpoint."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="usage-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
            os.replace(tmp_name, self.path)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    def month_data(self, month: str | None = None) -> dict[str, dict[str, int]]:
        key = month or current_month_key()
        raw = self._load().get(key, {})
        if not isinstance(raw, dict):
            return {}
        result: dict[str, dict[str, int]] = {}
        for provider, endpoints in raw.items():
            if isinstance(endpoints, dict):
                result[provider] = {
                    ep: int(val) for ep, val in endpoints.items() if isinstance(val, (int, float))
                }
        return result

    def provider_total(self, provider: str, month: str | None = None) -> int:
        endpoints = self.month_data(month).get(provider, {})
        return sum(endpoints.values())

    def can_call(
        self,
        provider: str,
        cap: int | None,
        *,
        cost: int = 1,
        month: str | None = None,
    ) -> bool:
        if cap is None:
            return True
        return (self.provider_total(provider, month) + cost) <= cap

    def record(
        self,
        provider: str,
        endpoint: str,
        *,
        count: int = 1,
        month: str | None = None,
    ) -> None:
        if count <= 0:
            return
        key = month or current_month_key()
        data = self._load()
        month_bucket = data.setdefault(key, {})
        if not isinstance(month_bucket, dict):
            month_bucket = {}
            data[key] = month_bucket
        prov_bucket = month_bucket.setdefault(provider, {})
        if not isinstance(prov_bucket, dict):
            prov_bucket = {}
            month_bucket[provider] = prov_bucket
        prov_bucket[endpoint] = int(prov_bucket.get(endpoint, 0)) + count
        self._save(data)

    def summary(self, month: str | None = None) -> dict[str, dict[str, int]]:
        return self.month_data(month)

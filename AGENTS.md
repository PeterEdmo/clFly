# AGENTS.md

## Current State

- `clfly` is a Python CLI flight tracker (branch `feat/cli-scaffold`) using `src/` layout under `src/clfly/` and configured via `pyproject.toml` (`setuptools`, `click`, `requests`, `rich`).
- Supports a provider-agnostic fallback chain: `aeroapi` (FlightAware AeroAPI v4) → `aviationstack` → `adsblol` (`api.adsb.lol` + `api.adsbdb.com`, zero-key fallback).
- Renders terminal flight maps with pure-Python Unicode Braille (`2×4` subpixels/cell) + bundled Natural Earth 110m coastlines (`--ascii` fallback) and `Rich` telemetry panels.

## Key Paths

- `src/clfly/cli.py`: `click` CLI entrypoint (`clfly.cli:main`).
- `src/clfly/config.py`: Env & optional runtime `.env` config (`AEROAPI_API_KEY`, `AVIATIONSTACK_API_KEY`, caps, provider order).
- `src/clfly/usage.py`: Local monthly quota tracker (`$XDG_CACHE_HOME/clfly/usage.json`).
- `src/clfly/providers/`: `base.py`, `aeroapi.py`, `aviationstack.py`, `adsblol.py`, `chain.py`.
- `src/clfly/geo.py`: Haversine, SLERP great-circle interpolation, antimeridian unwrapping, local cosine-corrected `Viewport`.
- `src/clfly/render/`: `canvas.py` (`BrailleCanvas` / `AsciiCanvas`), `map_view.py`, `dashboard.py`.
- `src/clfly/data/`: Bundled public-domain `coastlines_110m.json`, `airports.json`, `airlines.json`.
- `src/clfly/demo.py`: Offline fixtures (`BA177`, `JL43`, `QF11`, `DAL1`).
- `tests/`: Stdlib `unittest` suite (`test_geo.py`, `test_usage_and_data.py`, `test_providers.py`, `test_rendering_and_cli.py`).

## Dev & Test Commands

```bash
# Run CLI from source (no venv/install needed when click/requests/rich are installed)
PYTHONPATH=src python3 -m clfly --demo
PYTHONPATH=src python3 -m clfly --demo QF11 --ascii
PYTHONPATH=src python3 -m clfly --usage

# Run unit tests
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## OpenCode Permissions & Secrets

- `opencode.jsonc` denies reading `*.env` and `.env.*`, allows `git status *` and `git diff *`, and asks before accessing external directories.
- `.gitignore` ignores `.env`, `.env.*`, and standard Python build/test artifacts.
- Never log, commit, or print `AEROAPI_API_KEY` or `AVIATIONSTACK_API_KEY`.

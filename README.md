# clfly

Terminal flight tracker with crisp Unicode Braille maps (`2×4` subpixels per cell), bundled Natural Earth 110m coastlines, and a provider-agnostic backend that automatically falls back across:

1. **FlightAware AeroAPI v4** (`AEROAPI_API_KEY`) — actual flown track, schedules, delays, aircraft type, live position (HTTPS).
2. **Aviationstack** (`AVIATIONSTACK_API_KEY`) — schedules, gates/terminals, delays, live telemetry (uses `http://` by default for free tier).
3. **`adsb.lol` + `adsbdb`** (zero-key fallback) — live ADS-B position, ground speed, true airspeed (`tas`) when broadcast, and route origin/destination lookup.

## Usage

Run directly from source (requires `click`, `requests`, and `rich`):

```bash
PYTHONPATH=src python3 -m clfly --demo          # Transatlantic BA177 with curved track
PYTHONPATH=src python3 -m clfly --demo QF11     # Transpacific antimeridian crossing
PYTHONPATH=src python3 -m clfly --demo JL43     # Great-circle estimate (no live ADS-B)
PYTHONPATH=src python3 -m clfly --demo DAL1     # adsb.lol fallback + True Airspeed
PYTHONPATH=src python3 -m clfly --demo --ascii  # ASCII fallback renderer
PYTHONPATH=src python3 -m clfly --demo --units metric
PYTHONPATH=src python3 -m clfly --demo --json
```

Live tracking:

```bash
clfly BA177                      # auto fallback: aeroapi -> aviationstack -> adsb.lol
clfly BA177 --watch -i 60        # poll every 60s (fetches AeroAPI /track once)
clfly BA177 --provider adsblol   # force zero-key adsb.lol + adsbdb
clfly --add-key                   # interactively save an API key to ~/.config/clfly/.env
clfly --add-key --provider aeroapi
clfly --usage                    # view local monthly call counts vs caps
```

To compare Braille vs. ASCII rendering on real flight data with only one API call:

```bash
clfly BA177 --json > snapshot.json
clfly --from-json snapshot.json
clfly --from-json snapshot.json --ascii
```

## Configuration

Store keys interactively with `clfly --add-key` (saves with `0600` permissions in `$XDG_CONFIG_HOME/clfly/.env`, defaulting to `~/.config/clfly/.env`), or copy `.env.example` to `.env` / `~/.config/clfly/.env`.

Precedence (highest to lowest):

1. Process environment variables
2. `./.env` in the current working directory
3. `$XDG_CONFIG_HOME/clfly/.env` (default `~/.config/clfly/.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AEROAPI_API_KEY` | — | FlightAware AeroAPI v4 key |
| `AVIATIONSTACK_API_KEY` | — | Aviationstack API key |
| `CLFLY_AVIATIONSTACK_USE_HTTPS` | `false` | Use HTTPS for Aviationstack (paid plans) |
| `CLFLY_PROVIDER_ORDER` | `aeroapi,aviationstack,adsblol` | Fallback priority order |
| `CLFLY_AEROAPI_MAX_CALLS_PER_MONTH` | `500` | Local monthly guard to protect card-backed AeroAPI accounts |
| `CLFLY_AVIATIONSTACK_MAX_CALLS_PER_MONTH` | `95` | Local monthly guard for Aviationstack free tier (100/mo) |

Local call counts are stored in `$XDG_CACHE_HOME/clfly/usage.json` (or `~/.cache/clfly/usage.json`).

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Bundled Data Attribution

- Coastlines (`src/clfly/data/coastlines_110m.json`): Natural Earth 110m coastlines (public domain).
- Airports (`src/clfly/data/airports.json`): OurAirports (public domain).
- Airlines (`src/clfly/data/airlines.json`): OpenFlights active airlines (public domain / ODbL).

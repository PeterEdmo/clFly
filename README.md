# clfly

Terminal flight tracker with crisp Unicode Braille maps (`2×4` subpixels per cell), bundled Natural Earth 110m coastlines, and a provider-agnostic backend that automatically falls back across:

1. **FlightAware AeroAPI v4** (`AEROAPI_API_KEY`) — actual flown track, schedules, delays, aircraft type, live position (HTTPS).
2. **Aviationstack** (`AVIATIONSTACK_API_KEY`) — schedules, gates/terminals, delays, live telemetry (uses `http://` by default for free tier).
3. **`adsb.lol` + `adsbdb`** (zero-key fallback) — live ADS-B position, ground speed, true airspeed (`tas`) when broadcast, and route origin/destination lookup.

## Screenshots

**AeroAPI** (`clfly JBU162`) — Unicode Braille map with route, terminal/gate/baggage info, and estimated position:

![clfly tracking JetBlue flight JBU162 from San Juan to Boston using AeroAPI with a Unicode Braille map](docs/screenshots/aeroapi.png)

**Aviationstack** (`clfly CHH766 --provider aviationstack`) — Unicode Braille map with live ADS-B telemetry and flight details:

![clfly tracking Hainan Airlines flight CHH766 from Moscow to Haikou using Aviationstack with live ADS-B telemetry](docs/screenshots/aviationstack.png)

**ASCII fallback** (`clfly --demo --ascii`) — `--ascii` renderer for terminals without Unicode Braille support:

![clfly BA177 demo rendered with the ASCII fallback map and flight telemetry panel](docs/screenshots/ascii.png)

## Installation

Requires Python `3.11+` and runtime dependencies `click`, `requests`, and `rich`. Supports **Linux**, **macOS**, and **Windows**.

### From a GitHub Release (recommended)

Install the published wheel directly from the [latest GitHub Release](https://github.com/PeterEdmo/clFly/releases/latest) (replace `0.1.0` with the release version you want):

```bash
# uv (recommended — Linux, macOS, Windows)
uv tool install https://github.com/PeterEdmo/clFly/releases/download/v0.1.0/clfly-0.1.0-py3-none-any.whl

# pipx (Linux, macOS, Windows)
pipx install https://github.com/PeterEdmo/clFly/releases/download/v0.1.0/clfly-0.1.0-py3-none-any.whl

# pip inside an active virtualenv (Linux, macOS, Windows)
pip install https://github.com/PeterEdmo/clFly/releases/download/v0.1.0/clfly-0.1.0-py3-none-any.whl
```

You can also install directly from a git tag without downloading a wheel manually:

```bash
uv tool install git+https://github.com/PeterEdmo/clFly@v0.1.0
pipx install git+https://github.com/PeterEdmo/clFly@v0.1.0
```

To verify a downloaded wheel or source archive against the release `SHA256SUMS`:

```bash
# Linux
sha256sum -c SHA256SUMS

# macOS
shasum -a 256 -c SHA256SUMS
```

```powershell
# Windows (PowerShell)
Get-FileHash .\clfly-0.1.0-py3-none-any.whl -Algorithm SHA256
# Compare with the hash listed in SHA256SUMS
```

> **Windows terminal note:** Use [Windows Terminal](https://aka.ms/terminal) (UTF-8) for crisp Unicode Braille maps. In legacy consoles or when redirecting output to a pipe/file, set `PYTHONUTF8=1` (and pass `--ascii` if Braille glyphs do not render properly).

### From source (local clone)

#### Option 1: Local installer script (Linux, macOS, WSL — no `pip`/`pipx`/`uv` required)

Uses your existing `python3` environment (PEP 668 safe — does not touch system Python packages) and installs an executable launcher to `~/.local/bin/clfly`:

```bash
# Default: builds a wheel in a temp dir and unpacks it to ~/.local/share/clfly
./scripts/install.sh

# Editable: points ~/.local/bin/clfly directly at this repo's src/ (live edits)
./scripts/install.sh --editable

# Custom location (e.g. system-wide so minimal non-interactive shells see it)
sudo ./scripts/install.sh --prefix /usr/local

# Uninstall (preserves ~/.config/clfly/.env and ~/.cache/clfly/)
./scripts/install.sh --uninstall
```

Run `./scripts/install.sh --help` for all options (`--bin-dir`, `--data-dir`, `--python`).

#### Option 2: Isolated Python CLI (`uv` or `pipx`)

Recommended on other Linux, WSL, or macOS machines so `clfly` manages its own virtualenv and avoids PEP 668 `EXTERNALLY-MANAGED` errors on Debian/Ubuntu:

```bash
# Using uv
uv tool install .          # or: uv tool install -e .

# Using pipx
pipx install .             # or: pipx install -e .
```

### `PATH` Setup

Make sure `~/.local/bin` is on your `PATH` (note that some minimal non-interactive shells only include `/usr/local/bin:/usr/bin:/bin`):

```bash
# bash (~/.bashrc or ~/.profile) / zsh (~/.zshrc)
export PATH="$HOME/.local/bin:$PATH"

# fish
fish_add_path ~/.local/bin
```

### Shell Tab Completion

Once `clfly` is installed on your `PATH`, enable Click tab completion for your shell:

```bash
# bash (~/.bashrc)
eval "$(_CLFLY_COMPLETE=bash_source clfly)"

# zsh (~/.zshrc)
eval "$(_CLFLY_COMPLETE=zsh_source clfly)"

# fish (~/.config/fish/completions/clfly.fish)
_CLFLY_COMPLETE=fish_source clfly > ~/.config/fish/completions/clfly.fish
```

## Usage

After installation, run `clfly` from any directory:

```bash
clfly --demo          # Transatlantic BA177 with curved track
clfly --demo QF11     # Transpacific antimeridian crossing
clfly --demo JL43     # Great-circle estimate (no live ADS-B)
clfly --demo DAL1     # adsb.lol fallback + True Airspeed
clfly --demo --ascii  # ASCII fallback renderer
clfly --demo --units metric
clfly --demo --json
```

Or run directly from source without installing:

```bash
PYTHONPATH=src python3 -m clfly --demo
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

Store keys interactively with `clfly --add-key` (saves in `$XDG_CONFIG_HOME/clfly/.env`, defaulting to `~/.config/clfly/.env` on Linux/macOS with `0600` permissions, or `%APPDATA%\clfly\.env` on Windows), or copy `.env.example` to `.env` or your user config directory.

Precedence (highest to lowest):

1. Process environment variables
2. `./.env` in the current working directory
3. User config `.env` (`$XDG_CONFIG_HOME/clfly/.env`, `%APPDATA%\clfly\.env` on Windows if `XDG_CONFIG_HOME` is unset, or `~/.config/clfly/.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AEROAPI_API_KEY` | — | FlightAware AeroAPI v4 key |
| `AVIATIONSTACK_API_KEY` | — | Aviationstack API key |
| `CLFLY_AVIATIONSTACK_USE_HTTPS` | `false` | Use HTTPS for Aviationstack (paid plans) |
| `CLFLY_PROVIDER_ORDER` | `aeroapi,aviationstack,adsblol` | Fallback priority order |
| `CLFLY_AEROAPI_MAX_CALLS_PER_MONTH` | `500` | Local monthly guard to protect card-backed AeroAPI accounts |
| `CLFLY_AVIATIONSTACK_MAX_CALLS_PER_MONTH` | `95` | Local monthly guard for Aviationstack free tier (100/mo) |

Local call counts are stored in `$XDG_CACHE_HOME/clfly/usage.json`, `%LOCALAPPDATA%\clfly\usage.json` on Windows (when `XDG_CACHE_HOME` is unset), or `~/.cache/clfly/usage.json`.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Creating a Release (maintainers)

Version is sourced dynamically from `src/clfly/__init__.py` (`__version__`).

1. Bump `__version__` in `src/clfly/__init__.py`, commit, and push to `main`.
2. Verify `CI` passes across Linux, macOS, and Windows (or run the `Release` workflow manually via `workflow_dispatch` as a dry run).
3. Push a matching annotated tag to build, smoke-test, and publish the GitHub Release (tags containing `-`, such as `v0.2.0-rc.1`, are marked as prereleases):

```bash
git tag -a v0.1.0 -m "clfly v0.1.0"
git push origin v0.1.0
```

## License

MIT License — see [LICENSE](LICENSE).

## Bundled Data Attribution

- Coastlines (`src/clfly/data/coastlines_110m.json`): Natural Earth 110m coastlines (public domain).
- Airports (`src/clfly/data/airports.json`): OurAirports (public domain).
- Airlines (`src/clfly/data/airlines.json`): OpenFlights active airlines (public domain / ODbL).

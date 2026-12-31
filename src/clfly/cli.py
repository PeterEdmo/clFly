"""Command-line interface for clfly."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import click
from rich.console import Console
from rich.live import Live
from rich.table import Table

from clfly import __version__
from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.config import (
    PROVIDER_KEY_ENV,
    Settings,
    default_user_dotenv_path,
    detect_key_override,
    load_settings,
    read_dotenv,
    upsert_dotenv_key,
)
from clfly.demo import DEMO_CODES, build_demo_flight
from clfly.models import TrackedFlight
from clfly.providers import (
    AdsbLolProvider,
    AeroAPIProvider,
    AviationstackProvider,
    FlightProvider,
    ProviderChain,
    ProviderError,
)
from clfly.render.dashboard import build_dashboard
from clfly.usage import UsageTracker, current_month_key


def _build_chain(
    settings: Settings,
    provider_choice: str,
    *,
    ignore_local_quota: bool,
    allow_airport_fallback: bool,
    usage: UsageTracker,
) -> ProviderChain:
    airports = AirportDirectory(cache_path=settings.cache_dir / "airports_cache.json")
    airlines = AirlineDirectory()
    registry: dict[str, FlightProvider] = {
        "aeroapi": AeroAPIProvider(
            settings.aeroapi_key,
            airports=airports,
            airlines=airlines,
            usage=usage,
            monthly_cap=settings.aeroapi_monthly_cap,
            ignore_local_quota=ignore_local_quota,
            timeout_s=settings.timeout_s,
        ),
        "aviationstack": AviationstackProvider(
            settings.aviationstack_key,
            use_https=settings.aviationstack_https,
            airports=airports,
            usage=usage,
            monthly_cap=settings.aviationstack_monthly_cap,
            ignore_local_quota=ignore_local_quota,
            allow_airport_fallback=allow_airport_fallback,
            timeout_s=settings.timeout_s,
        ),
        "adsblol": AdsbLolProvider(
            airports=airports,
            airlines=airlines,
            timeout_s=settings.timeout_s,
        ),
    }

    if provider_choice == "auto":
        order = settings.provider_order
    else:
        order = (provider_choice,)
    return ProviderChain([registry[name] for name in order if name in registry])


def _print_usage(console: Console, settings: Settings, usage: UsageTracker) -> None:
    month = current_month_key()
    data = usage.summary(month)
    table = Table(title=f"clfly Local API Usage ({month})")
    table.add_column("Provider", style="bold")
    table.add_column("Key Configured")
    table.add_column("Calls Used", justify="right")
    table.add_column("Local Monthly Cap", justify="right")
    table.add_column("Breakdown", style="dim")

    rows = [
        ("aeroapi", bool(settings.aeroapi_key), settings.aeroapi_monthly_cap),
        ("aviationstack", bool(settings.aviationstack_key), settings.aviationstack_monthly_cap),
        ("adsblol", True, None),
    ]
    for name, configured, cap in rows:
        endpoints = data.get(name, {})
        total = sum(endpoints.values())
        breakdown = ", ".join(f"{ep}:{cnt}" for ep, cnt in sorted(endpoints.items())) or "—"
        cap_str = str(cap) if cap is not None else "none (zero-key)"
        key_str = "[green]yes[/green]" if configured else "[dim]no[/dim]"
        table.add_row(name, key_str, str(total), cap_str, breakdown)

    console.print(table)
    console.print(f"[dim]Usage file: {usage.path}[/dim]")
    if settings.config_sources:
        sources_str = ", ".join(str(p) for p in settings.config_sources)
    else:
        sources_str = f"none (checked {Path.cwd() / '.env'}, {default_user_dotenv_path()})"
    console.print(f"[dim]Config files: {sources_str}[/dim]")


def _handle_add_key(console: Console, err_console: Console, provider_key: str) -> None:
    if provider_key == "auto":
        console.print("Select a provider:")
        console.print("  1) aeroapi       (FlightAware AeroAPI v4)")
        console.print("  2) aviationstack (Aviationstack)")
        choice = click.prompt(
            "Provider",
            type=click.Choice(["1", "2", "aeroapi", "aviationstack"], case_sensitive=False),
        ).lower()
        selected = {"1": "aeroapi", "2": "aviationstack"}.get(choice, choice)
    elif provider_key == "adsblol":
        console.print(
            "adsb.lol requires no API key — run `clfly <FLIGHT_CODE> --provider adsblol` directly."
        )
        return
    else:
        selected = provider_key

    env_var = PROVIDER_KEY_ENV[selected]
    target = default_user_dotenv_path()

    if target.is_file() and (read_dotenv(target).get(env_var) or "").strip() and not click.confirm(
        f"{env_var} is already set in {target}. Replace it?", default=True
    ):
        console.print("Cancelled; existing key left unchanged.")
        return

    console.print(
        f"[dim]Paste your {env_var} (input hidden while typing; press Enter when done):[/dim]"
    )
    raw_key = click.prompt(env_var, hide_input=True, show_default=False)
    cleaned = raw_key.strip()
    if not cleaned:
        err_console.print(f"[red]Error:[/red] {env_var} cannot be empty.")
        sys.exit(1)

    try:
        upsert_dotenv_key(target, env_var, cleaned)
    except ValueError as exc:
        # Avoid echoing secret values if formatting/validation rejects input.
        err_console.print(f"[red]Error:[/red] Invalid key for {env_var}: {exc}")
        sys.exit(1)
    except OSError as exc:
        err_console.print(f"[red]Error:[/red] Could not write {target}: {exc}")
        sys.exit(1)

    perm_note = " (permissions 0600)" if os.name == "posix" else ""
    console.print(f"[green]Saved[/green] {env_var} to {target}{perm_note}.")
    shadow = detect_key_override(env_var, target)
    if shadow:
        err_console.print(
            f"[yellow]Warning:[/yellow] {env_var} is also set via {shadow}, "
            f"which takes precedence over {target}."
        )
    console.print(
        f"[dim]Verify with `clfly --usage`, or test with `clfly BA177 --provider {selected}`.[/dim]"
    )


def _load_flight_from_json(path: Path) -> TrackedFlight:
    if str(path) == "-":
        raw = sys.stdin.read()
    else:
        raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    return TrackedFlight.from_dict(data)


def _output_flight(
    flight: TrackedFlight,
    console: Console,
    *,
    as_json: bool,
    ascii_mode: bool,
    units_key: str,
    no_grid: bool,
    map_width: int | None,
    map_height: int | None,
) -> None:
    if as_json:
        click.echo(json.dumps(flight.to_dict(), indent=2))
        return
    console.print(
        build_dashboard(
            flight,
            console,
            ascii_mode=ascii_mode,
            units=units_key,
            show_grid=not no_grid,
            map_width=map_width,
            map_height=map_height,
        )
    )


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("flight_code", required=False)
@click.option(
    "--provider",
    type=click.Choice(["auto", "aeroapi", "aviationstack", "adsblol"], case_sensitive=False),
    default="auto",
    show_default=True,
    help="Flight data provider (auto falls back aeroapi -> aviationstack -> adsb.lol).",
)
@click.option("-w", "--watch", is_flag=True, help="Continuously refresh flight telemetry.")
@click.option(
    "-i",
    "--interval",
    type=click.IntRange(min=5),
    default=60,
    show_default=True,
    help="Refresh interval in seconds for --watch.",
)
@click.option(
    "--refresh-track",
    is_flag=True,
    help="Refetch AeroAPI /track on every --watch tick (consumes extra credits).",
)
@click.option(
    "--no-track",
    is_flag=True,
    help="Skip AeroAPI /track fetch to conserve credits.",
)
@click.option(
    "--keep-watching",
    is_flag=True,
    help="Continue polling in --watch mode even after the flight lands.",
)
@click.option(
    "--ignore-local-quota",
    is_flag=True,
    help="Bypass local monthly request caps.",
)
@click.option("--usage", "show_usage", is_flag=True, help="Show local monthly API usage and exit.")
@click.option(
    "--add-key",
    is_flag=True,
    help="Interactively save a provider API key to the user config .env file.",
)
@click.option(
    "--from-json",
    "from_json",
    type=click.Path(exists=True, dir_okay=False, allow_dash=True, path_type=Path),
    default=None,
    help="Render a saved --json flight snapshot offline (use '-' for stdin).",
)
@click.option(
    "--demo",
    is_flag=True,
    help=f"Render offline sample flight ({', '.join(DEMO_CODES)}).",
)
@click.option("--ascii", "ascii_mode", is_flag=True, help="Use ASCII fallback instead of Braille.")
@click.option(
    "--units",
    type=click.Choice(["aviation", "metric"], case_sensitive=False),
    default="aviation",
    show_default=True,
    help="Display units.",
)
@click.option(
    "--aviationstack-https",
    is_flag=True,
    help="Use HTTPS for Aviationstack (paid plans only).",
)
@click.option("--icao", is_flag=True, help="Treat FLIGHT_CODE explicitly as ICAO.")
@click.option(
    "--no-airport-fallback",
    is_flag=True,
    help="Do not call Aviationstack /v1/airports if missing from static dataset.",
)
@click.option("--no-grid", is_flag=True, help="Hide lat/lon graticule dots on the map.")
@click.option("--map-width", type=click.IntRange(min=20), default=None, help="Override map width.")
@click.option("--map-height", type=click.IntRange(min=8), default=None, help="Override map height.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON instead of terminal UI.")
@click.version_option(__version__, prog_name="clfly")
def main(
    flight_code: str | None,
    provider: str,
    watch: bool,
    interval: int,
    refresh_track: bool,
    no_track: bool,
    keep_watching: bool,
    ignore_local_quota: bool,
    show_usage: bool,
    add_key: bool,
    from_json: Path | None,
    demo: bool,
    ascii_mode: bool,
    units: str,
    aviationstack_https: bool,
    icao: bool,
    no_airport_fallback: bool,
    no_grid: bool,
    map_width: int | None,
    map_height: int | None,
    as_json: bool,
) -> None:
    """Display a terminal map and live telemetry for a commercial flight."""
    console = Console()
    err_console = Console(stderr=True)
    settings = load_settings(aviationstack_https=True if aviationstack_https else None)
    usage = UsageTracker(settings.cache_dir / "usage.json")

    provider_key = provider.lower()
    units_key = units.lower()

    if add_key:
        if demo or from_json is not None or show_usage or watch:
            raise click.UsageError(
                "--add-key cannot be combined with --demo, --from-json, --usage, or --watch."
            )
        _handle_add_key(console, err_console, provider_key)
        return

    if show_usage:
        _print_usage(console, settings, usage)
        return

    if from_json is not None:
        if demo or watch:
            raise click.UsageError("--from-json cannot be combined with --demo or --watch.")
        try:
            flight = _load_flight_from_json(from_json)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            err_console.print(f"[red]Error:[/red] Failed to load snapshot: {exc}")
            sys.exit(1)
        _output_flight(
            flight,
            console,
            as_json=as_json,
            ascii_mode=ascii_mode,
            units_key=units_key,
            no_grid=no_grid,
            map_width=map_width,
            map_height=map_height,
        )
        return

    code = flight_code
    if not code:
        if demo:
            code = "BA177"
        else:
            raise click.UsageError(
                "Provide a FLIGHT_CODE (e.g. `clfly BA177`), pass --demo, or pass --from-json."
            )

    if demo:
        flight = build_demo_flight(code)
        _output_flight(
            flight,
            console,
            as_json=as_json,
            ascii_mode=ascii_mode,
            units_key=units_key,
            no_grid=no_grid,
            map_width=map_width,
            map_height=map_height,
        )
        return

    chain = _build_chain(
        settings,
        provider_key,
        ignore_local_quota=ignore_local_quota,
        allow_airport_fallback=not no_airport_fallback,
        usage=usage,
    )

    if watch and interval < 30 and provider_key != "adsblol" and (
        settings.aeroapi_key or settings.aviationstack_key
    ):
        err_console.print(
            f"[yellow]Warning:[/yellow] polling every {interval}s can burn monthly API quotas quickly."
        )

    def _fetch(first_tick: bool):
        want_track = (not no_track) and (first_tick or refresh_track)
        return chain.fetch_flight(code, force_icao=icao, include_track=want_track)

    try:
        flight = _fetch(first_tick=True)
    except ProviderError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        sys.exit(1)

    if as_json or not watch:
        _output_flight(
            flight,
            console,
            as_json=as_json,
            ascii_mode=ascii_mode,
            units_key=units_key,
            no_grid=no_grid,
            map_width=map_width,
            map_height=map_height,
        )
        return

    cached_track = list(flight.track)
    try:
        with Live(
            build_dashboard(
                flight,
                console,
                ascii_mode=ascii_mode,
                units=units_key,
                show_grid=not no_grid,
                map_width=map_width,
                map_height=map_height,
            ),
            console=console,
            refresh_per_second=1,
            screen=False,
        ) as live:
            while True:
                if flight.position.source == "landed" and not keep_watching:
                    break
                time.sleep(interval)
                try:
                    updated = _fetch(first_tick=False)
                except ProviderError as exc:
                    err_console.print(f"[yellow]Refresh failed:[/yellow] {exc}")
                    continue
                if updated.track:
                    cached_track = list(updated.track)
                elif cached_track and updated.provider == "aeroapi":
                    updated.track = cached_track
                flight = updated
                live.update(
                    build_dashboard(
                        flight,
                        console,
                        ascii_mode=ascii_mode,
                        units=units_key,
                        show_grid=not no_grid,
                        map_width=map_width,
                        map_height=map_height,
                    )
                )
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()

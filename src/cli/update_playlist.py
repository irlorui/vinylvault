"""CLI to check a playlist's songs and apply approved corrections."""

import argparse
import logging
import sys
from pathlib import Path

from src.backend.config import get_settings
from src.backend.spotify import get_spotify_client
from src.etl.models import ETLRunRequest
from src.etl.musicbrainz import MusicBrainz
from src.etl.playlist_update import apply, check, measure

_DATA_DIRS = {"main": Path("data/exe"), "dev": Path("data/dev")}
_UPDATES_DIR = Path("data/updates")


def _playlist_id(value: str) -> str:
    """Normalise a playlist URI, URL or ID."""
    return ETLRunRequest(playlist_uris=[value]).playlist_uris[0]


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    where = common.add_mutually_exclusive_group()
    where.add_argument(
        "--data-dir",
        type=Path,
        help="folder with vinylvault.duckdb, reported_songs.sql and playlists.csv",
    )
    where.add_argument(
        "--db", choices=_DATA_DIRS, help="main = data/exe (default), dev = data/dev"
    )

    parser = argparse.ArgumentParser(
        prog="update_playlist", description="Check and correct a playlist's songs."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    sub = commands.add_parser("check", parents=[common], help="list proposed changes")
    sub.add_argument("playlist", help="playlist URI, URL or ID")
    sub.add_argument("--limit", type=int, help="songs to look up in this run")
    sub.add_argument("--out", type=Path, help="JSON file (data/updates/<id>.json)")

    sub = commands.add_parser("apply", parents=[common], help="apply a checked file")
    sub.add_argument("json", type=Path, help="file written by check")
    sub.add_argument(
        "--copy-from",
        type=Path,
        help="folder whose corrections for this playlist are copied too",
    )

    sub = commands.add_parser("measure", parents=[common], help="test the lookups")
    sub.add_argument("count", nargs="?", type=int, default=40)
    sub.add_argument("--offset", type=int, default=0)
    sub.add_argument("--max-seconds", type=float, default=60)
    return parser


def _print_check(result: dict, out: Path) -> None:
    summary = result["summary"]
    print(f"\n{result['playlist_name']} ({result['kind']}) -> {out}")
    print(", ".join(f"{key.replace('_', ' ')}: {n}" for key, n in summary.items()))
    if result["merges"]:
        print(f"Songs that would be merged as duplicates: {len(result['merges'])}")
    if result["stopped_early"]:
        print("MusicBrainz is not answering: run check again later to continue.")


def _print_apply(report: dict) -> None:
    print("\nApplied and verified.")
    for key, values in report.items():
        if values:
            print(f"{key.replace('_', ' ')}: {len(values)}")
            if key not in ("accepted", "kept_reviewed"):
                for value in values:
                    print(f"  {value}")


def main(argv: list[str] | None = None) -> None:
    """Run one subcommand; problems end with exit code 1."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s  %(message)s")
    args = _parser().parse_args(argv)
    settings = get_settings()
    data_dir = args.data_dir or _DATA_DIRS[args.db or "main"]
    try:
        if args.command == "apply":
            report = apply(
                data_dir, args.json, get_spotify_client(), settings, args.copy_from
            )
            _print_apply(report)
            return
        mb = MusicBrainz(contact=settings.musicbrainz_contact)
        if args.command == "measure":
            measure(
                data_dir,
                get_spotify_client(),
                mb,
                settings,
                count=args.count,
                offset=args.offset,
                max_seconds=args.max_seconds,
            )
            return
        playlist_id = _playlist_id(args.playlist)
        out = args.out or _UPDATES_DIR / f"{playlist_id}.json"
        result = check(
            data_dir,
            playlist_id,
            get_spotify_client(),
            mb,
            settings,
            out,
            args.limit,
        )
        _print_check(result, out)
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

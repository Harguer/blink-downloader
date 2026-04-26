from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from .archive import DEFAULT_FULL_HISTORY, SyncSummary, sync_archive
from .auth import login
from .paths import get_app_paths
from .state import ArchiveState

LOG = logging.getLogger("blink_downloader")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Archive videos from your own Blink account."
    )
    parser.add_argument("--username", help="Blink username/email.")
    parser.add_argument("--2fa-code", dest="twofa_code", help="Optional Blink 2FA code.")
    parser.add_argument(
        "--2fa-code-stdin",
        dest="twofa_code_stdin",
        action="store_true",
        help="Read the Blink 2FA code from stdin if 2FA is required.",
    )
    parser.add_argument(
        "--refresh-rate",
        type=int,
        default=30,
        help="Blink refresh rate for the session in seconds (default: 30).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logging.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Authenticate and cache session state.")
    login_parser.set_defaults(handler=handle_login)

    cameras_parser = subparsers.add_parser("cameras", help="List available Blink cameras.")
    cameras_parser.set_defaults(handler=handle_cameras)

    sync_parser = subparsers.add_parser("sync", help="Download videos into an archive folder.")
    sync_parser.add_argument(
        "--dest",
        required=True,
        help="Destination directory for downloaded videos.",
    )
    sync_parser.add_argument(
        "--camera",
        action="append",
        default=[],
        help="Camera name to include. Repeat for multiple cameras. Default: all cameras.",
    )
    sync_parser.add_argument(
        "--since",
        help="Download clips since this timestamp. Overrides incremental sync watermark.",
    )
    sync_parser.add_argument(
        "--full-history",
        action="store_true",
        help="Ignore incremental watermark and request all available history.",
    )
    sync_parser.add_argument(
        "--page-limit",
        type=int,
        default=1000,
        help="Maximum number of Blink pages to scan (default: 1000).",
    )
    sync_parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Seconds to wait between downloads (default: 2.0).",
    )
    sync_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Redownload clips even if they already exist locally.",
    )
    sync_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be downloaded without writing files.",
    )
    sync_parser.set_defaults(handler=handle_sync)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Check that downloaded files recorded in the archive DB still exist.",
    )
    verify_parser.add_argument(
        "--dest",
        required=True,
        help="Destination directory that contains the archive files.",
    )
    verify_parser.set_defaults(handler=handle_verify)

    logout_parser = subparsers.add_parser(
        "logout",
        help="Delete the cached Blink session file from local state.",
    )
    logout_parser.set_defaults(handler=handle_logout)

    return parser


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )


def determine_since(args: argparse.Namespace, state: ArchiveState) -> str:
    if args.full_history:
        return DEFAULT_FULL_HISTORY
    if args.since:
        return args.since
    return state.incremental_since()


def print_summary(summary: SyncSummary) -> None:
    print()
    print("Sync summary")
    print(f"  discovered:       {summary.discovered}")
    print(f"  filtered out:     {summary.filtered_out}")
    print(f"  deleted/ignored:  {summary.deleted}")
    print(f"  downloaded:       {summary.downloaded}")
    print(f"  skipped existing: {summary.skipped_existing}")
    print(f"  skipped known:    {summary.skipped_known}")
    print(f"  failed:           {summary.failed}")
    if summary.hit_page_limit:
        print()
        print(
            "Reached the configured page limit. If older clips may still exist, "
            "rerun with a larger --page-limit."
        )


async def handle_login(args: argparse.Namespace) -> int:
    paths = get_app_paths()
    paths.ensure()
    client = await login(
        session_file=paths.session_file,
        username=args.username,
        password=None,
        twofa_code=args.twofa_code,
        twofa_code_stdin=args.twofa_code_stdin,
        refresh_rate=args.refresh_rate,
    )
    try:
        print(f"Session saved to {paths.session_file}")
        return 0
    finally:
        client.persist_session(paths.session_file)
        await client.close()


async def handle_cameras(args: argparse.Namespace) -> int:
    paths = get_app_paths()
    client = await login(
        session_file=paths.session_file,
        username=args.username,
        password=None,
        twofa_code=args.twofa_code,
        twofa_code_stdin=args.twofa_code_stdin,
        refresh_rate=args.refresh_rate,
    )
    try:
        if not client.blink.cameras:
            print("No cameras found.")
            return 1
        for name in sorted(client.blink.cameras.keys()):
            print(name)
        return 0
    finally:
        client.persist_session(paths.session_file)
        await client.close()


async def handle_sync(args: argparse.Namespace) -> int:
    paths = get_app_paths()
    state = ArchiveState(paths)
    client = await login(
        session_file=paths.session_file,
        username=args.username,
        password=None,
        twofa_code=args.twofa_code,
        twofa_code_stdin=args.twofa_code_stdin,
        refresh_rate=args.refresh_rate,
    )
    try:
        dest = Path(args.dest).expanduser().resolve()
        since = determine_since(args, state)
        selected_cameras = {name.strip() for name in args.camera if name and name.strip()} or None
        LOG.info("Syncing clips since %s", since)
        summary = await sync_archive(
            blink=client.blink,
            state=state,
            dest=dest,
            page_limit=args.page_limit,
            since=since,
            camera_names=selected_cameras,
            delay=args.delay,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
        )
        print_summary(summary)
        return 0 if summary.failed == 0 else 2
    finally:
        client.persist_session(paths.session_file)
        await client.close()
        state.close()


async def handle_verify(args: argparse.Namespace) -> int:
    paths = get_app_paths()
    state = ArchiveState(paths)
    try:
        dest = Path(args.dest).expanduser().resolve()
        found, missing = state.verify_files(dest)
        print(f"Found:   {found}")
        print(f"Missing: {missing}")
        return 0 if missing == 0 else 3
    finally:
        state.close()


async def handle_logout(args: argparse.Namespace) -> int:
    paths = get_app_paths()
    if paths.session_file.exists():
        paths.session_file.unlink()
        print(f"Deleted {paths.session_file}")
    else:
        print("No saved session file found.")
    return 0


async def main_async(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)
    return await args.handler(args)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    try:
        return asyncio.run(main_async(argv))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

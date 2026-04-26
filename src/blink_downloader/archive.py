from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dateutil.parser import parse as parse_datetime
from slugify import slugify

from blinkpy.api import request_videos
from blinkpy.blinkpy import Blink

from .state import ArchiveState, utc_now_iso

LOG = logging.getLogger(__name__)

DEFAULT_FULL_HISTORY = "1970-01-01 00:00:00+00:00"


@dataclass
class SyncSummary:
    discovered: int = 0
    filtered_out: int = 0
    deleted: int = 0
    downloaded: int = 0
    skipped_existing: int = 0
    skipped_known: int = 0
    failed: int = 0
    hit_page_limit: bool = False


def stable_remote_key(item: dict[str, Any]) -> str:
    media = item.get("media")
    if media:
        return str(media)
    camera_name = item.get("device_name", "unknown-camera")
    created_at = item.get("created_at", "unknown-time")
    return f"{camera_name}:{created_at}"


def clip_output_path(dest_root: Path, item: dict[str, Any]) -> Path:
    camera_name = str(item["device_name"])
    created_at = parse_datetime(str(item["created_at"]))
    timestamp = created_at.strftime("%Y%m%d_%H%M%S")
    camera_slug = slugify(camera_name) or "camera"
    remote_suffix = hashlib.sha1(stable_remote_key(item).encode("utf-8")).hexdigest()[:12]
    return (
        dest_root
        / camera_slug
        / created_at.strftime("%Y")
        / created_at.strftime("%m")
        / f"{timestamp}_{remote_suffix}.mp4"
    )


async def fetch_video_metadata(
    blink: Blink,
    *,
    since: str,
    page_limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    since_epoch = parse_datetime(since).timestamp()
    items: list[dict[str, Any]] = []
    hit_page_limit = False

    for page in range(1, page_limit + 1):
        response = await request_videos(blink, time=since_epoch, page=page)
        media = []
        if isinstance(response, dict):
            media = response.get("media") or []
        if not media:
            LOG.info("No more clips after page %s.", page)
            break
        LOG.info("Loaded page %s with %s clip records.", page, len(media))
        items.extend(media)
        if page == page_limit:
            hit_page_limit = True

    items.sort(key=lambda item: str(item.get("created_at", "")))
    return items, hit_page_limit


async def download_clip(blink: Blink, item: dict[str, Any], target: Path) -> tuple[int, str]:
    response = await blink.do_http_get(str(item["media"]))
    if response is None:
        raise RuntimeError("Blink returned no media response.")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_target = target.with_suffix(target.suffix + ".part")
    hasher = hashlib.sha256()
    size_bytes = 0
    with tmp_target.open("wb") as handle:
        async for chunk in response.content.iter_chunked(1024 * 1024):
            handle.write(chunk)
            hasher.update(chunk)
            size_bytes += len(chunk)
    tmp_target.replace(target)

    sidecar = target.with_suffix(target.suffix + ".json")
    sidecar.write_text(json.dumps(item, indent=2, sort_keys=True), encoding="utf-8")
    return size_bytes, hasher.hexdigest()


async def sync_archive(
    *,
    blink: Blink,
    state: ArchiveState,
    dest: Path,
    page_limit: int,
    since: str,
    camera_names: set[str] | None,
    delay: float,
    overwrite: bool,
    dry_run: bool,
) -> SyncSummary:
    dest.mkdir(parents=True, exist_ok=True)
    summary = SyncSummary()

    items, hit_page_limit = await fetch_video_metadata(
        blink,
        since=since,
        page_limit=page_limit,
    )
    summary.discovered = len(items)
    summary.hit_page_limit = hit_page_limit

    for item in items:
        camera_name = str(item.get("device_name", ""))
        if camera_names and camera_name not in camera_names:
            summary.filtered_out += 1
            continue

        if item.get("deleted"):
            summary.deleted += 1
            continue

        remote_key = stable_remote_key(item)
        target = clip_output_path(dest, item)

        if state.is_downloaded(remote_key) and target.exists() and not overwrite:
            summary.skipped_known += 1
            LOG.info("Already recorded in archive DB, skipping: %s", target)
            continue

        if target.exists() and not overwrite:
            summary.skipped_existing += 1
            state.record_attempt(
                remote_key=remote_key,
                camera_name=camera_name,
                created_at_utc=str(item["created_at"]),
                file_path=str(target),
                status="downloaded",
                metadata=item,
                size_bytes=target.stat().st_size,
                sha256=None,
            )
            LOG.info("File already exists, skipping: %s", target)
            continue

        if dry_run:
            LOG.info("Would download %s -> %s", camera_name, target)
            continue

        try:
            size_bytes, sha256 = await download_clip(blink, item, target)
            state.record_attempt(
                remote_key=remote_key,
                camera_name=camera_name,
                created_at_utc=str(item["created_at"]),
                file_path=str(target),
                status="downloaded",
                metadata=item,
                size_bytes=size_bytes,
                sha256=sha256,
            )
            state.set_sync_meta("last_successful_sync_utc", utc_now_iso())
            summary.downloaded += 1
            LOG.info("Downloaded %s", target)
        except Exception as exc:
            state.record_attempt(
                remote_key=remote_key,
                camera_name=camera_name,
                created_at_utc=str(item.get("created_at", "")),
                file_path=str(target),
                status="failed",
                metadata=item,
                last_error=str(exc),
            )
            summary.failed += 1
            LOG.error("Failed to download %s: %s", target, exc)

        if delay > 0:
            await asyncio.sleep(delay)

    return summary

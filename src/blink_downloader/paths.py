from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "blink-downloader"


@dataclass(frozen=True)
class AppPaths:
    config_dir: Path
    state_dir: Path
    session_file: Path
    archive_db: Path

    def ensure(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)


def get_app_paths() -> AppPaths:
    config_home = Path(
        os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
    )
    state_home = Path(
        os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")
    )
    config_dir = config_home / APP_NAME
    state_dir = state_home / APP_NAME
    return AppPaths(
        config_dir=config_dir,
        state_dir=state_dir,
        session_file=state_dir / "session.json",
        archive_db=state_dir / "archive.sqlite",
    )

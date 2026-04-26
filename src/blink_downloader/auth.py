from __future__ import annotations

import getpass
import logging
from dataclasses import dataclass
from pathlib import Path

from aiohttp import ClientSession

from blinkpy.auth import Auth, BlinkTwoFARequiredError, LoginError, TokenRefreshFailed
from blinkpy.blinkpy import Blink

from .state import build_session_payload, load_session, save_session

LOG = logging.getLogger(__name__)


@dataclass
class BlinkClient:
    blink: Blink
    session: ClientSession

    async def close(self) -> None:
        await self.session.close()

    def persist_session(self, session_file: Path) -> None:
        save_session(session_file, build_session_payload(self.blink.auth.login_attributes))


def prompt_if_missing(data: dict[str, object]) -> dict[str, object]:
    if not data.get("username"):
        data["username"] = input("Blink username/email: ").strip()
    if not data.get("password"):
        data["password"] = getpass.getpass("Blink password: ")
    return data


async def _start_blink(blink: Blink, *, twofa_code: str | None, twofa_code_stdin: bool) -> None:
    try:
        started = await blink.start()
    except BlinkTwoFARequiredError:
        if twofa_code_stdin:
            code = input().strip()
        elif twofa_code:
            code = twofa_code.strip()
        else:
            code = input("Enter the Blink 2FA code: ").strip()
        if not code:
            raise SystemExit("Blink login requires a 2FA code.")
        success = await blink.send_2fa_code(code)
        if not success:
            raise LoginError("Blink 2FA verification failed or platform setup did not complete.")
        return

    if not started or not blink.available or not blink.auth.token:
        raise LoginError("Blink platform setup failed before a valid session was established.")


async def login(
    *,
    session_file: Path,
    username: str | None,
    password: str | None,
    twofa_code: str | None,
    twofa_code_stdin: bool,
    refresh_rate: int,
) -> BlinkClient:
    login_data = load_session(session_file)
    if username:
        login_data["username"] = username
    if password:
        login_data["password"] = password

    session = ClientSession()
    blink = Blink(refresh_rate=refresh_rate, session=session)

    try:
        blink.auth = Auth(login_data=login_data, no_prompt=True, session=session)
        await _start_blink(blink, twofa_code=twofa_code, twofa_code_stdin=twofa_code_stdin)
    except (LoginError, TokenRefreshFailed):
        LOG.info("Saved session could not be refreshed. Prompting for credentials.")
        login_data = prompt_if_missing(login_data)
        blink.auth = Auth(login_data=login_data, no_prompt=True, session=session)
        try:
            await _start_blink(blink, twofa_code=twofa_code, twofa_code_stdin=twofa_code_stdin)
        except (LoginError, TokenRefreshFailed) as exc:
            await session.close()
            raise SystemExit(f"Blink login failed: {exc}") from exc

    client = BlinkClient(blink=blink, session=session)
    client.persist_session(session_file)
    LOG.info("Blink login successful.")
    return client

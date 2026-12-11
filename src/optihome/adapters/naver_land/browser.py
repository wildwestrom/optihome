"""Headless Playwright browser lifecycle and system Helium executable resolution."""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self

from optihome.adapters.naver_land.contract import (
    DESKTOP_USER_AGENT,
    FIN_API_ORIGIN_PAGE,
)
from optihome.ports import LiveListingError

_LOGGER = logging.getLogger(__name__)

BROWSER_EXECUTABLE_ENV_VAR = "OPTIHOME_BROWSER_EXECUTABLE"

_FIN_FETCH_JS = """async ([url, method, body, timeoutMs]) => {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  const opt = {
    method,
    headers: {accept: 'application/json'},
    signal: ctrl.signal,
  };
  if (body !== null) {
    opt.body = JSON.stringify(body);
    opt.headers['content-type'] = 'application/json';
  }
  try {
    const response = await fetch(url, opt);
    return {status: response.status, body: await response.text()};
  } catch (err) {
    return {status: 0, body: String(err)};
  } finally {
    clearTimeout(timer);
  }
}"""


def resolve_browser_executable() -> str:
    """Resolve a Chromium-compatible browser executable path.

    Preference order:
    1. ``OPTIHOME_BROWSER_EXECUTABLE`` environment variable (must point to an executable file).
    2. ``shutil.which("helium")`` on ``PATH``.

    Raises ``LiveListingError`` with actionable guidance if neither is available.
    """
    env_value = os.environ.get(BROWSER_EXECUTABLE_ENV_VAR, "").strip()
    if env_value:
        candidate_path = Path(env_value).expanduser()
        if candidate_path.is_file() and os.access(candidate_path, os.X_OK):
            return str(candidate_path)
        raise LiveListingError(
            f"{BROWSER_EXECUTABLE_ENV_VAR} is set to {env_value!r}, "
            "but it does not point to an executable Chromium binary."
        )

    helium_path = shutil.which("helium")
    if helium_path:
        return helium_path

    raise LiveListingError(
        "No Chromium executable found for Naver Land scraping. "
        f"Install 'helium' on PATH or set {BROWSER_EXECUTABLE_ENV_VAR} "
        "to a Chromium-compatible binary."
    )


def build_browser_launch_env(
    executable_path: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a clean subprocess environment for launching ``executable_path``.

    Nix development shells export ``LD_LIBRARY_PATH`` entries under ``/nix/store/``
    (e.g., glibc/sqlite3) for Python wheels. Inheriting those paths when spawning a
    non-Nix Chromium binary such as Guix's ``helium`` causes NSS/glibc ABI crashes
    at startup, so ``/nix/store/`` entries are stripped for non-Nix browsers.
    """
    env = dict(os.environ if environ is None else environ)
    raw_ld_path = env.get("LD_LIBRARY_PATH", "")
    if not raw_ld_path:
        return env

    try:
        resolved = str(Path(executable_path).expanduser().resolve())
    except OSError:
        resolved = executable_path
    if resolved.startswith("/nix/store/"):
        return env

    kept = [
        entry
        for entry in raw_ld_path.split(os.pathsep)
        if entry and not entry.startswith("/nix/store/")
    ]
    if kept:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(kept)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


class FinApiTransport(Protocol):
    """Transport seam for issuing ``fin.land`` JSON API calls."""

    def fetch_json(
        self,
        url: str,
        *,
        method: str = "GET",
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """Perform an HTTP request and return ``(status_code, decoded_json_or_none)``."""
        ...

    def close(self) -> None:
        """Release underlying browser/network resources cleanly."""
        ...


class FinLandBrowserSession:
    """Lazy, headless Playwright session parked on ``fin.land.naver.com/robots.txt``."""

    def __init__(
        self,
        *,
        executable_path: str | None = None,
        navigation_timeout_ms: int = 15_000,
        fetch_timeout_ms: int = 10_000,
        user_agent: str = DESKTOP_USER_AGENT,
    ) -> None:
        self._explicit_executable = executable_path
        self._navigation_timeout_ms = navigation_timeout_ms
        self._fetch_timeout_ms = fetch_timeout_ms
        self._user_agent = user_agent
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure_page(self) -> Any:
        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Resetting stale Playwright page: %s", exc)
            self.close()
        elif self._browser is not None or self._playwright is not None:
            self.close()

        executable = self._explicit_executable or resolve_browser_executable()
        try:
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            self._playwright = playwright
            launch_env: dict[str, str | float | bool] = dict(
                build_browser_launch_env(executable)
            )
            browser = playwright.chromium.launch(
                executable_path=executable,
                headless=True,
                env=launch_env,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            )
            self._browser = browser
            context = browser.new_context(
                user_agent=self._user_agent,
                locale="ko-KR",
                viewport={"width": 1280, "height": 800},
            )
            self._context = context
            page = context.new_page()
            self._page = page
            page.goto(
                FIN_API_ORIGIN_PAGE,
                wait_until="load",
                timeout=self._navigation_timeout_ms,
            )
            return page
        except LiveListingError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise LiveListingError(
                f"Failed to launch headless browser ({executable}): {exc}"
            ) from exc

    def fetch_json(
        self,
        url: str,
        *,
        method: str = "GET",
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """Issue an in-browser ``fetch`` on the ``fin.land`` origin and decode JSON."""
        payload_body = dict(body) if body is not None else None
        raw: Any = None
        last_exc: Exception | None = None
        for attempt in range(2):
            page = self._ensure_page()
            try:
                raw = page.evaluate(
                    _FIN_FETCH_JS,
                    [url, method, payload_body, self._fetch_timeout_ms],
                )
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc)
                if attempt == 0 and "Execution context was destroyed" in msg:
                    _LOGGER.debug(
                        "Retrying Naver Land browser fetch after page reload: %s",
                        exc,
                    )
                    try:
                        page.wait_for_load_state("load", timeout=self._navigation_timeout_ms)
                    except Exception:  # noqa: BLE001
                        self.close()
                    continue
                if attempt == 0 and "Target page, context or browser has been closed" in msg:
                    _LOGGER.debug(
                        "Retrying Naver Land browser fetch after closed target: %s",
                        exc,
                    )
                    self.close()
                    continue
                break

        if last_exc is not None:
            raise LiveListingError(
                f"Naver Land browser fetch failed for {url}: {last_exc}"
            ) from last_exc

        if not isinstance(raw, dict):
            return 0, None
        raw_status = raw.get("status", 0)
        status = int(raw_status) if isinstance(raw_status, int) and not isinstance(raw_status, bool) else 0
        body_text = str(raw.get("body", "") or "")
        if not body_text:
            return status, None
        try:
            return status, json.loads(body_text)
        except ValueError:
            return status, None

    def close(self) -> None:
        """Close browser and Playwright driver cleanly without leaking processes."""
        resources = (
            (self._browser, "close"),
            (self._playwright, "stop"),
        )
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        for resource, method_name in resources:
            if resource is None:
                continue
            try:
                getattr(resource, method_name)()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Ignoring Playwright teardown error (%s): %s", method_name, exc)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

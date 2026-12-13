"""Headless Playwright browser lifecycle and system Helium executable resolution."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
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
            f"{BROWSER_EXECUTABLE_ENV_VAR}이(가) {env_value!r}(으)로 설정되어 있지만, "
            "실행 가능한 Chromium 바이너리를 가리키고 있지 않습니다."
        )

    helium_path = shutil.which("helium")
    if helium_path:
        return helium_path

    raise LiveListingError(
        "네이버 부동산 매물 조회에 필요한 Chromium 실행 파일을 찾을 수 없습니다. "
        f"PATH에 'helium'을 설치하거나 {BROWSER_EXECUTABLE_ENV_VAR}에 "
        "Chromium 호환 바이너리 경로를 설정해 주세요."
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


_RECOVERABLE_CLOSED_ERRORS: tuple[str, ...] = (
    "Target page, context or browser has been closed",
    "Playwright connection closed",
)


def _is_recoverable_closed_error(message: str) -> bool:
    return any(token in message for token in _RECOVERABLE_CLOSED_ERRORS)


class FinLandBrowserSession:
    """Lazy, headless Playwright session parked on ``fin.land.naver.com/robots.txt``.

    ``playwright.sync_api`` binds its internal greenlet and event loop to the OS
    thread that starts it. Because Streamlit executes each rerun (and cache
    eviction callbacks) on different ``ScriptRunner`` threads, this session pins
    all Playwright lifecycle operations onto a single lazy dedicated worker
    thread so the browser stays warm and thread-affine across reruns.
    """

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
        self._executor_lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="optihome-playwright",
                )
            return self._executor

    def _ensure_page_on_worker(self) -> Any:
        if self._page is not None:
            try:
                is_connected = (
                    self._browser.is_connected()
                    if self._browser is not None and hasattr(self._browser, "is_connected")
                    else True
                )
                if is_connected and not self._page.is_closed():
                    return self._page
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Resetting stale Playwright page: %s", exc)
            self._close_browser_on_worker()
        elif self._browser is not None or self._playwright is not None:
            self._close_browser_on_worker()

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
            self._close_browser_on_worker()
            raise
        except Exception as exc:
            self._close_browser_on_worker()
            raise LiveListingError(
                f"헤드리스 브라우저를 실행하지 못했습니다 ({executable}): {exc}"
            ) from exc

    def _fetch_json_on_worker(
        self,
        url: str,
        method: str,
        payload_body: dict[str, Any] | None,
    ) -> tuple[int, Any]:
        raw: Any = None
        last_exc: Exception | None = None
        for attempt in range(2):
            page = self._ensure_page_on_worker()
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
                        self._close_browser_on_worker()
                    continue
                if attempt == 0 and _is_recoverable_closed_error(msg):
                    _LOGGER.debug(
                        "Retrying Naver Land browser fetch after closed target/connection: %s",
                        exc,
                    )
                    self._close_browser_on_worker()
                    continue
                break

        if last_exc is not None:
            raise LiveListingError(
                f"네이버 부동산 브라우저 요청에 실패했습니다 ({url}): {last_exc}"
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

    def fetch_json(
        self,
        url: str,
        *,
        method: str = "GET",
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """Issue an in-browser ``fetch`` on the ``fin.land`` origin and decode JSON."""
        payload_body = dict(body) if body is not None else None
        executor = self._get_executor()
        return executor.submit(
            self._fetch_json_on_worker,
            url,
            method,
            payload_body,
        ).result()

    def _close_browser_on_worker(self) -> None:
        """Close browser and Playwright driver on the owning worker thread."""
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

    def close(self) -> None:
        """Close browser, Playwright driver, and dedicated worker thread cleanly."""
        with self._executor_lock:
            executor = self._executor
            self._executor = None
        if executor is None:
            self._close_browser_on_worker()
            return
        try:
            executor.submit(self._close_browser_on_worker).result()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Ignoring Playwright worker shutdown error: %s", exc)
        finally:
            executor.shutdown(wait=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

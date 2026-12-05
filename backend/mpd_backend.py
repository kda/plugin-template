import threading
import time
from typing import Optional

from loguru import logger as log
from mpd import MPDClient


class MpdBackend:
    """
    Single-connection MPD backend that polls status and current song on one
    background thread once per second and caches the result for all actions.
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6600,
        poll_interval: float = 1.0,
        timeout: float = 5.0,
    ) -> None:
        self._config_lock = threading.Lock()
        self._host: str = host
        self._port: int = port
        self._config_version: int = 0

        self._poll_interval: float = poll_interval
        self._timeout: float = timeout

        # Serializes all socket I/O on self._client
        self._client_lock = threading.Lock()
        self._client: Optional[MPDClient] = None
        self._connected_version: int = -1

        # Protects cached snapshot reads/writes so actions never block on I/O
        self._state_lock = threading.Lock()
        self._status: Optional[dict[str, str]] = None
        self._current_song: Optional[dict[str, str]] = None

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_error_logged: Optional[str] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._wake_event.clear()
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="mpd_backend_poller",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        with self._client_lock:
            self._disconnect_locked()

    def reconfigure(self, host: str, port: int) -> None:
        """Update MPD host/port without blocking the caller (e.g. GTK thread)."""
        changed = False
        with self._config_lock:
            if host != self._host or port != self._port:
                self._host = host
                self._port = port
                self._config_version += 1
                changed = True
        if changed:
            self._wake_event.set()

    def get_state(self) -> tuple[Optional[dict[str, str]], Optional[dict[str, str]]]:
        """Return the latest cached (status, current_song) snapshot."""
        with self._state_lock:
            return (self._status, self._current_song)

    def toggle_play_pause(self) -> Optional[str]:
        """Toggle playback on MPD and immediately refresh the cached state."""
        with self._client_lock:
            try:
                self._ensure_connected_locked()
                status = self._client.status()
                current_state = status.get("state")
                if current_state == "play":
                    self._client.pause(1)
                elif current_state == "pause":
                    self._client.pause(0)
                elif current_state == "stop":
                    self._client.play()
                else:
                    return None

                new_status = self._client.status()
                new_song = self._client.currentsong()
                self._set_state(new_status, new_song)
                self._last_error_logged = None
                return new_status.get("state")
            except Exception as err:
                log.warning(f"MPD toggle_play_pause failed: {err!r}")
                self._disconnect_locked()
                return None

    def _set_state(
        self,
        status: Optional[dict[str, str]],
        current_song: Optional[dict[str, str]],
    ) -> None:
        with self._state_lock:
            self._status = status
            self._current_song = current_song

    def _disconnect_locked(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            try:
                self._client.disconnect()
            except Exception:
                pass
            self._client = None

    def _ensure_connected_locked(self) -> None:
        with self._config_lock:
            host = self._host
            port = self._port
            version = self._config_version

        if self._client is not None and self._connected_version != version:
            self._disconnect_locked()

        if self._client is None:
            client = MPDClient()
            client.timeout = self._timeout
            client.connect(host, port, timeout=self._timeout)
            self._client = client
            self._connected_version = version

    def _fetch_once(self) -> None:
        with self._client_lock:
            was_connected = self._client is not None
            try:
                self._ensure_connected_locked()
                status = self._client.status()
                current_song = self._client.currentsong()
                self._set_state(status, current_song)
                if self._last_error_logged is not None:
                    log.info("MPD connection restored")
                    self._last_error_logged = None
                return
            except Exception as err:
                self._disconnect_locked()
                if was_connected:
                    # Retry once immediately on a dropped existing connection
                    # so a brief idle timeout or server restart doesn't flash.
                    try:
                        self._ensure_connected_locked()
                        status = self._client.status()
                        current_song = self._client.currentsong()
                        self._set_state(status, current_song)
                        self._last_error_logged = None
                        return
                    except Exception as retry_err:
                        self._disconnect_locked()
                        err = retry_err

                err_msg = repr(err)
                if err_msg != self._last_error_logged:
                    log.warning(f"MPD poll failed: {err_msg}")
                    self._last_error_logged = err_msg
                self._set_state(None, None)

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            start = time.monotonic()
            self._fetch_once()
            elapsed = time.monotonic() - start
            wait_time = max(0.0, self._poll_interval - elapsed)
            if self._wake_event.wait(timeout=wait_time):
                self._wake_event.clear()

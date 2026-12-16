"""Playwright uses a separate, temporary library and its own random login."""

import base64
import json
import os
import tempfile
from pathlib import Path
from threading import Lock

import uvicorn

from studio import api, auth, hosted, keystore
from studio.crypto import KEY_BYTES, KeyUnavailableError


class _BrowserTestProvider(keystore.KeyProvider):
    """Test-only wrapping-key provider for isolated Playwright runs.

    Supports an optional test-only key file inside a temporary directory so
    cold-reopen browser tests can restart the disposable server against the
    same temporary encrypted library.
    """

    name = "test-browser"
    uses_wrapped_kek_storage = False

    def __init__(self, persist_file: Path | None = None):
        self._lock = Lock()
        self._persist_file = persist_file
        self._keys: dict[tuple[str, str], bytes] = {}
        if persist_file and persist_file.is_file():
            raw = json.loads(persist_file.read_text("utf-8"))
            for k, v in raw.items():
                lib_id, key_id = k.split(":", 1)
                self._keys[(lib_id, key_id)] = base64.b64decode(v)

    def _save(self):
        if not self._persist_file:
            return
        data = {
            f"{lib_id}:{key_id}": base64.b64encode(val).decode("ascii")
            for (lib_id, key_id), val in self._keys.items()
        }
        self._persist_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._persist_file.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(self._persist_file, 0o600)

    def get_kek(self, library_id, key_id, wrapped_kek=None):
        with self._lock:
            kek = self._keys.get((library_id, key_id))
            if kek is None:
                raise KeyUnavailableError("Browser test key not found.")
            return kek

    def create_kek(self, library_id, key_id):
        with self._lock:
            kek = os.urandom(KEY_BYTES)
            self._keys[(library_id, key_id)] = kek
            self._save()
            return kek, None

    def import_kek(self, library_id, key_id, kek):
        with self._lock:
            self._keys[(library_id, key_id)] = kek
            self._save()

    def delete_kek(self, library_id, key_id):
        with self._lock:
            self._keys.pop((library_id, key_id), None)
            self._save()


def _serve(home: Path, port: int):
    api.HOME = home
    if auth.setup_needed(api.db, api.HOME):
        code = (api.HOME / auth.SETUP_FILE).read_text().strip()
        assert (
            auth.sign_in(
                api.db,
                api.HOME,
                "browser-test",
                os.environ.pop("DOCKY_TEST_PASSWORD"),
                code,
            ).status_code
            == 200
        )
    else:
        os.environ.pop("DOCKY_TEST_PASSWORD", None)
    uvicorn.run(api.app, host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    if hosted.HOSTED:
        raise SystemExit("Browser fixtures require a disposable local library.")
    port = int(os.environ.get("DOCKY_BROWSER_PORT", "8124"))
    persist_dir = os.environ.get("DOCKY_BROWSER_PERSIST_DIR")
    key_file = os.environ.get("DOCKY_BROWSER_KEY_FILE")
    keystore.set_test_provider(
        _BrowserTestProvider(Path(key_file) if key_file else None)
    )
    if persist_dir:
        _serve(Path(persist_dir), port)
    else:
        with tempfile.TemporaryDirectory() as folder:
            _serve(Path(folder), port)

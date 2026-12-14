"""Playwright uses a separate, temporary library and its own random login."""

import os
import tempfile
from pathlib import Path
from threading import Lock

import uvicorn

from studio import api, auth, hosted, keystore
from studio.crypto import KEY_BYTES, KeyUnavailableError


class _BrowserTestProvider(keystore.KeyProvider):
    """Test-only in-memory wrapping-key provider for isolated Playwright runs."""

    name = "test-browser"
    uses_wrapped_kek_storage = False

    def __init__(self):
        self._lock = Lock()
        self._keys = {}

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
            return kek, None

    def import_kek(self, library_id, key_id, kek):
        with self._lock:
            self._keys[(library_id, key_id)] = kek

    def delete_kek(self, library_id, key_id):
        with self._lock:
            self._keys.pop((library_id, key_id), None)


if __name__ == "__main__":
    if hosted.HOSTED:
        raise SystemExit("Browser fixtures require a disposable local library.")
    keystore.set_test_provider(_BrowserTestProvider())
    with tempfile.TemporaryDirectory() as folder:
        api.HOME = Path(folder)
        auth.setup_needed(api.db, api.HOME)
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
        uvicorn.run(api.app, host="127.0.0.1", port=8124, access_log=False)

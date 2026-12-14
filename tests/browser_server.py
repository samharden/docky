"""Playwright uses a separate, temporary library and its own random login."""

import os
import tempfile
from pathlib import Path

import uvicorn

from studio import api, auth, hosted

if __name__ == "__main__":
    if hosted.HOSTED:
        raise SystemExit("Browser fixtures require a disposable local library.")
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

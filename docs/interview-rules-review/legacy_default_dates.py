"""Copy into tests/ in a disposable checkout. Uses test keys and temporary SQLite."""

import pytest
from conftest import login
from fastapi.testclient import TestClient
from test_word import rich_docx, upload

from studio import api, encrypt_cli, hosted, keystore, storage
from studio.model import DefaultRule, Spec

pytestmark = pytest.mark.skipif(hosted.HOSTED, reason="Temporary SQLite only")


@pytest.mark.parametrize("location", ["comparison", "fixed", "result"])
def test_upgrade_keeps_legacy_date_defaults_readable(tmp_path, monkeypatch, location):
    assert api.HOME == tmp_path
    assert not (tmp_path / "studio.sqlite").exists()
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as client:
        with monkeypatch.context() as init:
            init.setattr(
                storage,
                "SQLITE_SCHEMA",
                storage.SQLITE_SCHEMA.replace(storage.SQLITE_WORD_HISTORY_DDL, ""),
            )
            init.setattr(storage, "SCHEMA_VERSION", 4)
            login(client)
        assert client.get("/api/health").json()["wordRevisionHistory"] == 0
        source = rich_docx(
            "<w:p><w:r><w:t>{{ event }} and {{ follow_up }}</w:t></w:r></w:p>"
        )
        project = upload(client, source)
        pid = project["id"]
        url = "/api/projects/" + pid
        spec = Spec.model_validate(project["spec"])
        first, second = spec.questions[:2]
        first.format = "date"
        if location == "comparison":
            second.default_rules = [
                DefaultRule(
                    when=first.id, operator="equals", match="7/4/2030", value="Bring ID"
                )
            ]
        elif location == "fixed":
            first.default = "7/4/2030"
        else:
            second.format = "date"
            second.default_rules = [
                DefaultRule(when=first.id, operator="answered", value="7/4/2030")
            ]

        # Recreate revision 2 as stored by the pre-refactor save API.
        with api.db() as con:
            crypto = api.crypto_for(con)
            enc = crypto.encrypt_json_str(
                storage.ctx_revision(crypto.library_id, pid, 2, "spec"),
                spec.model_dump_json(),
            )
            con.execute(
                "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)", (pid, 2, enc)
            )
        assert client.get(url).json()["revision"] == 2
        assert client.get(url + "/pdf/source").content == source

        provider = keystore.get_provider()
        pre = encrypt_cli.upgrade_word_history_schema(
            home=tmp_path, provider=provider, dry_run=True
        )
        result = encrypt_cli.upgrade_word_history_schema(
            home=tmp_path, provider=provider, dry_run=False
        )
        opened = client.get(url)
        downloaded = client.get(url + "/pdf/source")
        print(location, pre["word_revisions_unavailable"], result["status"],
              opened.status_code, downloaded.status_code)
        assert opened.status_code == 200, opened.text
        assert opened.json()["revision"] == 2
        assert downloaded.status_code == 200 and downloaded.content == source
        assert client.get(url + "/pdf/source?revision=1").content == source
        assert pre["word_revisions_unavailable"] == 0
        assert result["counts"]["word_revisions_verified"] == 2

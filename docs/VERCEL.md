# Publish Docky from GitHub

Docky is a single-owner pilot. Start with fictional answers and trusted blank forms. The hosted library starts empty. Your computer’s projects and Jev key stay on your computer.

## Hosted owner sign-in

Docky skips [local account setup](../README.md#first-local-sign-in) on Vercel. It never creates or reads `owner-setup.code` in hosted mode. Leave your local data directory, setup code and SQLite database on your computer.

Set a unique `DOCKY_ADMIN_PASSWORD` of at least 20 characters for each independent deployment. The username defaults to `docky` unless you set `DOCKY_ADMIN_USERNAME`. **There is no default password.** Deploying a new version with the same settings preserves your sign-in credentials. To recover access, change the password in the project's environment settings and redeploy. The `./owner-reset` command is for local libraries only.

## Push the repository

If you have the repository open in GitHub Desktop, choose **Publish repository** and select the visibility you want. From the command line, create an empty GitHub repository first, then run the following in the Docky checkout, replacing OWNER and REPO.

```sh
git remote add origin https://github.com/OWNER/REPO.git
git push -u origin main
```

If you received the Git bundle, run `git clone Docky.bundle Docky` and `cd Docky` first. Use `git remote set-url origin https://github.com/OWNER/REPO.git` instead of adding a second origin. The source ZIP also works after extraction and Git initialization. Never upload a working data folder or key.

## Deploy

1. Create a dedicated Postgres database or branch. A pooled Postgres connection string with TLS is suitable. You can use [a Postgres integration in Vercel Marketplace](https://vercel.com/docs/postgres) or a provider you already use. The database role must be able to create and update tables, indexes and sequences. Use a new database for this app.
2. In [Vercel’s project importer](https://vercel.com/new), select the GitHub repository. Keep the repository root as the root directory. The [FastAPI preset](https://vercel.com/docs/frameworks/backend/fastapi), Python entry point and frontend build are configured in this repo. Use Node 24 for the build. Leave the output directory unset.
3. Add the following [server environment variables](https://vercel.com/docs/environment-variables) in the project settings. Keep production credentials out of preview deployments. For previews use a separate disposable database and password.

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Postgres URI, including the provider’s TLS options. If an integration supplies a differently named variable, copy its value here. |
| `DOCKY_ADMIN_USERNAME` | Optional. Defaults to `docky`. Use a unique owner name. |
| `DOCKY_ADMIN_PASSWORD` | A unique random password, at least 20 characters. Generate one with `openssl rand -hex 24`. |
| `DOCKY_KEY_PROVIDER` | Key provider for application-level encryption at rest: `master-key` (recommended single-owner hosted setup) or `command`. See [ENCRYPTION_OPS.md](ENCRYPTION_OPS.md). |
| `DOCKY_MASTER_KEY` | Independently generated 32-byte random secret in canonical standard Base64 (44 chars, e.g. `openssl rand -base64 32`). Generate once in a trusted password manager or offline tool, store separately from the database, and configure as a production-only [Vercel Sensitive Environment Variable](https://vercel.com/docs/environment-variables/sensitive-environment-variables). Use an independent disposable secret and database for previews. Never derive from `DOCKY_ADMIN_PASSWORD`. |
| `DOCKY_LIBRARY_ID` | Immutable 32-hex library ID output by `python -m studio.encrypt_cli init --postgres-env DATABASE_URL` (or `migrate`). |
| `DOCKY_ALLOWED_KEY_IDS` | Comma-separated approved wrapping key IDs (e.g., `v1`, or `v1,v2` during key rotation). |
| `TYPESAFE_API_KEY` | Optional. Enables opt-in Jev requests. Leave unset to use local rules only. |

4. Provision the fresh encrypted database explicitly once using `.venv/bin/python -m studio.encrypt_cli init --postgres-env DATABASE_URL` (passing the environment variable name, never the raw URI on the command line) — or migrate an existing database via `studio.encrypt_cli migrate`. Save the printed `library_id` in `DOCKY_LIBRARY_ID`, and immediately export an offline recovery package (`export-recovery`), store the recovery passphrase separately, and retain a separate encrypted database backup. Never run migrations inside a web request and never prompt for recovery material in a public form.
5. Deploy. If the integration was attached after the first build, redeploy. Open the HTTPS production URL and sign in with your configured username (default **docky**) and password. Missing, malformed, or changed `DOCKY_MASTER_KEY` or missing required settings produce a 503 response. Changing `DOCKY_MASTER_KEY` alone locks out the existing database — follow the master-secret replacement procedure in [ENCRYPTION_OPS.md](ENCRYPTION_OPS.md). See [Git deployment behavior](https://vercel.com/docs/git) before pushing subsequent changes.

## Verify access

Open **Hosted workspace** and check for **Postgres connected**. Use **Favorite fruits → Share → Create link**. Open the complete link including its fragment in a separate private browser window. Save fictional answers, reload, submit and download the copy. In the owner window check **Submissions → Review**. Confirm the owner dashboard requires the owner password in a fresh browser session. Test **Sign out** before leaving. Changing the owner credentials and redeploying invalidates old sessions on the new deployment. Restrict access to older deployments and never reconnect them to active production data. Read the [security review](../SECURITY.md).

The hosted app uses the deployment’s origin for recipient links. Recipients use the full invitation link under `/fill/` and never need your Docky owner credentials. Anyone with an active link can read its saved answers and submit once. No email is sent. If Vercel Deployment Protection requires an additional sign-in, recipients must pass that check too. Test with the intended production URL. Do not use a protected preview URL as an invitation to an unauthenticated recipient.

## Limits and storage

- Docky caps hosted source PDFs and combined packet templates at 4 MB to leave room under [Vercel function payload limits](https://vercel.com/docs/functions/limitations). Reduce large scans before upload. Hosted rendering rejects an oversized generated PDF before consuming a submission. Long-running analyses may hit function limits. Use the local app for larger forms and optional Tesseract OCR.
- Projects, PDFs, drafts and submissions live in Postgres. The server has [temporary local storage](https://vercel.com/docs/functions/runtimes). Plan database backups, retention, storage costs and restoration tests before relying on it. Removing a Vercel project does not necessarily remove its database.
- This pilot has one owner password. It lacks multiuser permissions, verified recipient identity and a formal audit trail. Review data handling and access controls before considering sensitive information. Keep regular backups and use fictional information in the pilot.
- To move an approved template, export a Docky ZIP locally and import it on the hosted site. This transfers the blank template, questions, packet boundaries and mappings. Existing submissions and invitations stay in their original database.

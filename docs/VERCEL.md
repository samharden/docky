# Publish Docky from GitHub

Docky is a single-owner pilot. Start with fictional answers and trusted blank forms. The hosted library starts empty. Your computer’s projects and Jev key stay on your computer.

**Use `main` for the encrypted pilot.** The encryption work has been merged. Review the [open recovery and rotation findings](ENCRYPTION_OPEN_ISSUES.md) before any deployment. Keep previews isolated and use only fictional data.

## Hosted owner sign-in

Docky skips [local account setup](../README.md#first-local-sign-in) on Vercel. It never creates or reads `owner-setup.code` in hosted mode. Leave your local data directory, setup code and SQLite database on your computer.

Set a unique `DOCKY_ADMIN_PASSWORD` of at least 20 characters for each independent deployment. The username defaults to `docky` unless you set `DOCKY_ADMIN_USERNAME`. **There is no default password.** Deploying a new version with the same settings preserves your sign-in credentials. To recover access, change the password in the project's environment settings and redeploy. The `./owner-reset` command is for local libraries only.

## Push the repository

1. Review `git status --short`, `git ls-files` and the history of the branch you plan to publish. Check for credentials, recovery files, private PDFs, identifying screenshots and commit email addresses. Run a history-aware secret scan before sharing. Keep maintenance files outside the checkout. Add `library.json`, `*.recovery.json`, `*-manifest.json` and `*.manifest.json` to `.gitignore` if missing. Vercel exclusions do not control Git. Avoid bulk staging.
2. Review and commit the documentation you want included. Untracked files and uncommitted edits stay local. Check the [MIT license](../LICENSE), [third-party fixture credits](../README.md#fixture-provenance) and [test workflow](../.github/workflows/test.yml).
3. Create an [empty private GitHub repository](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github). Docky already has a README, license and ignore file. For a checkout with no remote, replace OWNER and REPO below. These commands publish the local `main` branch.

   ```sh
   git remote add origin https://github.com/OWNER/REPO.git
   git push -u origin main
   ```

4. Keep `main` as the default branch. Check the **Check Docky** workflow and review the [open findings](ENCRYPTION_OPEN_ISSUES.md). Publishing source does not require a Vercel connection.

## Preview the encrypted pilot

Use a dedicated test project with no production database or secrets. The [Vercel Git integration](https://vercel.com/docs/git) can deploy the production branch as soon as you import a repository. To test a reviewed commit, defer Git integration and use a [CLI preview](https://vercel.com/docs/cli/deploy) from a reviewed source export. This keeps local libraries and untracked files out of the upload.

1. After reviewing the commit, export only its tracked files from the repository root.

   ```sh
   preview_dir="$(mktemp -d)"
   git archive main | tar -x -C "$preview_dir"
   cd "$preview_dir"
   vercel link
   ```

2. [Link](https://vercel.com/docs/cli/link) to a separate test project. Complete steps 1–5 of [hosted setup](#configure-the-hosted-project) below. Run the maintenance commands in a separate shell at the original repo root on the same revision. The export does not include your Python environment. Set values for **Preview** on the test project. A source export has no Git branch metadata, so avoid branch-specific overrides here. Keep Jev disabled.
3. Enable [Deployment Protection](https://vercel.com/docs/deployment-protection) for previews. Run `vercel deploy` without `--prod`. Check that the URL is a protected preview. Private repository visibility alone does not restrict the deployed site. Standard Protection excludes production domains.
4. Perform the access checks below. Authorize the test browser through Vercel protection before checking the recipient experience. Keep the preview private and use fictional submissions. Do not weaken protection to make a link accessible.

## Configure the hosted project

1. Create a dedicated Postgres database or branch. A pooled Postgres connection string with TLS is suitable. You can use [a Postgres integration in Vercel Marketplace](https://vercel.com/docs/postgres) or a provider you already use. The database role must be able to create and update tables, indexes and sequences. Use a new database for this app.
2. For the isolated preview, use the linked test project. For a later Git deployment after release review, select the repository in [Vercel’s project importer](https://vercel.com/new) and verify the production branch. Use the repository root, the [FastAPI preset](https://vercel.com/docs/frameworks/backend/fastapi), Node 24 and no output directory override. The Python entry point and frontend build are configured in this repo.
3. In a trusted maintenance shell with Docky's Python dependencies installed, configure `DATABASE_URL`, `DOCKY_KEY_PROVIDER=master-key` and `DOCKY_MASTER_KEY` for the new database. Keep secrets out of Git and command history. Provision once with `.venv/bin/python -m studio.encrypt_cli init --postgres-env DATABASE_URL`. Save the returned library ID and initial key ID. Never run initialization against an existing library. See the [operations guide](ENCRYPTION_OPS.md) for migration.
4. Configure the following [server environment variables](https://vercel.com/docs/environment-variables) for the intended environment. Use the same database and master secret as the matching provisioning step. Never reuse production credentials in a preview.

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Postgres URI, including the provider’s TLS options. If an integration supplies a differently named variable, copy its value here. |
| `DOCKY_ADMIN_USERNAME` | Optional. Defaults to `docky`. Use a unique owner name. |
| `DOCKY_ADMIN_PASSWORD` | A unique random password, at least 20 characters. Generate one with `openssl rand -hex 24`. |
| `DOCKY_KEY_PROVIDER` | Key provider for application-level encryption at rest: `master-key` (recommended single-owner hosted setup) or `command`. See [ENCRYPTION_OPS.md](ENCRYPTION_OPS.md). |
| `DOCKY_MASTER_KEY` | Independently generated 32-byte random secret in canonical standard Base64 (44 characters). Generate once per installation in a trusted password manager or offline tool. Store separately from the database and configure as a [Vercel Secret](https://vercel.com/docs/environment-variables/sensitive-environment-variables). Scope the production key to Production only. Use an independent disposable key and database for Preview. Never derive the key from `DOCKY_ADMIN_PASSWORD`. |
| `DOCKY_LIBRARY_ID` | Immutable 32-hex library ID output by `python -m studio.encrypt_cli init --postgres-env DATABASE_URL` (or `migrate`). |
| `DOCKY_ALLOWED_KEY_IDS` | Comma-separated approved wrapping key IDs (e.g., `v1`, or `v1,v2` during key rotation). |
| `TYPESAFE_API_KEY` | Optional. Enables opt-in Jev requests. Leave unset to use local rules only. |

5. Set `DOCKY_LIBRARY_ID` and `DOCKY_ALLOWED_KEY_IDS` in the maintenance shell too. Follow the [backup and recovery instructions](ENCRYPTION_OPS.md#4-protected-backup-and-disaster-recovery). Store the offline recovery package, its passphrase and the database backup separately. Never prompt for recovery material in a public form.
6. For a preview, return to the [preview instructions](#preview-the-encrypted-pilot). For a reviewed release, deploy and verify the URL before signing in. Redeploy after changing environment settings. Changing only `DOCKY_MASTER_KEY` will lock out an existing database. Read the [open findings](ENCRYPTION_OPEN_ISSUES.md) before attempting a key change.

## Verify access

Open **Hosted workspace** and check for **Postgres connected**. Use **Favorite fruits → Share → Create link**. Open the complete link including its fragment in a separate private browser window. Save fictional answers, reload, submit and download the copy. In the owner window check **Submissions → Review**. Confirm the owner dashboard requires the owner password in a fresh browser session. Test **Sign out** before leaving. Changing the owner credentials and redeploying invalidates old sessions on the new deployment. Restrict access to older deployments and never reconnect them to active production data. Read the [security review](../SECURITY.md).

The hosted app uses the deployment’s origin for recipient links. Recipients use the full invitation link under `/fill/` and never need your Docky owner credentials. Anyone with an active link can read its saved answers and submit once. No email is sent. If Vercel Deployment Protection requires an additional sign-in, recipients must pass that check too. Test with the intended production URL. Do not use a protected preview URL as an invitation to an unauthenticated recipient.

## Limits and storage

- Docky caps hosted source PDFs and combined packet templates at 4 MB to leave room under [Vercel function payload limits](https://vercel.com/docs/functions/limitations). Reduce large scans before upload. Hosted rendering rejects an oversized generated PDF before consuming a submission. Long-running analyses may hit function limits. Use the local app for larger forms and optional Tesseract OCR.
- Projects, PDFs, drafts and submissions live in Postgres. The server has [temporary local storage](https://vercel.com/docs/functions/runtimes). Plan database backups, retention, storage costs and restoration tests before relying on it. Removing a Vercel project does not necessarily remove its database.
- This pilot has one owner password. It lacks multiuser permissions, verified recipient identity and a formal audit trail. Review data handling and access controls before considering sensitive information. Keep regular backups and use fictional information in the pilot.
- To move an approved template, export a Docky ZIP locally and import it on the hosted site. This transfers the blank template, questions, packet boundaries and mappings. Existing submissions and invitations stay in their original database.

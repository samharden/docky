# Put Docky on Vercel

This guide takes you from nothing to a working Docky website on [Vercel](https://vercel.com), step by step. It assumes no experience with Vercel, databases or the command line. Plan on about 45 minutes.

When you finish you will have:

- A Docky website at an address like `https://your-project.vercel.app`.
- A Postgres database (from Neon, added through Vercel) where Docky stores encrypted projects and submissions.
- An owner username and password that only you know.

> **Docky is a pilot.** Use fictional answers and public blank forms only. Read the [security review](../SECURITY.md) and the [open encryption issues](ENCRYPTION_OPEN_ISSUES.md) before you consider real information. The hosted site starts empty. Projects on your computer stay on your computer.

## Before you start

You need:

1. **Docky working on your computer.** One setup step (Step 5) runs on your computer, so follow [Run Docky on your computer](../README.md#run-docky-on-your-computer) first and make sure `./start` has finished at least once.
2. **A GitHub account.** Sign up free at [github.com](https://github.com).
3. **A Vercel account.** Sign up at [vercel.com/signup](https://vercel.com/signup) and choose **Continue with GitHub**. The free Hobby plan is enough for testing. Check [Vercel's pricing](https://vercel.com/pricing) to see which plan fits your use.
4. **A password manager** (or another safe place) to store three secrets you will create: the owner password, the master key and a recovery passphrase.

You will create these values along the way. Keep this table handy and fill it in as you go:

| Value | Where it comes from | Example of what it looks like |
| --- | --- | --- |
| `DATABASE_URL` | Step 3 (added by Vercel automatically) | `postgresql://user:password@ep-example.us-east-1.aws.neon.tech/neondb?sslmode=require` |
| `DOCKY_MASTER_KEY` | Step 5, you generate it | 44 characters ending in `=` |
| `DOCKY_LIBRARY_ID` | Step 5, printed by the setup command | 32 letters and numbers |
| `DOCKY_ADMIN_PASSWORD` | Step 6, you generate it | 48 letters and numbers |

## Step 1. Put your copy of Docky on GitHub

Vercel builds your website from a GitHub repository.

- **If you already own the Docky repository on GitHub**, skip to Step 2.
- **Otherwise**, open the Docky repository page on GitHub and select **Fork** (top right), then **Create fork**. This puts a copy in your own GitHub account.

## Step 2. Import the repository into Vercel

1. Go to [vercel.com/new](https://vercel.com/new).
2. Under **Import Git Repository**, find your Docky repository and select **Import**. If you do not see it, select **Adjust GitHub App Permissions** and give Vercel access to that repository.
3. On the **Configure Project** screen:
   - **Framework Preset** should say **FastAPI**. Docky's `vercel.json` file sets this for you.
   - Leave **Root Directory** as `./`.
   - Leave **Build and Output Settings** alone. Docky's `vercel.json` already sets the build command.
   - Do **not** add environment variables yet.
4. Select **Deploy** and wait for the build to finish (a few minutes).

The site is not usable yet. If you open it now, you will see an error such as "Configure the hosted database and owner credentials." That is expected. The next steps fix it.

**Check the Node.js version:** in your Vercel project, open **Settings → Build and Deployment** (sometimes called **General**), find **Node.js Version**, and make sure it is **24.x**. Save if you changed it.

## Step 3. Add a Postgres database

1. In your Vercel project, open the **Storage** tab.
2. Select **Create Database** (or **Connect Database**), choose **Neon** (serverless Postgres), and select **Continue**.
3. Pick a region close to you (for example **Washington, D.C., USA (iad1)** in the US) and the free plan, then select **Create**. If Neon asks you to create an account, follow its prompts.
4. On **Connect a Project**, choose your Docky project. Leave **Production** checked. **Uncheck Preview and Development**, so test builds never touch your real database. Select **Connect**.

Vercel now adds a `DATABASE_URL` setting to your project automatically. Docky reads that exact name, so you do not need to rename anything.

5. **Copy the connection string** so you can use it in Step 5. On the database's page in the **Storage** tab, look for the connection details (a **.env.local** tab or a **Show secret** button). Copy the value of `DATABASE_URL`. It starts with `postgresql://`. If you cannot find it there, choose **Open in Neon** and use **Connect** on the Neon dashboard.

Treat this string like a password. It gives full access to your database.

## Step 4. Create a master key

Docky encrypts documents and answers before saving them in the database. The master key unlocks them.

On your computer, open Terminal and run:

```sh
openssl rand -base64 32
```

It prints 44 characters, for example `q3Jx...k8=`. **Save it in your password manager now, labeled "Docky master key".**

> **Never lose or change this key.** If the master key is lost or changed, everything already stored in the database becomes unreadable. Use a different key for every Docky installation, and never reuse your owner password as the key.

## Step 5. Prepare the database for encryption (on your computer)

This one-time command creates Docky's encryption setup inside the new database. Run it from the `docky` folder on your computer.

1. Open Terminal and go to the `docky` folder:

   ```sh
   cd docky
   ```

2. Enter the two secrets. These commands ask you to paste each value and **show nothing as you paste**, which keeps the secrets out of your Terminal history. Paste, then press **Return**.

   ```sh
   printf 'Paste DATABASE_URL, then press Return: '; read -rs DATABASE_URL; export DATABASE_URL; echo
   printf 'Paste DOCKY_MASTER_KEY, then press Return: '; read -rs DOCKY_MASTER_KEY; export DOCKY_MASTER_KEY; echo
   export DOCKY_KEY_PROVIDER=master-key
   ```

3. Run the setup command:

   ```sh
   .venv/bin/python -m studio.encrypt_cli init --postgres-env DATABASE_URL
   ```

   When it works, it prints something like this:

   ```json
   {
     "active_key_id": "v1",
     "allowed_key_ids": ["v1"],
     "backend": "postgres",
     "library_id": "1ce74b9525f0436ab8ca9c6a49777d90",
     "provider": "master-key",
     "status": "initialized"
   }
   ```

   **Copy the `library_id` value** (without the quotes) and save it next to your master key. Run `init` only once per database. If you run it again, it refuses with "Destination Postgres database is not empty", which protects your data.

4. **Make a recovery file.** It lets you get your data back if the Vercel settings are ever lost. In the same Terminal window, replacing the example ID with your own:

   ```sh
   export DOCKY_LIBRARY_ID=1ce74b9525f0436ab8ca9c6a49777d90
   export DOCKY_ALLOWED_KEY_IDS=v1
   .venv/bin/python -m studio.encrypt_cli export-recovery --postgres-env DATABASE_URL --output ~/docky-vercel-recovery.json
   ```

   Type a new recovery passphrase twice when asked. Store the recovery file and the passphrase **in different places**. The [encryption guide](ENCRYPTION_OPS.md#4-protected-backup-and-disaster-recovery) covers backups and restoring.

5. Close this Terminal window so the secrets are cleared from memory.

## Step 6. Add Docky's settings to Vercel

1. Create the owner password. In Terminal, run:

   ```sh
   openssl rand -hex 24
   ```

   Save the result in your password manager as "Docky owner password". It must be at least 20 characters; this one is 48.

2. In your Vercel project, open **Settings → Environment Variables**.
3. Add each setting below. For each one: type the **Key**, paste the **Value**, set **Environments** to **Production** only, turn on **Sensitive** where the table says so, and select **Save**.

| Key | Value | Sensitive? |
| --- | --- | --- |
| `DOCKY_ADMIN_PASSWORD` | The owner password from step 1 above | Yes |
| `DOCKY_ADMIN_USERNAME` | The username you want to sign in with. Optional; if you skip it, the username is `docky`. | No |
| `DOCKY_KEY_PROVIDER` | `master-key` | No |
| `DOCKY_MASTER_KEY` | The master key from Step 4 | Yes |
| `DOCKY_LIBRARY_ID` | The `library_id` from Step 5 | No |
| `DOCKY_ALLOWED_KEY_IDS` | `v1` | No |
| `TYPESAFE_API_KEY` | Optional. Your [TypeSafe API key](https://console.typesafe.ai/keys), only if you want the optional Jev AI features. Leave it out otherwise. | Yes |

`DATABASE_URL` is already in the list from Step 3. Do not add it again.

## Step 7. Redeploy

Vercel only picks up new settings when it builds again.

1. Open the **Deployments** tab.
2. On the most recent deployment, select the **⋯** menu, then **Redeploy**, then confirm.
3. Wait until the status says **Ready**.

## Step 8. Sign in and test

1. Open your site. Its address is shown on the project's **Overview** page under **Domains** (for example `https://your-project.vercel.app`).
2. Sign in with your username (`docky` unless you set `DOCKY_ADMIN_USERNAME`) and the owner password.
3. Select **Hosted workspace** in the top bar. It should say **Postgres connected**.
4. Open **Favorite fruits → Share** and create a link. Copy the **whole** link.
5. Open a private browser window (in Chrome, **File → New Incognito Window**) and paste the link. Fill in fictional answers, select **Save progress**, reload the page to confirm your answers come back, then submit and download the copy.
6. Back in your normal window, open **Submissions → Review** to see the submission.
7. Select **Sign out** in the top bar and confirm that the site asks for the password again.

Your Docky website is ready. Share invitation links from your **production** address (the one under **Domains**). Recipients never need your owner password.

## Day-to-day use

- **Updating Docky.** Every time new code reaches the repository's main branch, Vercel builds and publishes it automatically. Your data and settings stay in place.
- **Moving templates from your computer.** In local Docky, open the interview's **Export** step and download the **Docky ZIP**. On the hosted site, import that ZIP from **My projects**. This copies the blank template, questions and mappings. Submissions and links stay where they were created.
- **Changing the owner password.** Edit `DOCKY_ADMIN_PASSWORD` in **Settings → Environment Variables**, then redeploy. Old sign-ins stop working.
- **Backups.** Neon keeps some history, but plan your own backups and test restoring one before relying on Docky. Deleting a Vercel project does not necessarily delete its database.

## Limits on Vercel

- Uploads are limited to **4 MB per file** to stay under [Vercel's function limits](https://vercel.com/docs/functions/limitations). Shrink large scans before uploading, or use Docky on your computer for larger forms.
- Text recognition on scans (Tesseract) is not available on Vercel. You can still place fields by hand or use the optional Jev features.
- Very long operations can hit Vercel's time limits.
- Docky has one owner password. There are no per-user permissions, no verified recipient identity and no formal audit trail. No email is sent; you copy each invitation link yourself.
- Anyone who has an active invitation link can read its saved answers and submit once.

## Troubleshooting

| What you see | What it means and how to fix it |
| --- | --- |
| "Configure the hosted database and owner credentials." | `DATABASE_URL` or `DOCKY_ADMIN_PASSWORD` is missing, or the password is shorter than 20 characters. Check Step 6, then redeploy (Step 7). |
| "Configure DOCKY_KEY_PROVIDER=master-key with DOCKY_MASTER_KEY…" | `DOCKY_KEY_PROVIDER` or `DOCKY_MASTER_KEY` is missing. Add it, then redeploy. |
| "Configure DOCKY_LIBRARY_ID and DOCKY_ALLOWED_KEY_IDS for this hosted library." | Add `DOCKY_LIBRARY_ID` (from Step 5) and `DOCKY_ALLOWED_KEY_IDS` = `v1`, then redeploy. |
| "Library key check failed" or "Database library ID does not match" | The master key or library ID in Vercel is not the one used in Step 5. Copy the exact values from your password manager, then redeploy. Do not run `init` again on the same database. |
| "Encrypted library is not initialized." | Step 5 was skipped or ran against a different database. Make sure the `DATABASE_URL` you pasted in Step 5 is the same one shown in Vercel. |
| Sign-in says the username or password is wrong | The username is `docky` unless you set `DOCKY_ADMIN_USERNAME`. Paste the password from your password manager. After any change in Vercel, redeploy. |
| The build fails | Open the failed deployment and read the **Build Logs**. Make sure **Node.js Version** is 24.x (Step 2). |
| A recipient sees a Vercel sign-in page | They opened a preview address. Send links from the production address under **Domains**. Vercel's standard Deployment Protection covers previews, not production. |
| A preview deployment shows errors | Expected. Step 3 connected the database to Production only, so preview builds have no database. |

## Advanced: test a specific commit in an isolated preview

Use this when you want to try a reviewed version of the code against a separate, disposable database before publishing it to production. It needs the [Vercel command-line tool](https://vercel.com/docs/cli) (`npm i -g vercel`).

1. Create a separate Vercel test project with its own Neon database and its own master key. Never reuse production credentials in a preview.
2. Export only the files tracked by Git, so local data and untracked files are never uploaded:

   ```sh
   preview_dir="$(mktemp -d)"
   git archive main | tar -x -C "$preview_dir"
   cd "$preview_dir"
   vercel link
   ```

3. [Link](https://vercel.com/docs/cli/link) to the test project. Complete Steps 3 to 6 above for that project, setting each value for **Preview**. Run the Step 5 commands from your normal `docky` folder, because the export has no Python environment. Leave `TYPESAFE_API_KEY` unset.
4. Turn on [Deployment Protection](https://vercel.com/docs/deployment-protection) for previews. Run `vercel deploy` (without `--prod`) and check that the address is a protected preview.
5. Run the checks in Step 8. Keep the preview private, use fictional submissions, and never weaken protection to make a link reachable.

## Before you publish your own copy of the code

If you change Docky and push your own repository, check what you are publishing first:

- Review `git status --short` and the files you are adding. Never commit `.env` files, `.local/`, recovery files (`*.recovery.json`), `library.json`, private PDFs or screenshots with personal details. Docky's `.gitignore` already excludes the common ones.
- Run a secret scanner over the history before making a repository public.
- Check the [MIT license](../LICENSE), the [fixture credits](../README.md#fixture-provenance) and the [test workflow](../.github/workflows/test.yml).

# Docky

Docky turns blank court forms and document templates into guided question-and-answer interviews. You upload a blank PDF, a scanned form, a photo of a form or a Word document. Docky works out where the answers go, asks the questions in plain language, fills in the document for you and checks the result. You can then send a single-use link so someone else can answer the questions from their own phone or computer, and review what they submitted.

Docky runs on your own computer (storing everything in a local, encrypted SQLite database) or as a website on [Vercel](https://vercel.com) (storing everything in an encrypted Postgres database). No Docker is needed. An AI key is optional.

![Docky project library](docs/library.png)

> **Docky is a pilot.** Use public blank forms and fictional answers only. It has one owner account, no verified recipient identity and no formal audit trail. Approving a template in Docky does not make it legally accurate or ready to file. Read the [security review](SECURITY.md) before you consider real client information.

**Contents:** [What Docky can do](#what-docky-can-do) · [Choose how to run it](#choose-how-to-run-it) · [Run Docky on your computer](#run-docky-on-your-computer) · [Sign in for the first time](#sign-in-for-the-first-time) · [Take a five-minute tour](#take-a-five-minute-tour) · [Put Docky on Vercel](#put-docky-on-vercel) · [Troubleshooting](#troubleshooting) · [More documentation](#more-documentation)

## What Docky can do

Each feature below links to its full instructions in the [user guide](docs/USER_GUIDE.md).

**Build interviews from documents**

- **Fillable PDFs.** Upload a PDF that already has form fields. Docky finds every field, groups repeated fields into one question and flags anything it is unsure about. ([details](docs/USER_GUIDE.md#projects-pdfs-and-interviews))
- **Flat PDFs, scans and photos.** Upload a PDF with no form fields, or a JPG or PNG photo. Docky finds writing lines and checkboxes (using built-in text recognition), lets you adjust them by dragging, and creates a fillable copy. ([details](docs/USER_GUIDE.md#flat-forms-photos-and-scanned-pdfs))
- **Word templates.** Write or upload a `.docx` file in a built-in word processor, insert fields such as `{{ full_name }}`, and turn it into an interview. ([details](docs/USER_GUIDE.md#word-templates) · [Word editor reference](docs/WORD_EDITOR.md))
- **Quick fill.** Fill a Word template once, in the browser, without saving anything. ([details](docs/USER_GUIDE.md#quick-fill))
- **Docassemble import and export.** Import a simple docassemble PDF interview, or export an approved Docky interview as an experimental docassemble package. ([details](docs/USER_GUIDE.md#docassemble-packages))

**Shape the interview**

- **Answer types.** Text, date, email, phone, currency, number, checkbox and multiple choice, including built-in lists of US states, US counties and Florida judicial circuits.
- **Show or hide questions.** Make a question appear only when an earlier answer matches, for example only ask about children when "Do you have children?" is checked. ([details](docs/USER_GUIDE.md#branching-defaults-and-text-formatting))
- **Default answers.** Pre-fill a fixed value, today's date, or a value that depends on another answer.
- **Automatic formatting.** Turn answers into UPPERCASE, lowercase or Title Case in the finished document.
- **Packets.** Combine several PDFs into one interview so the person answers shared questions (like their name) only once. ([details](docs/USER_GUIDE.md#packet-interviews))
- **Live preview.** See the filled page update as you type. ([details](docs/USER_GUIDE.md#live-interview-preview))

**Check the result before anyone relies on it**

- **Tests.** Save sample answers with the values you expect, and rerun them whenever the interview changes. ([details](docs/USER_GUIDE.md#tests-repair-and-approval))
- **Automatic checks.** Docky reopens each generated PDF and confirms the values actually landed in the right places, and warns about text that may be cut off.
- **Revisions and approval.** Every change creates a new draft revision. A reviewer approves a specific revision, and any later edit needs a fresh approval. You can undo or restore older revisions.
- **Export and import.** Download an interview as a Docky ZIP and import it on another Docky install.

**Collect answers from other people**

- **Single-use links.** Create a link that expires after one hour to seven days. The recipient can save progress, review the filled document, submit once and download their copy. ([details](docs/USER_GUIDE.md#single-use-interview-links))
- **Submissions dashboard.** See every completed form, download it as PDF or Word, correct answers, ask for changes with a new link, or approve it. ([details](docs/USER_GUIDE.md#submissions))

**Optional AI help (Jev, by TypeSafe)**

These features need a paid [TypeSafe API key](https://console.typesafe.ai/keys) and send form labels (never answers) to TypeSafe. Everything else works without a key.

- **Smart mapping** suggests clear question wording and answer types for each field. A free, offline "local suggestions" mode also exists. ([details](docs/USER_GUIDE.md#smart-mapping))
- **Organize with Jev** finds duplicate questions and suggests show/hide rules across a whole interview or packet. ([details](docs/USER_GUIDE.md#review-an-entire-interview-with-jev))
- **Find fields with Jev** and **Locate with Jev** help find fields on a scanned page. ([details](docs/USER_GUIDE.md#flat-forms-photos-and-scanned-pdfs))

**Protect stored data**

- Owner sign-in with automatic time-out after 15 minutes of inactivity or eight hours in total.
- Documents and answers are encrypted inside the database (AES-256-GCM). See the [encryption guide](docs/ENCRYPTION_OPS.md).

## Choose how to run it

| | On your computer | On Vercel |
| --- | --- | --- |
| Best for | Trying Docky, building and testing templates | Sending links to people outside your computer |
| Cost | Free | Vercel and a Postgres database (both have free tiers; check their current pricing) |
| Data lives in | A folder on your computer | A Postgres database in the cloud |
| Sign-in | A username and password you create on first launch | A username and password you set in Vercel |
| Upload limit | 12 MB per PDF, 8 MB per Word file | 4 MB per file |
| Scanned-form text recognition | Yes, if you install Tesseract | No |
| Internet links for recipients | Optional, through a temporary Cloudflare tunnel | Yes, built in |
| Setup difficulty | About 15 minutes | About 45 minutes |

Most people should start on their computer, learn how Docky works, then move finished templates to Vercel by exporting a Docky ZIP and importing it there.

## Run Docky on your computer

These steps are written for a **Mac**. On Windows, first follow [Windows and Linux](#windows-and-linux) below, then come back here.

You will type commands into the **Terminal** app. To open it, press **Command–Space**, type `Terminal`, and press **Return**. Type or paste each command, then press **Return**.

### Step 1. Install the tools Docky needs

You need three free tools. You only do this once.

1. **Git**, which downloads the code. In Terminal, run:

   ```sh
   git --version
   ```

   If you see a version number, Git is installed. If a window asks you to install the "command line developer tools", choose **Install** and wait for it to finish.

2. **Node.js**, which builds Docky's screens. Go to [nodejs.org](https://nodejs.org), download the installer marked **LTS** (version 24 or newer), open it and follow the prompts.

3. **uv**, which installs the correct version of Python and Docky's Python packages for you. In Terminal, run:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   When it finishes, **close Terminal and open it again** so it can find the new tool.

Check that everything worked. Each command should print a version number:

```sh
git --version
node --version
uv --version
```

**Optional extras** (you can skip these and add them later):

- [Homebrew](https://brew.sh) makes the next two easy to install.
- `brew install tesseract` lets Docky read text on scanned forms and photos.
- `brew install cloudflared` lets you send a temporary internet link to someone on another computer.

### Step 2. Download Docky

In Terminal, run these two commands. The first copies Docky into a folder called `docky` in your home folder. The second moves you into that folder.

```sh
git clone https://github.com/samharden/docky.git
cd docky
```

If you downloaded Docky as a ZIP from GitHub instead, unzip it, then type `cd ` (with a space) in Terminal, drag the unzipped folder onto the Terminal window, and press **Return**.

### Step 3. Start Docky

From the `docky` folder, run:

```sh
./start
```

The first time, this takes a few minutes. It downloads Python and the other pieces Docky needs, then builds the screens. You may see yellow or boxed **warnings** about `"use client"` scroll past. They are harmless.

Docky is ready when you see:

```
Uvicorn running on http://127.0.0.1:8123 (Press CTRL+C to quit)
```

**Leave this Terminal window open** while you use Docky. Closing it stops Docky.

### Step 4. Open Docky in your browser

Go to **[http://127.0.0.1:8123](http://127.0.0.1:8123)**. You will see **Set up your login**. Continue with [Sign in for the first time](#sign-in-for-the-first-time).

### Stopping and starting again

- **To stop Docky**, click the Terminal window and press **Control–C**.
- **To start it again later**, open Terminal and run:

  ```sh
  cd docky
  ./start
  ```

  Later starts are much faster. Your projects, sign-in and settings are kept.
- **To update Docky** to the newest version, stop it, then run `git pull` in the `docky` folder, then `./start`.

Your data is stored in the hidden `.local` folder inside `docky`. To keep it somewhere else, start Docky with `DOCKY_HOME=/path/to/folder ./start`. To use a different port, start it with `PORT=8200 ./start` and open `http://127.0.0.1:8200`.

### Windows and Linux

Docky's `./start` script needs macOS or Linux.

- **Windows:** install the Windows Subsystem for Linux by following [Microsoft's WSL guide](https://learn.microsoft.com/windows/wsl/install), which gives you an Ubuntu terminal. Do everything in that Ubuntu terminal. Install Node.js 24 or newer inside Ubuntu (for example with [nvm](https://github.com/nvm-sh/nvm)), plus `uv` and `git` as above. Then follow the Linux steps below.
- **Linux (and WSL):** on a Mac, Docky stores its encryption key in the macOS Keychain automatically. Linux has no Keychain, so you must give Docky a key yourself, or it stops with "No local key provider configured for this platform." The simplest option is a master key:

  1. Create a key once and **save it in your password manager**. If you lose it, you lose access to everything stored in Docky.

     ```sh
     openssl rand -base64 32
     ```

  2. Every time you start Docky, set the key first, replacing the example value with your own:

     ```sh
     export DOCKY_KEY_PROVIDER=master-key
     export DOCKY_MASTER_KEY='paste-your-44-character-key-here'
     ./start
     ```

  The [encryption guide](docs/ENCRYPTION_OPS.md#local-non-macos-linux--posix) also describes a more secure option that uses an external secret manager. On Linux, install Tesseract with `sudo apt install tesseract-ocr`.

## Sign in for the first time

**On your computer**, Docky creates a random one-time setup code the first time you open it. The code is never in the GitHub repository.

1. With Docky open on **Set up your login**, find the file `owner-setup.code`. It is in the hidden `.local` folder inside `docky` (or directly in your `DOCKY_HOME` folder if you set one). The easiest way to see it is to run this in a **new** Terminal window:

   ```sh
   cat ~/docky/.local/owner-setup.code
   ```

   On a Mac you can also open the `docky` folder in Finder and press **Command–Shift–Period** to show hidden folders.
2. Paste the code into Docky. Choose a username and a password (a passphrase of 15 to 256 characters that differs from your username works well), then select **Create account**. Docky deletes the setup code file. From now on, sign in with your username and password.
3. **Make a recovery file now.** Your data is encrypted, and the key lives in your Mac's Keychain. If the Keychain entry is ever lost, this recovery file is the only way back in. Stop Docky (Control–C), then in the `docky` folder run:

   ```sh
   .venv/bin/python -m studio.encrypt_cli export-recovery --home .local --output ~/docky-recovery.json
   ```

   Type a recovery passphrase twice when asked. Store the recovery file and its passphrase **in different places**, for example the file on a USB drive and the passphrase in your password manager. Make a new recovery file after any key rotation. The [encryption guide](docs/ENCRYPTION_OPS.md) explains backups and restoring.

**On Vercel**, there is no setup code. You sign in with the username and password you set in Vercel's settings. See [Put Docky on Vercel](#put-docky-on-vercel).

**What happens in common situations:**

| Situation | What to expect |
| --- | --- |
| You refresh or restart before creating the account | Docky reuses the same setup code while the file exists. If the file is gone, reopen Docky to create a new one. |
| You update Docky and keep the same data folder | Your login and projects stay in place. |
| You copy Docky into a new folder with no `.local` data | It starts as a brand-new empty library with its own setup code. |
| You forgot your password (on your computer) | Stop Docky and run `./owner-reset` in the `docky` folder (with the same `DOCKY_HOME`, if you set one). It asks for a new username and password, then signs out every old session. Start Docky again and sign in. Your projects are kept. |
| You forgot your password (on Vercel) | Change `DOCKY_ADMIN_PASSWORD` in Vercel's settings and redeploy. |

Sign out from the top bar when you finish. Never give a recipient your owner password or setup code. Recipients only need the invitation link.

## Take a five-minute tour

Docky includes blank example forms so you can try everything with fictional data.

1. On the **My projects** page, choose **Favorite fruits**. This opens a small four-question interview.
2. Open **Map fields** to see how each question connects to the PDF. Select a question to see where it lands on the page.
3. Open **Interview**, answer the questions with made-up answers, and watch the page preview on the left update. Choose **Review answers**, then generate and download the PDF.
4. Choose **Share**, then **Local test → Create test link → Test in new tab**. Fill in the form as if you were the recipient, enter a name and select **Submit form**.
5. Go back to **My projects** and open **Submissions**. Your test submission is there. Choose **Review** to see it.
6. Try **Florida Family Law Form 12.915** and its **Tests** tab to see how Docky catches and repairs a broken mapping. The [user guide](docs/USER_GUIDE.md#tests-repair-and-approval) walks through it step by step.
7. Try **Scanned visitor form** to see how Docky finds fields on a scan, or **Word templates → Appointment letter example** to try the Word editor.

## Put Docky on Vercel

Follow the step-by-step **[Vercel deployment guide](docs/VERCEL.md)**. In short, you will:

1. Put your copy of the code on GitHub.
2. Import it into Vercel.
3. Add a free Neon Postgres database from Vercel's **Storage** tab.
4. Run one setup command on your computer that prepares the database for encryption.
5. Add seven settings (environment variables) in Vercel and redeploy.
6. Sign in and send yourself a test link.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `command not found: uv` (or `node`, `git`) | Close and reopen Terminal. If it still fails, repeat [Step 1](#step-1-install-the-tools-docky-needs). |
| `permission denied: ./start` | Run `chmod +x start owner-reset` in the `docky` folder, then try again. |
| `address already in use` | Docky (or another program) is already using port 8123. Close the other Terminal window running Docky, or start with `PORT=8200 ./start`. |
| "No local key provider configured for this platform" | You are on Linux or WSL. Follow [Windows and Linux](#windows-and-linux). |
| Docky asks you to restart or run `upgrade-schema` before saving a Word document | Stop Docky and run `./start` again so the screens and server match. For older encrypted libraries, see the [encryption guide](docs/ENCRYPTION_OPS.md). |
| "Find fields on page" finds nothing on a scan | Install Tesseract (see [Step 1](#step-1-install-the-tools-docky-needs)), restart Docky, and use a straight, well-lit scan. You can always add fields by hand. |
| You want a full system check | With Docky set up, run `.venv/bin/python -m studio.doctor`. |
| Vercel problems | See [Troubleshooting in the Vercel guide](docs/VERCEL.md#troubleshooting). |

## More documentation

- [User guide](docs/USER_GUIDE.md): every feature in detail.
- [Word editor and field rules](docs/WORD_EDITOR.md)
- [Vercel deployment guide](docs/VERCEL.md)
- [Encryption, backups and recovery](docs/ENCRYPTION_OPS.md) and [open encryption issues](docs/ENCRYPTION_OPEN_ISSUES.md)
- [Security review](SECURITY.md)
- [Developing and testing Docky](docs/DEVELOPMENT.md)

## Acknowledgments

OpenAI Codex, Google Gemini and Anthropic Claude Code assisted with implementation, testing and documentation.

## License

Docky's original code and documentation are available under the [MIT license](LICENSE). Third-party forms and dependencies keep their own terms. The fictional visitor examples are Docky fixtures.

## Fixture provenance

- [Florida Courts 12.915](https://flcourts-media.flcourts.gov/content/download/685859/file_pdf/915.pdf), 08/23 research copy. SHA-256 `3aa758df4959b85af544747d6511cb736c98dbc435903d062aa1505339862a93`. Page counts 0, 0, 17, 26. A changed hash gets generic intake.
- [Official Favorite Fruits](https://github.com/jhpyle/docassemble/blob/1313b8db4cb899a096768e7e9e36348fa91097be/docassemble_demo/docassemble/demo/data/templates/Official_Favorite_Fruits.pdf) from docassemble.demo under its [MIT license](fixtures/fruits-LICENSE.txt).
- [US counties dataset](studio/data/us_counties.json) derived from the public-domain [2020 US Census Bureau national county FIPS codes](https://www2.census.gov/geo/docs/reference/codes2020/national_county2020.txt).

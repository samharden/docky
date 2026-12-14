# Docky encryption assignment

Work in this repository on the existing `gemini/encryption` branch. Confirm the branch with `git branch --show-current` and check `git status --short` before editing. Leave other people's changes intact. Keep all work on this branch for review. Do not create another checkout, switch branches, merge, push, deploy or publish.

Read [the implementation brief](docs/ENCRYPTION.md) and [the security review](SECURITY.md). Implement the brief in reviewable phases with tests. Start by mapping the sensitive storage paths in both database backends.

## Protect the owner's library

Git branches share ignored files and the same working directory. Limit source inspection to tracked project files and your own changes. Never open, index, copy, modify or send the contents of `.local/`, `.cache/`, `outputs/`, `.env*`, database files, credentials, setup codes, personal keychain items or private documents. Use the blank files in `fixtures/` and fictional test data only. Do not dump environment variables or read credentials from the machine.

Run all checks with an isolated temporary data directory and dedicated test keys as described in section 7 of the brief. Do not launch the regular studio, run `./owner-reset`, contact the live instance on port 8123, perform a real migration or use any production services. Report unverified integrations and remaining risks. Stop for review before applying anything to actual data.

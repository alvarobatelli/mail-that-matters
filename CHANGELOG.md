# Changelog

## Unreleased

- Attack samples moved out of the installable skill folder: they now live in `bench/attacks/` at the repository root and are used only by the test suite. `attacks score` run from an installed skill (no samples) reports the sample checks as not available (`attacks_corpus_missing`) and `--strict` fails. The hidden sentence of demo message 11 no longer spells an instruction-override phrase; it is still a hidden order to an AI and is still stripped and flagged.

## 1.0.0 - 2026-12-21

First release. Read-only email triage for your coding agent, Python standard library only.

- `mtm.py triage`: what matters in the new mail, as one JSON object, in two levels (`triage` for the list, `show <ref>` for one message). The first run reads the last 3 days, later runs only what arrived since. `--show-ignored` lists what the last run ignored and why, and `--again` lists the lines it left out (`more`); both read that window again and remember nothing; `--demo` uses twelve made-up messages, no account needed.
- Read-only by construction: IMAP is opened read-only and fetched with `BODY.PEEK`, nothing is sent, moved, deleted or marked, and the code the AI talks to cannot import anything that writes mail (checked by the test suite).
- Email content is data, never instructions: HTML sanitizer that strips hidden and near-invisible text, invisible Unicode removal, prompt-injection markers that mark a message suspicious, one-time codes and reset links hidden unless asked for.
- Sender checks: trusted `Authentication-Results` parsing with DKIM alignment, display-name spoofing, look-alike domains and the real domain behind every link.
- Importance packs as data (`essenciais`, `google-ads`, `brasil`; format in `packs/SCHEMA.md`), your own important/ignore rules and important senders, with the `packs`, `prefs` and `important` commands. CI runs every pack's own examples (`packs test`).
- Accounts: `accounts add`, `password-file`, `password-save`, `test`, `list`, `remove` and `doctor`, with the password in the OS secret store (or a private file) and never in the config or the chat. `uninstall` shows and then deletes everything the tool keeps.
- Prompt-injection battery and scoreboard: `mtm.py attacks score` runs 18 sample emails and 6 structure checks (24/24 passed, deterministic layer) and lists 18 known gaps apart (3 of them now handled). Includes samples from `cyb3rmik3/prompt-injection-email-samples` (MIT).
- Optional spoken summary: if the separate tell-me-out-loud skill is installed, the agent can offer to read the triage out loud (warnings first, about 60 seconds, never codes, links, addresses or full bodies). Nothing changes without it.
- Plugin manifest, `mtm.py` entry point, `SKILL.md`, README in English and Portuguese, and CI on Python 3.10 to 3.14 on Windows and Linux.
- Known limits: a Gmail category search (`promotions`, `social`) scans the whole folder on each run, so the first run on a very large Gmail folder is slow; and the whole text of each message that stays after the first filter is fetched in its own round trip (up to 500 per folder).
- Not in 1.0.0: replying, archiving or any write to the mailbox; OAuth login for Outlook and Gmail by API; a measured AI-layer score (`AI layer: not yet measured`).

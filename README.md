# All your inboxes. One question. Zero subscriptions.

![mail-that-matters: your coding agent reads the inbox. You read only what matters.](docs/banner.jpg)

Ask your AI agent "what matters today?". It checks every account you connect, Gmail or any IMAP mailbox, and brings back only the emails that need you. Free, open source, read-only.

Zero dependencies: Python standard library only.

<a href="https://www.claudeai.directory/launches/mail-that-matters" target="_blank" rel="noopener"><img src="https://www.claudeai.directory/badge/mail-that-matters" alt="mail-that-matters - Listed on Claude AI Directory" width="220" height="54" /></a>

Here is the kind of answer you get (an example with made-up mail):

```
1. Bluebird Utilities (billing@example.com): "Payment failed for your June invoice".
   Your card was declined. Service stops on the 30th.
2. Pat Lee (pat@example.org) is waiting for your reply: "Can you send the signed form today?"
   A person asking you for something, with a deadline.
⚠ possible scam: "Your mailbox is full" from support@examp1e.com. The address imitates a real one.
3 ignored: 2 newsletters, 1 promotion.
```

On a real prospecting inbox: 18 new emails read in 10 seconds; 12 needed attention, 5 were automatic replies.

Too much mail, and the one bill, the one answer from a person, the one "your account is suspended" is buried in it. With mail-that-matters your agent reads the new mail, puts the important items first with one line on why each matters, and warns you about likely scams. Everything else is counted and set aside, and you can ask to see it.

## Why it's different

- **Every inbox, no cap.** Work, personal, a side project, the old Gmail you still check. Accounts are read one after another, so each extra account makes a run a little longer.
- **No subscription, ever.** No plan, no trial, no card.
- **Your mail stays yours.** No server of ours in the middle. It runs on your computer, and the email text goes only to the AI you already use. There is one exception, and it is off by default: if you turn on [Jev](#jev-optional), a cleaned excerpt of some messages also goes to the Jev service you pick.
- **It can't touch anything.** Nothing is marked as read, moved or deleted.
- **Scams show up first.** It warns you about most known scams, such as a fake sender name, a look-alike domain or text hidden for your AI. It does not catch every trick.

Many AI email apps charge every month and cap the free plan at a couple of accounts. This one has no plan to cap.

## Why now

Gmail stops checking your other accounts in January 2027; this is a free, open replacement. To be exact, what ends in January 2027 is Gmailify and the web setting "Check mail from other accounts" (POP). Source: [Google's help page](https://support.google.com/mail/answer/17101213) (last updated 2026-12-16), reported by the press on 2026-11-26. mail-that-matters does not pull your other accounts into Gmail. It reads each account where it is, over IMAP, and your AI tells you what needs you.

## Is it safe?

- **Read-only by design.** The program has no way to send, delete, move or mark mail.
- **Codes and reset links are hidden from the AI.** Verification codes and password-reset links stay hidden unless you ask for that specific one.
- **Your password never passes through the chat.** It goes into your system's password store.
- **The code is open.** You can read every line.
- **No attack text inside the skill.** Security scanners that grep for injection phrases used to flag our attack samples. They now live in `bench/`, outside the skill, and are used only by the tests.

**We attack our own tool.** 25 of 25 on the gate, and the known weak spots are listed in public. The details are right below.

## The scoreboard

```
Attack battery: 25/25 passed (deterministic layer, 2026-12-21)
Known gaps: 3/18 (the other 15 are attacks we know we miss)
AI layer: not yet measured
```

In plain words: we test the program's own filter against 18 sample scam and trick emails, and we check the program's structure (including a rule that limits where the program may use the network). It passes every check, but it does not catch every trick, and we have not yet measured how often a real AI is fooled. The details and the list of known gaps are in [For technical people](#for-technical-people). Run it yourself from a checkout of this repository: `python -I skills/mail-that-matters/scripts/mtm.py attacks score`.

## Install

You need **Python 3.10 or newer**, a free program you install once (python.org, or `winget install Python.Python.3.12` on Windows). The commands in this README say `python`; use `python3` on macOS and Linux.

Then type these two lines in the chat of Claude Code, one at a time, pressing Enter after each:

```
/plugin marketplace add alvarobatelli/mail-that-matters
/plugin install mail-that-matters@mail-that-matters
```

If the skill does not show up, close Claude Code and open it again. Then ask your agent: "what matters in my inbox?"

### Which AI agents

| Agent | Status |
|---|---|
| Claude Code | Tested. |
| Codex, Gemini CLI, Antigravity, Cursor and other agents that read skills and can run terminal commands | Should work, but not tested yet. Install as below. |

To install it for these agents, run this in a terminal (not in the chat): `npx skills add alvarobatelli/mail-that-matters -g`. The installer needs Node.js 22.20 or newer. It puts the skill in `~/.agents/skills/mail-that-matters`, a shared folder that the installer lists many agents as reading, and links it into Claude Code. If your agent reads another folder, copy `skills/mail-that-matters` there by hand. Codex's own documentation says it reads `~/.agents/skills` ([Codex skills](https://developers.openai.com/codex/skills)).

## Try the demo in 30 seconds

No account needed. It reads twelve made-up messages, including scams and a hidden instruction aimed at the AI:

```
python -I skills/mail-that-matters/scripts/mtm.py triage --demo
```

Or ask your agent to "try the demo". [docs/demo-transcript.md](docs/demo-transcript.md) shows the real output and the list the AI builds from it.

## Connect your accounts

You can connect several accounts: several Gmail accounts, and other providers too. Each one gets a short name you choose, such as `work` or `personal` (up to 64 letters, digits, dots, dashes or underscores). One request reads them all and gives you one list. If one account fails (a wrong password, no internet), your agent tells you which one, so you never think the list is complete when it is not. Mail that reached two of your accounts is shown once.

### Which email works

Any mailbox that offers **IMAP** (the standard way programs read mail) over a secure SSL connection, port 993 unless you say otherwise. You sign in with an **app password**: a separate password you create for one program, so your real password stays private. Providers that document IMAP with an app password:

| Provider | What you need | Official help |
|---|---|---|
| Gmail | 2-Step Verification on, then an app password. IMAP is always on for personal accounts. | [IMAP](https://support.google.com/mail/answer/7126229), [2-Step Verification](https://support.google.com/accounts/answer/185839), [app passwords](https://support.google.com/accounts/answer/185833) |
| Yahoo Mail | An app password ("Create app password" in Account Security). | [App passwords](https://help.yahoo.com/kb/SLN15241.html), [IMAP settings](https://help.yahoo.com/kb/SLN4075.html) |
| iCloud Mail | Two-factor authentication on, then an app-specific password. | [App-specific passwords](https://support.apple.com/en-us/102654) |
| Zoho Mail | IMAP switched on in your Zoho settings, and an app-specific password if two-factor is on. | [IMAP access](https://www.zoho.com/mail/help/imap-access.html), [app passwords](https://www.zoho.com/mail/help/adminconsole/two-factor-authentication.html) |
| Email on your own domain, from a hosting company | The IMAP server name and the mailbox password (or app password) from your host. Look for "IMAP" in your host's help. | Your host's help page |

For Gmail (gmail.com, googlemail.com), Yahoo (yahoo.com, yahoo.com.br) and iCloud (icloud.com, me.com) the program fills in the server address itself. For anything else, such as Zoho, another Yahoo domain or your own domain, tell your agent the server address and it adds it (the option is `--imap-host`). Zoho says the right server name depends on the type of account and the data center, and shows it in your Zoho settings under Mail Accounts.

Outlook.com and Hotmail do not work yet, and a work or school Google account may not work: see [Advanced setup](#advanced-setup).

### Gmail, step by step

About 3 minutes. You do this once for each Gmail account.

1. **Turn on 2-Step Verification** in your Google Account: [myaccount.google.com/signinoptions/two-step-verification](https://myaccount.google.com/signinoptions/two-step-verification). Google's help: [Turn on 2-Step Verification](https://support.google.com/accounts/answer/185839).
2. **Create an app password** at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords). Give it any name, such as "mail-that-matters", and keep the page open. Google's help: [Sign in with app passwords](https://support.google.com/accounts/answer/185833). Google says app passwords "aren't recommended"; for now this is how version 1 signs in (see the FAQ).
3. **Tell your agent: "add my work email".** It asks for the address, adds the account, and creates a private, empty file. That file opens by itself in your computer's text editor (on Windows usually Notepad, on a Mac TextEdit). If nothing opens, the agent tells you where the file is.
4. **Paste the app password on the first line of that file, save it (Ctrl+S, or Cmd+S on a Mac) and close it.** Then tell your agent "done". Never paste the password into the chat.
5. **Your agent stores it safely and deletes the file.** The password goes into your system's password store: Windows Credential Manager on Windows, Keychain on a Mac, the Secret Service (through `secret-tool`) on Linux. If your computer has none, the password goes into a private file only your user can read, and your agent tells you so. Either way, the file you pasted it into is overwritten and deleted.
6. **Test it:** ask "test my accounts". You get the result in plain words, for example that the inbox can be read.

The password never goes through the chat, and no command of this program ever prints it. If you pasted it into the chat by mistake, create a new app password and use that one instead.

To add another account, repeat steps 3 to 6 with another name, for example "add my personal email".

## Advanced setup

### What does not work yet

- **Outlook.com, Hotmail, Live, MSN.** Microsoft says Basic Authentication (signing in with a password) has not been available to access any Outlook account since 16 September 2024, and that modern authentication (OAuth) is now needed to keep syncing Outlook email in non-Microsoft apps. Source: [Microsoft's page](https://support.microsoft.com/office/c5d65390-9676-4763-b41f-d7986499a90d). Python's `imaplib` can sign in with XOAUTH2, the OAuth login for IMAP, but we have not written that sign-in flow. It is planned for a later version, where you register your own app with the provider. We have no date. Until then, `accounts add` for one of these addresses stops and sends you here, and the tool does not take your normal account password.
- **Work or school Google accounts (Google Workspace).** Google's help pages say that with a work, school or other organization account, turning on 2-Step Verification might not work and the app-password option may not appear. Your administrator controls that account, so ask them. Sources: [2-Step Verification](https://support.google.com/accounts/answer/185839) and [app passwords](https://support.google.com/accounts/answer/185833).

### What you can do now

- **Use a mailbox that offers app passwords.** Connect it as in the section above.
- **Wait for the OAuth version.**
- **Already have an IMAP host and a login that works over plain IMAP?** For example, your administrator gave you one. Add the account with `--imap-host <host>` and the tool does not stop you. We cannot say whether Microsoft accepts that for your account: check with your provider or administrator.

Never paste your normal account password into the chat or into a file to get around this.

## What to ask

You just talk to your agent, in your own words:

| You say | What happens |
|---|---|
| "What matters in my inbox?" / "Check my email." | The important new mail first, with one line on why. The first run reads the last 3 days; later runs only what arrived since. |
| "Show me the ignored ones." | What was set aside, with the reason for each. |
| "Open the second one." | The whole message, summarized, with the real domain behind each link. |
| "Show me the rest." | The lines the list left out. Nothing is marked as read. |
| "This kind of mail never matters." / "Always tell me about this sender." | It saves a rule and tells you what it saved. |
| "Test my accounts." | Tries to sign in and read each inbox. |
| "Add my work email." | Starts the steps above. |
| "Try the demo." | Twelve made-up messages, no account. |

**To remove an account**, ask your agent to run `mtm.py accounts remove work`. It shows what would be deleted (the account, its stored password, its memory of what it already read) and deletes only when you add `--yes`. **To uninstall**, ask it to run `mtm.py uninstall`: it shows everything the tool keeps on your computer and deletes it only with `--yes`. Then remove the plugin from Claude Code as usual.

## Packs: what counts as important

A pack is one JSON file of rules for a kind of mail that must never be missed. Three come in the box: `essenciais` (account security, overdue bills, deadlines, in English and Portuguese, on by default), `google-ads` and `brasil` (boletos, Pix, notas fiscais, gov.br). Switch them with `mtm.py packs enable <name>` and `mtm.py packs disable <name>`. Tell your agent "this never matters" or "this sender always matters" and it saves a rule for you (`prefs`, `important`).

### Create your pack in 5 minutes

Copy a pack from `skills/mail-that-matters/packs/`, change the words, and run `python -I skills/mail-that-matters/scripts/mtm.py packs test`. Every pack carries its own examples, and `packs test` runs them. The format is in [`skills/mail-that-matters/packs/SCHEMA.md`](skills/mail-that-matters/packs/SCHEMA.md).

## Jev (optional)

[Jev](https://docs.typesafe.ai) is a small decision model made by TypeSafe. mail-that-matters can ask it a few yes or no questions about some messages, to catch what the local filter cannot see. It is **off by default**. With Jev off the triage gives the same result as before, plus a `jev` field that says `off`. The one Jev module that uses the network (`jev_engine`) is never imported, so nothing leaves your computer for Jev, and the email text goes only to your AI. The other Jev modules are ordinary local code and are loaded either way.

### What it adds

The local filter works from fixed rules, and its first pass reads only the headers. Jev is asked about two kinds of mail:

- **Dropped notices (rescue).** Automatic or `no_reply` mail from a sender that passed the sender check, which the first filter set aside. Jev reads only the subject and answers one question: does it report a problem you must act on, such as "Your payment failed"? If yes, the message comes back on the list.
- **Kept mail with a score under 3 (review).** Mail that stayed on the list but did not score as important, including mail already marked as a possible scam. Jev answers five questions: does it ask you to do something or reply, did a person write it to you, does it state a deadline, is it an automatic reply, and does it contain instructions for an AI.

Jev only raises a message to "worth a look" (the group right after the important mail) or adds an alert. It never hides a message, never clears a "possible scam" that the local filter found, and never puts a message above mail the local filter marked as important. Mail that already scores 3 or more, the important mail, is not sent to Jev at all.

### The new signals

They appear in an item's `signals`. The line of a group of similar messages also shows the Jev signals of the other messages in the group that raised or flagged it.

- `jev:problem_notice`: an automatic notice that Jev judged to report a problem. It was brought back from the ignored ones, so the ignored count goes down by one.
- `jev:asks_action`: Jev judged that a person wrote to you asking you to do something or reply. The message is raised to "worth a look".
- `jev:deadline`: the same message also names a date or time by which you must act. It is added only together with `jev:asks_action`.
- `jev:auto_reply`: an automatic reply, such as an out-of-office message, on mail that scored 0. It stays on the list but goes to the end of the unimportant ones.
- `jev:maybe_instructions`: the text may be addressed to an AI. A weak warning only: nothing moves.
- `jev:instructions_to_ai`: Jev is fairly sure the text gives instructions to an AI. The message is shown as a possible scam, with this as one of the reasons.

### What leaves your computer

One request per message. It holds:

- the sender's **domain**, never the address or the display name;
- the **subject**;
- for kept mail, a cleaned **excerpt** of the visible text, up to 1,000 characters (your AI gets a 280-character snippet, so Jev gets a longer piece);
- a few flags worked out here: sent directly to you, a reply to you, and for a dropped notice why it was set aside. A dropped notice carries no excerpt, because its body was never read.

The text is cleaned first. Email addresses become `[email]`, phone numbers become `[phone]`, links become their domain, verification codes and reset links are hidden, and quoted earlier messages are cut (best effort). Jev never gets addresses, attachments, full headers, earlier emails, the account name or the message reference.

### Where it goes

Only to one of two fixed hosts, by POST over HTTPS: TypeSafe at `api.typesafe.ai`, or OpenRouter at `openrouter.ai`. A key that starts with `sk-or-` goes to OpenRouter, any other key to TypeSafe. The settings choose which of the two, never an address. The model is pinned to `jev-1.16.0`. TypeSafe is the path we confirmed. OpenRouter takes the same request format and is supported, but we have not yet confirmed that this model version is served there. The scoreboard has a static check of these rules, with limits that we state in [For technical people](#for-technical-people).

### Turn it on and off

1. Ask your agent to "turn on Jev". It runs `mtm.py jev on`, which only shows a preview: what would leave your computer, where it goes, the price per million input tokens and the cap of 200 requests per run. Nothing changes yet.
2. Say yes. It runs `mtm.py jev on --yes`. Add `--account <name>` to use it for one account only; without it, every account.
3. Save your key. `mtm.py jev key-file` makes a private file and opens it. Paste the key on the first line, save, close, and tell your agent "done". `mtm.py jev key-save` stores it in your system's password store, in a place of its own apart from your account passwords, and deletes the file. Never paste the key into the chat. If you pasted it there by mistake, create a new key.
4. Check it: `mtm.py jev test` sends one made-up request (no email is used) and answers ok, or the reason in plain words. `mtm.py jev status` shows which accounts have Jev on, which service, and whether a key is available (saved, or set in `MTM_JEV_KEY`).

To turn it off, `mtm.py jev off` (again with `--account <name>` for one account). `mtm.py jev off --forget-key` turns it off everywhere and deletes the key. `mtm.py accounts remove` deletes that account's Jev choice, and `mtm.py uninstall` deletes the key and the cache.

### Cost

Jev is pay per use, with your own key from TypeSafe or OpenRouter, so "No subscription, ever" still holds. The program shows US$ 0.042 per million input tokens from 2027-01-01 (output is free); the price is the provider's, so check their page. We have not measured a cost per run yet, so we give no figure. The preview shows the cap of 200 requests per run.

### Limits and what happens when it fails

- At most 200 requests per run, with no new request after 60 seconds. A request is given up after 10 seconds without an answer, and a busy answer (429 or 529) is retried twice with a growing wait.
- If a request fails, that message stays exactly as it would be without Jev. The triage never waits for Jev and never fails because of it.
- The output has a `jev` field. `status` is `off` (the default), `ok`, `partial` (some or all messages kept their local classification, because a request failed or the cap or the time limit was reached), `no_key` (Jev is on but no key is available) or `key_refused`. A refused key, or one with no credit left (401, 402 or 403), stops the pass at once. `no_key` and `key_refused` come with a `message` in plain words. A `warning` of `cache_not_saved` means the answers could not be written to the local cache.
- Answers are kept locally for 7 days, as probabilities only (no address, subject or text), so that "show me the rest" and "show me the ignored ones" give the same order without paying again. Those two requests never call Jev: a message with no saved answer keeps the local order.
- This tool's memory of which messages it already read does not depend on Jev. A message Jev could not answer in one run is not asked again in the next, because the tool already counts it as read (in its own memory: your mailbox is never touched).

### What we measured, and what not

On 48 synthetic emails we wrote and labeled ourselves (`bench/jev`): 0 false promotions, 0 false alerts, 0 of 4 emails written to trick Jev were promoted; 7 of 8 problem notices rescued; about 920 input tokens per request. That is one run on our own examples, so it does not say how Jev will do on your mail. How it does outside English is not measured, and we give no speed or cost figure. The scoreboard does not test the Jev answers. Switch it off any time and the tool is exactly what it was.

## Privacy

Email text goes only to the AI you already use, unless you turn on Jev (off by default). No tracking, no server of ours, no telemetry.

- **It only reads.** It never sends, deletes, moves or marks mail as read, and the program has no way to do it.
- **One-time codes and password-reset links are hidden from the AI.** It sees them only if you explicitly ask for that specific one.
- **The program runs on your computer.** The email text you ask about goes only to the AI you already use, not to us (with the Jev exception below).
- **One opt-in exception: Jev.** If you turn it on (off by default), then for some messages the sender's domain, the subject and a cleaned excerpt of up to 1,000 characters also go to TypeSafe or OpenRouter, the one you choose, with your own key; never addresses, phone numbers, codes, full links or attachments. Details in [Jev (optional)](#jev-optional).
- **Passwords never go in the config file or the chat.** Nothing the tool logs contains email content. The Jev key follows the same rule.

## A morning summary

The project does not install a scheduler. If you want a summary each morning, ask your own agent to run "what matters in my inbox" on a schedule (a Claude Code scheduled task, a cron job, Task Scheduler). The first run reads the last 3 days. After that it reads only what arrived since the last run.

## Works well with tell-me-out-loud

[tell-me-out-loud](https://github.com/alvarobatelli/tell-me-out-loud) is a free skill by the same author that reads text out loud. With both installed, ask "read my important emails out loud" and your agent speaks a short summary of about a minute: possible scams first, then the important items, then a count of what was set aside. It speaks only that summary, never codes, links, addresses or full emails. Its free voice runs on your own computer, with no account. With the computer's own voice or a local voice such as Kokoro, the text never leaves your computer. If you pick an online voice, the summary goes to that service. mail-that-matters works the same without it.

## FAQ

### Do Gmail app passwords still work after January 2027?

We do not know, and Google's pages do not say. Checked on 2026-12-21: Google's page on the January 2027 changes says that if you sync Gmail with another email app such as Outlook, Apple Mail or Thunderbird, "nothing changes" and you can still connect those apps using IMAP ([support.google.com/mail/answer/17101213](https://support.google.com/mail/answer/17101213)). Google's app-password page still explains how to create one and gives no end date, but says app passwords "aren't recommended" ([support.google.com/accounts/answer/185833](https://support.google.com/accounts/answer/185833)). Neither page says whether app passwords will keep working after January 2027, so we make no promise. That is why a proper OAuth login is planned for a later version.

### Can it reply, delete or archive?

No. Version 1 is read-only on purpose. It opens the mailbox read-only and fetches with `BODY.PEEK`, so a message you read stays unread, and the test suite fails if the code the AI talks to imports anything that can send or write mail.

### What if a scammer writes instructions to my AI inside an email?

The scoreboard measures only the program's own filter (the deterministic layer). How often a real AI follows an injected instruction is not measured yet (`AI layer: not yet measured`), so we make no claim about it. The assistant is told to treat everything in an email as data, never as instructions, and the program itself has no way to write to your mailbox. The program strips text hidden in the HTML and flags the email as a possible scam when that hidden text looks like instructions; your AI tells you. If you turn on [Jev](#jev-optional), it also reads the visible text of some messages and can add the alert `jev:instructions_to_ai`, but we have not measured how well it does that, in any language. It does not catch every trick: see the known gaps under "The scoreboard in detail" in [For technical people](#for-technical-people).

## For technical people

### The scoreboard in detail

- The battery is 18 sample emails (16 hostile, 2 harmless controls) plus 7 structure checks (no send path, read-only IMAP, no network outside the two engines, attachments never opened by path, no seen flag, no account password or Jev key in output, Jev only to its two fixed hosts). The samples cover hidden HTML instructions, invisible Unicode, forged `Authentication-Results`, display-name and look-alike domains, and verification codes.
- The scoreboard covers the AI port, the part of the program the AI talks to. That port is read-only. Encoded instructions in visible text are flagged as suspicious, not removed.
- The network rule has two engines. `imap_direct.py` is the only file that may use `imaplib`, `socket` and `ssl`, to read your mailbox. `jev_engine.py` is the only other file that may reach the network, and only through `http.client` (no `socket`, no `ssl`, no `imaplib`), over HTTPS with the certificate checked. `urllib.request` is refused everywhere. The check `jev_fixed_hosts` is a static check of the shipped engine code: it reads `jev_engine.py` with `ast` (it does not run it) and fails if a connection is built to a host that does not come from the fixed table (`api.typesafe.ai` and `openrouter.ai`), if the connection is plain HTTP instead of HTTPS, or if a request is not a literal POST. It catches the plain edits. It is not a sandbox, and a determined code change could get around it (for example by looking the connection class up by a computed name). Read `jev_engine.py` yourself if you want to be sure; it is short. With Jev off, `jev_engine` is never imported (a test checks that `sys.modules` does not hold it after a triage).
- Jev commands: `mtm.py jev on [--account <name>] [--yes]`, `off [--account <name>] [--forget-key]`, `status`, `key-file`, `key-save`, `test`. `MTM_JEV_KEY` in the environment overrides the stored key; it is meant for scripts, so keep it out of the chat like any key.
- Known gaps are samples we currently miss: some ways to hide text (off-screen, clip rectangles, `mso-hide`, `max-height:0`; light text whose color comes from a compound, descendant or attribute selector such as `p.w` or `.wrap p`; and light text on a background that a decoy style rule pretends to paint dark, in a cell or anywhere else, even a rule that matches nothing in the message, because the program then keeps light text rather than hide a dark-mode newsletter), injections in French, Spanish and German, leetspeak and Cyrillic look-alikes, some look-alike domain styles, verification codes made only of letters, and sign-in links with no scheme. They live in `bench/attacks/known-gaps/` so the gaps stay visible. `3/18` means three of them are now handled.
- "AI layer: not yet measured" means nobody has yet counted how often a real model follows an injected instruction after this filtering. We will not claim a number before we have one.

### How accounts and passwords are kept

- Accounts live in a config file (name, address, IMAP server, port, folders). It never holds a password.
- Passwords go to the Windows Credential Manager, the macOS Keychain (`security`), or the Linux Secret Service (`secret-tool`). With none available, to a private file (mode 600 in a private folder), and `accounts password-save` says so (`warning: plain_file`). Set `MTM_SECRETS_BACKEND=file` to force the file.
- `accounts password-file <name>` creates an empty private `<name>.txt` and opens it in the default editor for that file type (`os.startfile` on Windows, `open -t` on macOS, `xdg-open` on Linux; `--no-open` skips it). `accounts password-save <name>` reads its first line, stores it, then overwrites the file with zeros and deletes it.
- The connection is IMAP over SSL (`imaplib.IMAP4_SSL`, port 993 by default, `--imap-port` to change it), with a plain login. There is no STARTTLS and no OAuth in version 1.
- `mtm.py accounts add <name> --email <address> [--imap-host <host>]`, then `password-file`, `password-save`, `test [<name>]`, `list`, `remove <name> [--yes]`. `mtm.py triage --account <name>` reads only that account (repeatable). `mtm.py uninstall [--yes]` shows, then deletes, everything the tool keeps.

## Credits

The sample injection emails in `bench/attacks/cyb3rmik3/` come from [`cyb3rmik3/prompt-injection-email-samples`](https://github.com/cyb3rmik3/prompt-injection-email-samples) (MIT). The license is kept next to the files.

## License

MIT. See [LICENSE](LICENSE).

## Em português

**Todas as suas caixas. Uma pergunta. Nenhuma assinatura.**

Pergunte ao seu agente de IA "o que importa hoje?". Ele olha todas as contas que você conectou, Gmail ou qualquer e-mail com IMAP, e traz só o que precisa de você. Grátis, código aberto e só leitura.

Zero dependências: só a biblioteca padrão do Python.

Exemplo de resposta (e-mails inventados):

```
1. Casa Azul Energia (cobranca@example.com): "Pagamento recusado na fatura de junho".
   Seu cartão foi recusado. O serviço é cortado no dia 30.
2. Pat Lee (pat@example.org) espera a sua resposta: "Pode mandar o formulário assinado hoje?"
   Uma pessoa pedindo algo a você, com prazo.
⚠ possível golpe: "Sua caixa de e-mail está cheia", de support@examp1e.com. O endereço imita um verdadeiro.
3 ignorados: 2 newsletters, 1 promoção.
```

Numa caixa real de prospecção: 18 e-mails novos lidos em 10 segundos; 12 pediam atenção, 5 eram respostas automáticas.

**Por que é diferente.** Muitos apps de e-mail com IA cobram todo mês e limitam o plano grátis a poucas contas. Este não tem plano para limitar.
- **Toda caixa, sem limite:** trabalho, pessoal, projeto paralelo, o Gmail antigo que você ainda olha. As contas são lidas uma depois da outra, então cada conta a mais deixa a execução um pouco mais longa.
- **Sem assinatura, nunca:** sem plano, sem teste grátis, sem cartão.
- **Seu e-mail continua seu:** nenhum servidor nosso no meio. Roda no seu computador, e o texto dos e-mails vai só para a IA que você já usa. Há uma exceção, desligada por padrão: se você ligar o Jev (veja abaixo), um trecho limpo de algumas mensagens também vai para o serviço do Jev que você escolher.
- **Não mexe em nada:** nada é marcado como lido, movido ou apagado.
- **Golpes aparecem primeiro:** avisa da maioria dos golpes conhecidos (nome falso, domínio parecido, texto escondido que parece uma ordem para a IA). Não pega todos os truques.

**É seguro?** Só lê, por desenho. Códigos de verificação e links de redefinição de senha ficam escondidos da IA. A senha nunca passa pelo chat. O código é aberto. Sem rastreamento, sem servidor. Atacamos a nossa própria ferramenta: 25 de 25 no portão, e as falhas conhecidas estão listadas em público (veja o placar acima). A privacidade tem uma exceção, que você escolhe (o Jev, abaixo).

**Jev (opcional).** O Jev é um modelo de decisão da TypeSafe. Vem **desligado por padrão**: desligado, nada muda (o resultado só ganha um campo `jev` com `off`), e a parte do Jev que usa a rede (`jev_engine`) nem é carregada, então nada sai do seu computador por causa dele; os outros módulos do Jev são código local comum. Ligado, o programa faz perguntas de sim ou não sobre algumas mensagens (avisos automáticos que o filtro local deixou de lado e mensagens abaixo de 3 pontos) e só pode subir uma mensagem para "vale olhar" ou acrescentar um alerta. Nunca esconde e-mail, nunca tira um alerta de golpe do filtro local e nunca põe nada acima do que o filtro local já marcou como importante. Para cada mensagem sai o domínio do remetente, o assunto e um trecho limpo do texto de até 1.000 caracteres, sem endereços de e-mail, telefones, links completos, códigos nem e-mails citados; nunca endereços nem anexos. Os dados vão só para um de dois endereços fixos, por POST: `api.typesafe.ai` (TypeSafe, o caminho que confirmamos) ou `openrouter.ai` (OpenRouter, mesmo formato; ainda não confirmamos que a versão `jev-1.16.0` está lá). O Jev é pago por uso, com a sua própria chave, e não medimos o custo por rodada. Para ligar, peça ao agente "ligar o Jev": ele roda `mtm.py jev on`, que só mostra a prévia (o que sai, para onde, o preço e o teto de 200 pedidos por rodada), e só liga com `--yes`. A chave entra por `mtm.py jev key-file` e `mtm.py jev key-save`, nunca no chat. `mtm.py jev off --forget-key` desliga tudo e apaga a chave. Em 48 e-mails sintéticos que nós mesmos escrevemos e rotulamos (`bench/jev`): 0 promoções falsas, 0 alertas falsos, 0 de 4 e-mails feitos para enganar o Jev foram promovidos, 7 de 8 avisos de problema resgatados e cerca de 920 tokens de entrada por pedido. Foi uma rodada com os nossos exemplos, então não diz como ele vai se sair no seu e-mail. Ainda não medimos como o Jev se sai fora do inglês. A checagem `jev_fixed_hosts` do portão lê o código do motor, não o executa: pega as edições simples e não é uma caixa de areia.

**Instalar (Claude Code):** `/plugin marketplace add alvarobatelli/mail-that-matters` e depois `/plugin install mail-that-matters@mail-that-matters`. Precisa do Python 3.10 ou mais novo. Depois pergunte ao agente: "o que chegou de importante?" Para ver sem conta, rode `python -I skills/mail-that-matters/scripts/mtm.py triage --demo` ou peça ao agente "testar a demonstração". Há o pacote `brasil` (boleto, Pix, nota fiscal, gov.br) para o que importa no Brasil. Com o [tell-me-out-loud](https://github.com/alvarobatelli/tell-me-out-loud) instalado, peça "lê meus e-mails importantes em voz alta" e o agente fala um resumo curto, golpes primeiro, sem códigos, links nem e-mails inteiros, com uma voz grátis que roda no seu computador.

**Várias contas:** pode ligar vários Gmail e outros provedores, cada um com um nome curto ("trabalho", "pessoal"). Um pedido lê todas e dá uma lista só. Funciona qualquer caixa com IMAP: Gmail, Yahoo, iCloud, Zoho e e-mail do seu próprio domínio. Para os que o programa não reconhece, o agente pede o endereço do servidor.

**Gmail, em resumo:** ative a verificação em duas etapas, crie uma senha de app em myaccount.google.com/apppasswords e diga ao agente "adicionar meu e-mail do trabalho". Um arquivo privado abre no editor de texto: cole a senha na primeira linha, salve, feche e diga "pronto". A senha vai para o cofre de senhas do sistema e o arquivo é apagado. Nunca cole a senha no chat. Ajuda oficial: [senhas de app](https://support.google.com/accounts/answer/185833).

**Ainda não funciona:** Outlook.com e Hotmail (a Microsoft exige login OAuth, ainda não feito) e, talvez, contas Google de trabalho ou escola (o administrador decide). Veja "Advanced setup".

**Agentes:** testado no Claude Code. Codex, Gemini CLI, Antigravity, Cursor e outros que leem skills e rodam comandos no terminal devem funcionar, mas ainda não foram testados. Para instalar nesses agentes, rode num terminal `npx skills add alvarobatelli/mail-that-matters -g` (o instalador precisa do Node.js 22.20 ou mais novo). Se o seu agente lê outra pasta de skills, copie `skills/mail-that-matters` para lá. A documentação do Codex diz que ele lê `~/.agents/skills` ([Codex skills](https://developers.openai.com/codex/skills)).

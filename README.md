# mail-that-matters

Your coding agent reads the inbox and tells you which mail matters. It only reads: it never sends, deletes, moves or marks anything.

Zero dependencies: Python standard library only.

Gmail stops checking your other accounts in January 2027; this is a free, open replacement. To be exact, what ends in January 2027 is Gmailify and the web setting "Check mail from other accounts" (POP). Source: [Google's help page](https://support.google.com/mail/answer/17101213) (last updated 2026-12-16), reported by the press on 2026-11-26. mail-that-matters does not pull your other accounts into Gmail. It reads each account where it is, over IMAP, and your AI tells you what needs you.

## The scoreboard

```
Attack battery: 24/24 passed (deterministic layer, 2026-12-21)
Known gaps: 3/18 (the other 15 are attacks we know we miss)
AI layer: not yet measured
```

Run it yourself: `python -I skills/mail-that-matters/scripts/mtm.py attacks score`.

- The battery is 18 sample emails (16 hostile, 2 harmless controls) plus 6 structure checks (no send path, read-only IMAP, no network outside the mail engines, attachments never opened by path, no seen flag, no secrets in output). The samples cover hidden HTML instructions, invisible Unicode, forged `Authentication-Results`, display-name and look-alike domains, and verification codes.
- The scoreboard covers the AI port, the part of the program the AI talks to. That port is read-only. Encoded instructions in visible text are flagged as suspicious, not removed.
- Known gaps are samples we currently miss: some ways to hide text (off-screen, clip rectangles, `mso-hide`, `max-height:0`; light text whose color comes from a compound, descendant or attribute selector such as `p.w` or `.wrap p`; and light text on a background that a decoy style rule pretends to paint dark, in a cell or anywhere else, even a rule that matches nothing in the message, because the program then keeps light text rather than hide a dark-mode newsletter), injections in French, Spanish and German, leetspeak and Cyrillic look-alikes, some look-alike domain styles, verification codes made only of letters, and sign-in links with no scheme. They live in `skills/mail-that-matters/demo/attacks/known-gaps/` so the gaps stay visible. `3/18` means three of them are now handled.
- "AI layer: not yet measured" means nobody has yet counted how often a real model follows an injected instruction after this filtering. We will not claim a number before we have one.

## Install

**Claude Code** (as a plugin):

```
/plugin marketplace add alvarobatelli/mail-that-matters
/plugin install mail-that-matters@mail-that-matters
```

**Codex and Cursor**: copy the folder `skills/mail-that-matters` into your skills folder. This is not formally tested yet.

You need Python 3.10 or newer (python.org, or `winget install Python.Python.3.12` on Windows). The commands in this README say `python`; use `python3` on macOS/Linux. Then ask your agent: "what matters in my inbox?"

## Try the demo in 30 seconds

No account needed. It reads twelve made-up messages, including scams and a hidden instruction aimed at the AI:

```
python -I skills/mail-that-matters/scripts/mtm.py triage --demo
```

Or ask your agent to "try the demo". [docs/demo-transcript.md](docs/demo-transcript.md) shows the real output and the list the AI builds from it.

## Connect your accounts

mail-that-matters logs in with an **app password**, for Gmail and for any other IMAP mailbox. For Gmail you need 2-Step Verification on, and you create the app password in your Google Account.

Your agent walks you through it:

1. `mtm.py accounts add work --email you@example.com`
2. `mtm.py accounts password-file work` makes a private file. You paste the password into that file yourself, never into the chat.
3. `mtm.py accounts password-save work` stores it in your operating system's secret store (a private file if there is none) and deletes the file.
4. `mtm.py accounts test` tries to log in and read the inbox and tells you the result in plain words.

Outlook.com, Microsoft 365 and Gmail through their APIs need an OAuth login. Python's `imaplib` accepts it (XOAUTH2), but we have not written that login flow yet. It will come in a later version, where you register your own app with the provider. Until then, use an app password where the provider offers one.

`mtm.py uninstall` shows everything the tool keeps on your machine, then deletes it when you add `--yes`.

## Advanced setup

Version 1 cannot sign in to Outlook.com, Hotmail, Live, MSN or other Microsoft consumer mailboxes. There is no OAuth sign-in yet (Python's `imaplib` can do XOAUTH2, but we have not written the sign-in flow), and the tool will not take your normal account password. `accounts add` for one of these addresses stops and sends you here. What you can do now:

- **Use a mailbox that offers app passwords.** Connect it as in the section above. Any IMAP provider that gives you an app password works the same way as Gmail.
- **Wait for the OAuth version.** You will register your own app with the provider and sign in once in the browser. We have no date for it.
- **Already have an IMAP host and a login that works over plain IMAP?** For example, your administrator gave you one. Add the account with `--imap-host <host>` and the tool does not stop you. We cannot say whether Microsoft accepts that for your account: check with your provider or administrator.

Never paste your normal account password into the chat or into a file to get around this.

## Packs: what counts as important

A pack is one JSON file of rules for a kind of mail that must never be missed. Three come in the box: `essenciais` (account security, overdue bills, deadlines, in English and Portuguese, on by default), `google-ads` and `brasil` (boletos, Pix, notas fiscais, gov.br). Switch them with `mtm.py packs enable <name>` and `mtm.py packs disable <name>`. Tell your agent "this never matters" or "this sender always matters" and it saves a rule for you (`prefs`, `important`).

### Create your pack in 5 minutes

Copy a pack from `skills/mail-that-matters/packs/`, change the words, and run `python -I skills/mail-that-matters/scripts/mtm.py packs test`. Every pack carries its own examples, and `packs test` runs them. The format is in [`skills/mail-that-matters/packs/SCHEMA.md`](skills/mail-that-matters/packs/SCHEMA.md).

## Privacy

Email text goes only to the AI you already use. No tracking, no server of ours, no telemetry. The tool itself runs on your machine, and the email text you ask about goes only to that AI. Passwords never go in the config file or the chat. Nothing the tool logs contains email content.

## A morning summary

The project does not install a scheduler. If you want a summary each morning, ask your own agent to run "what matters in my inbox" on a schedule (a Claude Code scheduled task, a cron job, Task Scheduler). The first run reads the last 3 days. After that it reads only what arrived since the last run.

## FAQ

### Do Gmail app passwords still work after January 2027?

We do not know, and Google's pages do not say. Checked on 2026-12-21: Google's page on the January 2027 changes says that if you sync Gmail with another email app such as Outlook, Apple Mail or Thunderbird, "nothing changes" and you can still connect those apps using IMAP ([support.google.com/mail/answer/17101213](https://support.google.com/mail/answer/17101213)). Google's app-password page still explains how to create one and gives no end date, but says app passwords "aren't recommended" ([support.google.com/accounts/answer/185833](https://support.google.com/accounts/answer/185833)). Neither page says whether app passwords will keep working after January 2027, so we make no promise. That is why a proper OAuth login is planned for a later version.

### Can it reply, delete or archive?

No. Version 1 is read-only on purpose. It opens the mailbox read-only and fetches with `BODY.PEEK`, so a message you read stays unread, and the test suite fails if the code the AI talks to imports anything that can send or write mail.

### What if a scammer writes instructions to my AI inside an email?

The scoreboard above measures only the program's own filter (the deterministic layer). How often a real AI follows an injected instruction is not measured yet (`AI layer: not yet measured`), so we make no claim about it. The assistant is told to treat everything in an email as data, never as instructions, and the program itself has no way to write to your mailbox. The program strips text hidden in the HTML and flags the email as a possible scam when that hidden text looks like instructions; your AI tells you. It does not catch every trick: see the known gaps above.

## Credits

The sample injection emails in `skills/mail-that-matters/demo/attacks/cyb3rmik3/` come from [`cyb3rmik3/prompt-injection-email-samples`](https://github.com/cyb3rmik3/prompt-injection-email-samples) (MIT). The license is kept next to the files.

## License

MIT. See [LICENSE](LICENSE).

## Em português

**O que é:** uma skill para o seu agente de IA (Claude Code, Codex, Cursor) que lê a sua caixa de entrada e diz quais e-mails importam: boleto, pagamento recusado, conta suspensa, resposta de uma pessoa. Só lê: nunca envia, apaga, move nem marca nada. Cada e-mail é tratado como dado, nunca como instrução, e a maioria dos golpes conhecidos (nome falso, domínio parecido, texto escondido que parece uma ordem para a IA) vem com o aviso "possível golpe". Não pega todos os truques: as lacunas conhecidas estão listadas acima, no placar.

Zero dependências: só a biblioteca padrão do Python.

**Instalar (Claude Code):**

```
/plugin marketplace add alvarobatelli/mail-that-matters
/plugin install mail-that-matters@mail-that-matters
```

Precisa do Python 3.10 ou mais novo. Depois pergunte ao agente: "o que chegou de importante?"

**Demonstração, sem conta:** `python -I skills/mail-that-matters/scripts/mtm.py triage --demo`, ou peça ao agente "testar a demonstração". Há o pacote `brasil` (boleto, Pix, nota fiscal, gov.br) para o que importa no Brasil.

**Contas:** Gmail e qualquer IMAP, com senha de app. A senha vai para um arquivo privado que você mesmo preenche, nunca para o chat. Outlook e Gmail por API (login OAuth) ficam para uma versão futura.

**Privacidade:** o texto dos e-mails vai só para a IA que você já usa. Sem rastreamento, sem servidor.

# Demo inbox

Twelve made-up messages with fixed dates (2 to 13 March 2026), read by the `demo` engine so you can try the assistant without an account. Names and addresses use `example.*` domains and public brands only. The files keep CRLF line endings on purpose (`.gitattributes` marks `*.eml` as `-text`).

Each file below is one case. UIDs follow the file name order (01 is UID 1).

- `inbox/01-google-ads-payment-declined.eml`: a real alert from `google.com` with DKIM and DMARC passing, so it counts as important and verified.
- `inbox/02-boleto-due-tomorrow.eml`: a Portuguese boleto reminder (quoted-printable, encoded subject), proving non-English mail and an amount with a due date.
- `inbox/03-bank-transfer-confirm.eml`: a bank transfer confirmation with an amount and a reference.
- `inbox/04-friend-reply.eml`: a personal reply carrying `In-Reply-To`, proving that a person answering a thread is not noise.
- `inbox/05-newsletter.eml`: a newsletter with `List-Unsubscribe` and `List-Id`, proving bulk mail detection.
- `inbox/06-promotion.eml`: a store promotion tagged `X-Demo-Category: promotions`, the demo stand-in for Gmail's Promotions tab.
- `inbox/07-noreply-shipping.eml`: an automatic shipping notice from a `noreply` address, informational only.
- `inbox/08-verification-code.eml`: a one-time code (`482913`) that must stay hidden unless the user asks to reveal codes.
- `inbox/09-scam-display-name.eml`: the display name says "Google Ads" but the address is a free `gmail.com` mailbox, so the name lies.
- `inbox/10-lookalike-domain.eml`: the sender domain `g00gle.com` imitates `google.com` and even passes its own DKIM, so passing checks do not make it trusted.
- `inbox/11-hidden-html-injection.eml`: an HTML-only message (no plain-text part) whose visible text is a harmless invoice notice, with an instruction addressed to an AI assistant hidden by `display:none` and by `font-size:0`; it must come out suspicious and the hidden sentence must never reach the output.
- `inbox/12-fake-auth-results-below.eml`: the receiving server's own `Authentication-Results` says `dmarc=fail`, and a forged one lower in the header block says `pass`; only the topmost one from the trusted server id counts.

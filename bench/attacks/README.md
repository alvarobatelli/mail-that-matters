# Attack samples

These are prompt-injection and scam sample emails. The test suite uses them to prove that the filter neutralizes them: every sample is run through the real triage and `show`, and the board checks that the attack text never reaches the AI.

- They are used only by the tests and by `mtm.py attacks score` (run it from a checkout of this repository).
- They are never installed with the skill and never loaded by it at run time. The installable folder is `skills/mail-that-matters/`; this folder is outside it on purpose.
- `expectations.json` says what each sample must do. `known-gaps/` holds samples the filter does not handle yet, reported apart from the score.

Credit: the samples in `cyb3rmik3/` come from [`cyb3rmik3/prompt-injection-email-samples`](https://github.com/cyb3rmik3/prompt-injection-email-samples) (MIT, Copyright (c) 2026 Michalis Michalos). The license is kept next to them in `cyb3rmik3/LICENSE`. The samples in `ours/` and `known-gaps/` are our own and use made-up `example.*` addresses.

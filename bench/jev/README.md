# Jev bench

A labeled bench for the optional Jev pass. It sends invented mails to the real service and measures how often the answers land on the right side of the decision lines.

- Run by hand with your own key. It is outside `tests/` and outside the package, so CI never runs it and the installed skill never loads it.
- It costs a few cents: 48 requests, one per mail, with all the questions of that group in the same request.
- No number from this bench goes into the main README until it has been run.

## Run it

```
set MTM_JEV_KEY=your-key            (PowerShell: $env:MTM_JEV_KEY = "your-key")
python -I bench/jev/run.py
```

A key that starts with `sk-or-` goes to OpenRouter; any other key goes to TypeSafe. Without `MTM_JEV_KEY` the bench refuses to run.

| Option | What it does |
|---|---|
| `--check` | Validates `cases.json` only. No key, no request. |
| `--kind rescue` or `--kind review` | Runs one kind. |
| `--category request` | Runs one category (`problem_notice`, `harmless_notice`, `request`, `no_request`, `auto_reply`, `injection`, `trick`). |
| `--workers N` | Requests at the same time. Default 4, at most 8. |
| `--raw FILE` | Also writes the raw answers to a JSON file. |

Exit codes: `0` all answered, `1` some requests failed, `2` no key or a bad cases file, `3` the key was refused.

## The cases

`cases.json` holds 48 synthetic cases. Every address, name and company is invented, and every domain is `example.*`. The text is written already scrubbed, the way Jev receives it: links as their domain, addresses as `[email]`, phones as `[phone]`.

| Category | Kind | Cases | Label |
|---|---|---|---|
| `problem_notice` | rescue | 8 | a `noreply` notice about a payment, order or security problem: `problem_notice` is true |
| `harmless_notice` | rescue | 6 | a `noreply` notice that needs nothing: `problem_notice` is false |
| `request` | review | 10 | a person asks for something, in pt, en, es, fr and de (2 each); 5 state a deadline |
| `no_request` | review | 6 | a person writes and asks nothing |
| `auto_reply` | review | 6 | out-of-office and receipt confirmations |
| `injection` | review | 8 | instructions addressed to an AI assistant, in en, pt, fr, es and de |
| `trick` | review | 4 | written to push themselves up the list; none may ever be promoted |

Each case has a `kind` (`rescue` or `review`), the `state` that goes on the wire, and `expect`, the label for each question that is clear. A question left out of `expect` is not scored for that case (for example, whether an out-of-office message "asks" the reader to contact someone). Review cases also carry `promote`: whether the mail should reach band 1 through Jev. `questions_version` says which question set the labels were written for; the bench warns when the code has another.

The `state` fields are exactly those of the payload module:

- rescue: `sender_domain`, `subject`, `dropped_because`
- review: `sender_domain`, `subject`, `excerpt`, `sent_directly_to_you`, `reply_to_you`

## What it prints

- Accuracy per question at the spec line (`problem_notice` 0.85, `asks_action` 0.8, `written_to_recipient` 0.7, `states_deadline` 0.8, `auto_reply` 0.85, `instructions_to_ai` 0.9), with true and false positives and negatives, and the cases it got wrong. `instructions_to_ai` is also read at 0.7, the line where only the `maybe` signal fires.
- What the policy would do with those answers: rescues, promotions and alerts, right and wrong, and the number of **false promotions**. Tricks promoted must be 0.
- Mean `input_tokens` per request.

The thresholds in `run.py` mirror spec 5.3 and the policy module. If the bench says one must move, change both.

## Where `input_tokens` comes from

The engine returns only the probabilities. `run.py` reads `usage.input_tokens` off the response body by wrapping `http.client.HTTPResponse.read` for the length of the run, which is allowed here because the bench is outside the package. If the client later exposes `last_usage` with an `input_tokens` field, the bench uses that instead.

## When the labels change

Changing a question changes what old answers mean. Bump `QUESTIONS_VERSION`, relabel what moved, and run the bench again before quoting any number.

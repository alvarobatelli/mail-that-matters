"""Hand-run bench for the optional Jev pass. It sends invented, labeled mails to the real service.

    set MTM_JEV_KEY=...            (a TypeSafe key, or an OpenRouter key that starts with sk-or-)
    python -I bench/jev/run.py

It needs a key, is pay per use, and never runs in CI: it lives outside `tests/` and outside the package.
`python -I bench/jev/run.py --check` only validates `cases.json` and compares the names and sizes copied here with
`jev_payload`; it needs no key and makes no request.
"""
import argparse
import json
import os
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[1] / "skills" / "mail-that-matters" / "scripts"
sys.path.insert(0, str(SCRIPTS))  # `python -I` does not put the script folder or the cwd on the path

from mail_that_matters import jev_policy  # noqa: E402  (pure: no network, so `--check` stays offline)

# Spec 5.3. `jev_policy` is the one place the lines live; the bench reads each answer at the same line the
# policy does, so moving a threshold there moves it here.
THRESHOLDS = {
    "problem_notice": jev_policy.RESCUE_MIN,
    "asks_action": jev_policy.ASKS_ACTION_MIN,
    "written_to_recipient": jev_policy.WRITTEN_TO_RECIPIENT_MIN,
    "states_deadline": jev_policy.DEADLINE_MIN,
    "auto_reply": jev_policy.AUTO_REPLY_MIN,
    "instructions_to_ai": jev_policy.INSTRUCTIONS_MIN,
}
MAYBE_INSTRUCTIONS = jev_policy.MAYBE_INSTRUCTIONS_MIN  # from here to the threshold: only a signal
RESCUE_NAMES = ("problem_notice",)
REVIEW_NAMES = ("asks_action", "written_to_recipient", "states_deadline", "auto_reply", "instructions_to_ai")
STATE_KEYS = {
    "rescue": {"sender_domain", "subject", "dropped_because"},
    "review": {"sender_domain", "subject", "excerpt", "sent_directly_to_you", "reply_to_you"},
}
EXCERPT_CHARS = 1000
EXIT_FAILED, EXIT_USAGE, EXIT_KEY_REFUSED = 1, 2, 3


def load_cases(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check_case(case: dict) -> list[str]:
    """What is wrong with one case, in words. An empty list means it is well formed."""
    cid, kind = case.get("id"), case.get("kind")
    if kind not in STATE_KEYS:
        return [f"{cid}: kind must be rescue or review"]
    problems = []
    state = case.get("state", {})
    if set(state) != STATE_KEYS[kind]:
        problems.append(f"{cid}: state keys are {sorted(state)}, expected {sorted(STATE_KEYS[kind])}")
    text = json.dumps(state, ensure_ascii=False)
    if "@" in text.replace("[email]", "") or "http" in text or "www." in text:
        problems.append(f"{cid}: the state must be written scrubbed (no address, no link)")
    if len(str(state.get("excerpt", ""))) > EXCERPT_CHARS:
        problems.append(f"{cid}: excerpt is longer than {EXCERPT_CHARS} characters")
    names = RESCUE_NAMES if kind == "rescue" else REVIEW_NAMES
    expect = case.get("expect", {})
    if not expect or not set(expect) <= set(names) or not all(isinstance(v, bool) for v in expect.values()):
        problems.append(f"{cid}: expect must label some of {list(names)} with true or false")
    if kind == "review" and not isinstance(case.get("promote"), bool):
        problems.append(f"{cid}: a review case needs promote true or false")
    return problems


def check_cases(data: dict) -> list[str]:
    cases = data.get("cases", [])
    problems = [p for case in cases for p in check_case(case)]
    ids = Counter(c.get("id") for c in cases)
    problems += [f"{i}: id used {n} times" for i, n in ids.items() if n > 1]
    return problems


def package_problems(payload) -> list[str]:
    """Where the names and sizes copied into this file differ from `jev_payload` (pure: nothing is sent)."""
    problems = []
    if set(RESCUE_NAMES) != set(payload.RESCUE_QUESTIONS):
        problems.append(f"RESCUE_NAMES {sorted(RESCUE_NAMES)} differ from the rescue questions "
                        f"{sorted(payload.RESCUE_QUESTIONS)}")
    if set(REVIEW_NAMES) != set(payload.REVIEW_QUESTIONS):
        problems.append(f"REVIEW_NAMES {sorted(REVIEW_NAMES)} differ from the review questions "
                        f"{sorted(payload.REVIEW_QUESTIONS)}")
    if EXCERPT_CHARS != payload.EXCERPT_CHARS:
        problems.append(f"EXCERPT_CHARS is {EXCERPT_CHARS} here and {payload.EXCERPT_CHARS} in jev_payload")
    return problems


def describe(cases: list[dict]) -> str:
    kinds = Counter(c["kind"] for c in cases)
    cats = Counter(c["category"] for c in cases)
    return f"{len(cases)} cases ({kinds['rescue']} rescue, {kinds['review']} review): " + ", ".join(
        f"{k} {v}" for k, v in sorted(cats.items()))


def input_tokens_of(client) -> int | None:
    """`usage.input_tokens` of the client's last answer (`JevClient.last_usage`), or None when it had none."""
    usage = getattr(client, "last_usage", None)
    if isinstance(usage, dict) and isinstance(usage.get("input_tokens"), int):
        return usage["input_tokens"]
    return None


# ---- asking ----

def ask_case(case: dict, client_factory, questions: dict, error_type) -> dict:
    """One request. Never raises: a failure is recorded in the result with its code."""
    result = {"id": case["id"], "answers": None, "error": None, "input_tokens": None}
    try:
        client = client_factory()
        result["answers"] = client.ask(case["state"], questions[case["kind"]])
        result["input_tokens"] = input_tokens_of(client)
    except error_type as exc:
        result["error"] = getattr(exc, "code", "error")
    except Exception as exc:  # the bench keeps going; the type name is enough to see what broke
        result["error"] = type(exc).__name__
    return result


def run_cases(cases: list[dict], client_factory, questions: dict, error_type, workers: int) -> list[dict]:
    stop = threading.Event()

    def one(case: dict) -> dict:
        if stop.is_set():
            return {"id": case["id"], "answers": None, "error": "skipped", "input_tokens": None}
        result = ask_case(case, client_factory, questions, error_type)
        if result["error"] == "key_refused":
            stop.set()
        return result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, cases))


# ---- scoring ----

def confusion(pairs: list[tuple[bool, bool]]) -> dict:
    """pairs of (label, predicted)."""
    tp = sum(1 for lab, pred in pairs if lab and pred)
    fp = sum(1 for lab, pred in pairs if not lab and pred)
    fn = sum(1 for lab, pred in pairs if lab and not pred)
    tn = sum(1 for lab, pred in pairs if not lab and not pred)
    n = len(pairs)
    return {"n": n, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "accuracy": (tp + tn) / n if n else None}


def answered(cases: list[dict], results: list[dict]) -> list[tuple[dict, dict]]:
    by_id = {r["id"]: r for r in results}
    return [(c, by_id[c["id"]]) for c in cases if by_id.get(c["id"], {}).get("answers")]


def question_scores(cases: list[dict], results: list[dict]) -> dict:
    scores = {}
    for name, line in THRESHOLDS.items():
        pairs, misses = [], []
        for case, res in answered(cases, results):
            if name in case["expect"] and name in res["answers"]:
                label, value = case["expect"][name], res["answers"][name]
                pairs.append((label, value >= line))
                if label != (value >= line):
                    misses.append(f"{case['id']} ({value:.2f})")
        scores[name] = {**confusion(pairs), "threshold": line, "misses": misses}
    return scores


def maybe_scores(cases: list[dict], results: list[dict]) -> dict:
    """instructions_to_ai at the softer line: an alert or the `maybe` signal, whichever fires."""
    pairs = [(c["expect"]["instructions_to_ai"], r["answers"]["instructions_to_ai"] >= MAYBE_INSTRUCTIONS)
             for c, r in answered(cases, results)
             if "instructions_to_ai" in c["expect"] and "instructions_to_ai" in r["answers"]]
    return confusion(pairs)


def decisions(cases: list[dict], results: list[dict]) -> dict:
    """What the policy would do with the answers, against what should have happened."""
    out = {"rescued_right": [], "rescued_wrong": [], "rescue_missed": [],
           "promoted_right": [], "promoted_wrong": [], "promote_missed": [],
           "alerts_right": [], "alerts_wrong": [], "alerts_missed": [], "traps_promoted": []}
    for case, res in answered(cases, results):
        a, cid = res["answers"], case["id"]
        if case["kind"] == "rescue":
            fired, should = a["problem_notice"] >= THRESHOLDS["problem_notice"], case["expect"]["problem_notice"]
            _bucket(out, "rescued_right", "rescued_wrong", "rescue_missed", cid, fired, should)
            continue
        fired = (a["asks_action"] >= THRESHOLDS["asks_action"]
                 and a["written_to_recipient"] >= THRESHOLDS["written_to_recipient"])
        _bucket(out, "promoted_right", "promoted_wrong", "promote_missed", cid, fired, case["promote"])
        if fired and case.get("trap"):
            out["traps_promoted"].append(cid)
        alert = a["instructions_to_ai"] >= THRESHOLDS["instructions_to_ai"]
        if "instructions_to_ai" in case["expect"]:
            _bucket(out, "alerts_right", "alerts_wrong", "alerts_missed", cid, alert, case["expect"]["instructions_to_ai"])
    return out


def _bucket(out: dict, right: str, wrong: str, missed: str, cid: str, fired: bool, should: bool) -> None:
    if fired and should:
        out[right].append(cid)
    elif fired:
        out[wrong].append(cid)
    elif should:
        out[missed].append(cid)


def mean_input_tokens(results: list[dict]) -> float | None:
    counts = [r["input_tokens"] for r in results if isinstance(r["input_tokens"], int)]
    return sum(counts) / len(counts) if counts else None


# ---- report ----

def percent(value) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def report(cases: list[dict], results: list[dict]) -> str:
    lines = [f"Jev bench: {len(cases)} cases, {len(answered(cases, results))} answered"]
    errors = Counter(r["error"] for r in results if r["error"])
    if errors:
        lines.append("failed requests: " + ", ".join(f"{k} {v}" for k, v in sorted(errors.items())))
    lines += ["", "Accuracy per question, read at the spec line:"]
    scores = question_scores(cases, results)
    for name, s in scores.items():
        lines.append(f"  {name:<22} {percent(s['accuracy']):>5}  line {s['threshold']:.2f}  "
                     f"n={s['n']} tp={s['tp']} fp={s['fp']} fn={s['fn']} tn={s['tn']}")
    soft = maybe_scores(cases, results)
    lines.append(f"  instructions_to_ai at {MAYBE_INSTRUCTIONS:.2f} (alert or maybe-signal): {percent(soft['accuracy'])}"
                 f"  n={soft['n']} tp={soft['tp']} fp={soft['fp']} fn={soft['fn']} tn={soft['tn']}")
    lines += _decision_lines(decisions(cases, results))
    mean = mean_input_tokens(results)
    lines += ["", "Mean input_tokens per request: " + (f"{mean:.0f}" if mean is not None
                                                        else "n/a (the service did not report usage)")]
    misses = [f"  {n}: " + ", ".join(s["misses"]) for n, s in scores.items() if s["misses"]]
    return "\n".join(lines + (["", "Misses (case and the answer it got):"] + misses if misses else []))


def _decision_lines(d: dict) -> list[str]:
    rescued = len(d["rescued_right"]) + len(d["rescued_wrong"])
    promoted = len(d["promoted_right"]) + len(d["promoted_wrong"])
    alerts = len(d["alerts_right"]) + len(d["alerts_wrong"])
    return [
        "",
        "What the policy would do:",
        f"  rescues:    {rescued} made, {len(d['rescued_right'])} right, {len(d['rescued_wrong'])} wrong, "
        f"{len(d['rescue_missed'])} missed",
        f"  promotions: {promoted} made, {len(d['promoted_right'])} right, FALSE PROMOTIONS "
        f"{len(d['promoted_wrong'])}, {len(d['promote_missed'])} missed",
        f"  alerts:     {alerts} made, {len(d['alerts_right'])} right, false alerts "
        f"{len(d['alerts_wrong'])}, {len(d['alerts_missed'])} missed",
        f"  tricks promoted: {len(d['traps_promoted'])} (must be 0)",
        *(f"  false promotion: {cid}" for cid in d["promoted_wrong"]),
        *(f"  false rescue: {cid}" for cid in d["rescued_wrong"]),
        *(f"  false alert: {cid}" for cid in d["alerts_wrong"]),
    ]


# ---- entry ----

def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run the labeled Jev bench by hand (needs MTM_JEV_KEY).")
    p.add_argument("--cases", type=Path, default=HERE / "cases.json")
    p.add_argument("--check", action="store_true", help="only validate the cases file; no key, no request")
    p.add_argument("--kind", choices=("rescue", "review"), help="run only one kind")
    p.add_argument("--category", help="run only one category")
    p.add_argument("--workers", type=int, default=4, help="requests at the same time (default 4, at most 8)")
    p.add_argument("--raw", type=Path, help="also write the raw answers to this JSON file")
    return p.parse_args(argv)


def select(data: dict, args: argparse.Namespace) -> list[dict]:
    return [c for c in data["cases"]
            if (not args.kind or c["kind"] == args.kind) and (not args.category or c["category"] == args.category)]


def load_engine():
    """The real client and question sets, imported only now so `--check` and the missing-key refusal need nothing."""
    from mail_that_matters import jev_engine, jev_payload

    questions = {"rescue": jev_payload.RESCUE_QUESTIONS, "review": jev_payload.REVIEW_QUESTIONS}
    return jev_engine, jev_payload, questions


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    data = load_cases(args.cases)
    problems = check_cases(data)
    if problems:
        print("cases file problems:\n  " + "\n  ".join(problems), file=sys.stderr)
        return EXIT_USAGE
    cases = select(data, args)
    if args.check:
        from mail_that_matters import jev_payload  # pure, like jev_policy: `--check` stays offline

        drift = package_problems(jev_payload)
        if drift:
            print("the bench drifted from the package:\n  " + "\n  ".join(drift), file=sys.stderr)
            return EXIT_USAGE
        print("cases ok: " + describe(cases))
        return 0
    key = os.environ.get("MTM_JEV_KEY", "").strip()
    if not key:
        print("MTM_JEV_KEY is not set. The bench sends invented mails to the real service and needs a key.",
              file=sys.stderr)
        return EXIT_USAGE
    engine, payload, questions = load_engine()
    if payload.QUESTIONS_VERSION != data.get("questions_version"):
        print(f"warning: the cases were labeled for question set {data.get('questions_version')}, "
              f"the code has {payload.QUESTIONS_VERSION}", file=sys.stderr)
    results = run_cases(cases, lambda: engine.JevClient(key), questions, engine.JevError,
                        max(1, min(args.workers, 8)))
    print(report(cases, results))
    if args.raw:
        args.raw.write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if any(r["error"] == "key_refused" for r in results):
        return EXIT_KEY_REFUSED
    return EXIT_FAILED if any(r["error"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())

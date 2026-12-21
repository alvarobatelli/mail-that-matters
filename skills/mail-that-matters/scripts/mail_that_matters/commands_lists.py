"""Commands for the lists that say what matters: `packs`, `prefs` and `important`."""
import argparse

from . import cli, config, packs, prefs
from .cmd_support import fail_code
from .listfiles import ListFileError


def _rule_json(rule: prefs.Rule) -> dict:
    return {"line": rule.line_no, "verb": rule.verb, "field": rule.field, "value": rule.value}


def _load_packs():
    """All shipped packs, or (None, error exit code) after printing why they cannot be loaded."""
    try:
        return packs.load_all(), 0
    except packs.PackError:  # fixed sentences below: an exception text can carry a local path
        return None, fail_code("invalid_pack")


def _packs_list(args: argparse.Namespace) -> int:
    available, code = _load_packs()
    if available is None:
        return code
    enabled = config.load().packs
    cli.emit({
        "packs": [{"name": p.name, "version": p.version, "description": p.description,
                   "category": p.category, "rules": len(p.rules), "enabled": p.name in enabled}
                  for p in available.values()],
        "enabled": enabled,
    })
    return 0


def _set_pack(name: str, enable: bool) -> int:
    available, code = _load_packs()
    if available is None:
        return code
    cfg = config.load()
    stale_but_removable = not enable and name in cfg.packs  # a pack that was enabled and is gone
    if name not in available and not stale_but_removable:
        return cli.fail("unknown_pack", f"There is no pack called '{name}'. "
                        f"Available: {', '.join(sorted(available))}.")
    changed = (name not in cfg.packs) if enable else (name in cfg.packs)
    if changed:
        cfg.packs = cfg.packs + [name] if enable else [p for p in cfg.packs if p != name]
        config.save(cfg)
    cli.emit({"enabled": cfg.packs, "changed": changed})
    return 0


def _packs_enable(args: argparse.Namespace) -> int:
    return _set_pack(args.name, True)


def _packs_disable(args: argparse.Namespace) -> int:
    return _set_pack(args.name, False)


def _packs_test(args: argparse.Namespace) -> int:
    available, code = _load_packs()
    if available is None:
        return code
    if not available:
        return fail_code("no_packs")
    failures = [line for pack in available.values() for line in packs.run_examples(pack)]
    examples = sum(len(v) for pack in available.values() for v in pack.examples.values())
    result = {"packs": len(available), "examples": examples, "failures": failures}
    if failures:
        cli.emit({"ok": False, "error": {"code": "pack_examples_failed",
                                     "message": f"{len(failures)} pack example(s) failed."}, **result})
        return 1
    cli.emit(result)
    return 0


def _prefs_list(args: argparse.Namespace) -> int:
    rules, warnings = prefs.load_rules_with_warnings()
    cli.emit({"rules": [_rule_json(rule) for rule in rules],
          "warnings": [{"line": number, "message": message} for number, message in warnings]})
    return 0


def _prefs_add(args: argparse.Namespace) -> int:
    try:
        rule = prefs.add_rule(args.rule)
    except ValueError as exc:
        return cli.fail("invalid_rule", str(exc))
    cli.emit({"rule": _rule_json(rule)})
    return 0


def _prefs_remove(args: argparse.Namespace) -> int:
    try:
        rule = prefs.remove_rule(args.line)
    except ValueError as exc:
        return cli.fail("no_such_rule", str(exc))
    cli.emit({"removed": _rule_json(rule)})
    return 0


def _important_list(args: argparse.Namespace) -> int:
    cli.emit({"senders": sorted(prefs.load_important())})
    return 0


def _important_add(args: argparse.Namespace) -> int:
    try:
        added = prefs.add_important(args.address)
    except ValueError as exc:
        return cli.fail("invalid_address", str(exc))
    cli.emit({"address": args.address.strip().lower(), "added": added})
    return 0


def _important_remove(args: argparse.Namespace) -> int:
    try:
        removed = prefs.remove_important(args.address)
    except ValueError as exc:
        return cli.fail("invalid_address", str(exc))
    cli.emit({"address": args.address.strip().lower(), "removed": removed})
    return 0


def _guarded(func):
    """Run a command, turning a config or list file problem (or a failed write) into the JSON error envelope."""
    def run(args: argparse.Namespace) -> int:
        try:
            return func(args)
        except config.ConfigError:
            return fail_code("config_error")
        except (ListFileError, OSError):  # a fixed sentence: an OSError text carries the local path
            return fail_code("file_error")
    return run


def _group(subparsers, name: str, help_text: str):
    parser = subparsers.add_parser(name, help=help_text)
    return parser.add_subparsers(dest=f"{name}_action", required=True)


def _leaf(group, command: str, func, help_text: str, **argument):
    parser = group.add_parser(command, help=help_text)
    if argument:
        (dest, kwargs), = argument.items()
        parser.add_argument(dest, **kwargs)
    parser.set_defaults(func=_guarded(func))


def register(subparsers) -> None:
    group = _group(subparsers, "packs", "importance packs: list, enable, disable, test")
    _leaf(group, "list", _packs_list, "list the packs and which are enabled")
    _leaf(group, "enable", _packs_enable, "enable a pack", name={"help": "pack name"})
    _leaf(group, "disable", _packs_disable, "disable a pack", name={"help": "pack name"})
    _leaf(group, "test", _packs_test, "run every pack's own examples (exit 1 if one fails)")
    group = _group(subparsers, "prefs", "your important/ignore rules")
    _leaf(group, "list", _prefs_list, "list the rules and unreadable lines")
    _leaf(group, "add", _prefs_add, "add a rule, e.g. 'ignore subject:\"weekly digest\"'",
          rule={"help": "the whole rule as one argument"})
    _leaf(group, "remove", _prefs_remove, "remove the rule on a file line",
          line={"type": int, "help": "line number shown by list"})
    group = _group(subparsers, "important", "senders that always matter")
    _leaf(group, "list", _important_list, "list the addresses and @domains")
    _leaf(group, "add", _important_add, "add an address or @domain", address={"help": "address or @domain"})
    _leaf(group, "remove", _important_remove, "remove an address or @domain",
          address={"help": "address or @domain"})

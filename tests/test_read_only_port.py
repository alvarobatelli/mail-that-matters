import argparse
import ast
import os
import tempfile
import textwrap
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import attacks, cli, imap_direct, jev_key, port_checks, port_fake_imap, secrets_store


@contextmanager
def package(**modules: str):
    """A temporary package folder holding the given modules (name -> source), as if it were PKG."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        for name, source in modules.items():
            path = folder / (name.replace(".", "/") + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(source), encoding="utf-8")
        yield folder


def passes(result: dict) -> bool:
    return result["passed"]


class RealPackageTest(unittest.TestCase):
    """The shipped package passes every structure check (the scoreboard runs the same functions)."""

    def check(self, name: str) -> dict:
        return getattr(port_checks, name)()

    def test_no_smtplib_in_ai_port(self):
        result = self.check("no_send_path")
        self.assertTrue(passes(result), result)
        with package(mailer="import smtplib\n") as folder:  # the same check fails on a module that sends
            self.assertFalse(passes(port_checks.no_send_path(folder)))

    def test_ai_port_uses_only_read_names(self):
        result = self.check("read_only_imap")
        self.assertTrue(passes(result), result)
        source = "from . import imap_direct\n\ndef run(conn):\n    imap_direct.store_flags(conn, 1)\n"
        with package(mod=source) as folder:  # a temporary module that calls imap_direct.store_flags
            self.assertFalse(passes(port_checks.read_only_imap(folder)))

    def test_network_imports_only_in_imap_direct(self):
        result = self.check("no_network_outside_engines")
        self.assertTrue(passes(result), result)
        with package(mod="import socket\n") as folder:
            self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))
        with package(imap_direct="import socket\n") as folder:
            self.assertTrue(passes(port_checks.no_network_outside_engines(folder)))

    def test_no_subcommand_takes_an_attachment_path(self):
        result = self.check("attachments_never_by_path")
        self.assertTrue(passes(result), result)

    def test_triage_and_show_through_a_read_only_imap_double_never_set_seen(self):
        result = self.check("no_seen_flag")
        self.assertTrue(passes(result), result)
        self.assertEqual(result["dynamic"], "ran")  # the double is in the package, so this never skips

    def test_no_subcommand_prints_stored_secret(self):
        result = self.check("no_secret_output")
        self.assertTrue(passes(result), result)
        SecretOutputTest().test_a_command_that_prints_the_stored_password_fails()  # and it fails when one does

    def test_cli_subcommands_are_allowlisted(self):
        top = port_checks.top_level_commands(cli.build_parser())
        self.assertIn("attacks", top)
        self.assertLessEqual(top, port_checks.ALLOWED_COMMANDS)
        self.assertEqual(port_checks.ALLOWED_COMMANDS,
                         set("version doctor accounts triage show prefs important packs attacks uninstall jev".split()))

    def test_the_ai_port_is_every_module_but_the_listed_write_ones(self):
        files = {p.name for p in port_checks.ai_port_files(port_checks.PKG_DIR)}
        self.assertIn("imap_direct.py", files)
        self.assertIn("attacks.py", files)
        self.assertIn("port_checks.py", files)


class SendPathTest(unittest.TestCase):
    def test_import_smtplib_fails_the_send_check(self):
        with package(mailer="import smtplib\n") as folder:
            result = port_checks.no_send_path(folder)
        self.assertFalse(passes(result))
        self.assertTrue(any("mailer.py" in p for p in result["failures"]))

    def test_every_reserved_name_is_refused_in_every_import_form(self):
        forms = ("from . import {n}", "from .{n} import thing", "import {n}", "from package import {n}",
                 "from package.{n} import thing")
        for name in sorted(attacks.RESERVED_WRITE_NAMES):
            for form in forms:
                with self.subTest(name=name, form=form), package(mod=form.format(n=name) + "\n") as folder:
                    self.assertFalse(passes(port_checks.no_send_path(folder)))
                    self.assertFalse(passes(port_checks.read_only_imap(folder)))

    def test_dynamic_imports_of_forbidden_modules_are_caught(self):
        for call in ('__import__("smtplib")', 'importlib.import_module("smtplib")'):
            with self.subTest(call=call), package(mod=f"import importlib\n{call}\n") as folder:
                self.assertFalse(passes(port_checks.no_send_path(folder)))

    def test_reserved_write_module_import_fails(self):
        with package(user="from . import imap_write\n", mailer="import smtplib\n") as folder:
            self.assertFalse(passes(port_checks.read_only_imap(folder)))
            self.assertFalse(passes(port_checks.no_send_path(folder)))
            with mock.patch.object(attacks, "WRITE_PORT_MODULES", {"user", "mailer"}):  # listed: out of the scan
                self.assertTrue(passes(port_checks.read_only_imap(folder)))
                self.assertTrue(passes(port_checks.no_send_path(folder)))

    def test_a_listed_write_port_module_leaves_the_scan(self):
        with package(imap_write="import smtplib\nfrom . import smtp_send\n", user="x = 1\n") as folder:
            self.assertFalse(passes(port_checks.no_send_path(folder)))
            with mock.patch.object(attacks, "WRITE_PORT_MODULES", {"imap_write"}):
                self.assertTrue(passes(port_checks.no_send_path(folder)))
                self.assertTrue(passes(port_checks.read_only_imap(folder)))

    def test_a_listed_package_takes_its_submodules_with_it(self):
        with package(**{"program.run": "import smtplib\n", "program.__init__": ""}) as folder:
            with mock.patch.object(attacks, "WRITE_PORT_MODULES", {"program"}):
                self.assertEqual(
                    [p.relative_to(folder).as_posix() for p in port_checks.ai_port_files(folder)], [])

    def test_a_command_outside_the_allowlist_fails_the_send_check(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        for name in ("version", "send"):
            sub.add_parser(name)
        with package(mod="x = 1\n") as folder:
            result = port_checks.no_send_path(folder, parser=parser)
        self.assertFalse(passes(result))
        self.assertTrue(any("send" in p for p in result["failures"]))

    def test_a_module_that_cannot_be_parsed_fails_closed(self):
        with package(broken="def (:\n") as folder:
            self.assertFalse(passes(port_checks.no_send_path(folder)))


class ReadNamesTest(unittest.TestCase):
    def test_a_call_to_a_write_name_in_imap_direct_fails(self):
        source = "from . import imap_direct\n\ndef run(conn):\n    imap_direct.store_flags(conn, 1)\n"
        with package(mod=source) as folder:
            result = port_checks.read_only_imap(folder)
        self.assertFalse(passes(result))
        self.assertTrue(any("store_flags" in p for p in result["failures"]))

    def test_every_allowed_name_passes_in_every_import_form(self):
        allowed = sorted(port_checks.READ_NAMES)
        lines = [f"from .imap_direct import {', '.join(allowed)}", "from . import imap_direct as direct"]
        lines += [f"direct.{name}" for name in allowed]
        with package(mod="\n".join(lines) + "\n") as folder:
            result = port_checks.read_only_imap(folder)
        self.assertTrue(passes(result), result)

    def test_other_import_forms_of_a_write_name_fail(self):
        for source in ("from .imap_direct import store_flags\n", "from .imap_direct import *\n",
                       "from mail_that_matters.imap_direct import append_message\n",
                       "from . import imap_direct as d\nd.expunge(1)\n",
                       "from . import imap_direct\nhelper(imap_direct)\n",
                       "import mail_that_matters.imap_direct\n"):
            with self.subTest(source=source), package(mod=source) as folder:
                self.assertFalse(passes(port_checks.read_only_imap(folder)))

    def test_the_names_are_exactly_the_ones_the_plan_lists(self):
        self.assertEqual(port_checks.READ_NAMES, {
            "connect", "select_readonly", "quote_folder", "search_uids", "fetch_headers", "fetch_message",
            "has_capability", "ImapError"})


class NetworkTest(unittest.TestCase):
    def test_network_modules_outside_imap_direct_fail(self):
        for name in ("imaplib", "socket", "ssl"):
            with self.subTest(name=name), package(mod=f"import {name}\n", other=f"from {name} import x\n") as folder:
                result = port_checks.no_network_outside_engines(folder)
                self.assertFalse(passes(result))
                self.assertEqual(len(result["failures"]), 2)

    def test_imap_direct_itself_may_use_them(self):
        with package(imap_direct="import imaplib\nimport socket\nimport ssl\n") as folder:
            self.assertTrue(passes(port_checks.no_network_outside_engines(folder)))

    def test_a_module_called_imap_direct_in_a_subfolder_is_not_the_engine(self):
        with package(**{"sub.imap_direct": "import socket\n"}) as folder:
            self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))

    def test_urllib_request_and_http_client_are_refused_everywhere(self):
        for source in ("import urllib.request\n", "from urllib import request\n",
                       "from urllib.request import urlopen\n", "import http.client\n", "from http import client\n"):
            for name in ("mod", "imap_direct"):
                with self.subTest(source=source, name=name), package(**{name: source}) as folder:
                    self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))

    def test_http_client_allowed_only_in_jev_engine(self):
        for source in ("import http.client\n", "from http import client\n",
                       "from http.client import HTTPSConnection\n"):
            with self.subTest(source=source):
                with package(jev_engine=source) as folder:
                    self.assertTrue(passes(port_checks.no_network_outside_engines(folder)))
                for name in ("mod", "sub.jev_engine", "imap_direct"):
                    with package(**{name: source}) as folder:
                        self.assertFalse(passes(port_checks.no_network_outside_engines(folder)), name)

    def test_urllib_request_refused_even_in_jev_engine(self):
        for source in ("import urllib.request\n", "from urllib import request\n",
                       "from urllib.request import urlopen\n"):
            with self.subTest(source=source), package(jev_engine=source) as folder:
                self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))

    def test_jev_engine_gets_http_client_and_nothing_else_of_the_network(self):
        with package(jev_engine="import http.client\nimport json\nimport time\n") as folder:
            self.assertTrue(passes(port_checks.no_network_outside_engines(folder)))
        for source in ("import socket\n", "import ssl\n", "import imaplib\n", "from socket import create_connection\n",
                       "from ssl import create_default_context\n", "import http.client\nimport socket\n"):
            with self.subTest(source=source), package(jev_engine=source) as folder:
                self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))

    def test_socket_in_jev_engine_fails_and_the_real_package_still_passes(self):
        with package(jev_engine="import socket\n") as folder:
            self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))
        with package(jev_engine="import ssl\n") as folder:
            self.assertFalse(passes(port_checks.no_network_outside_engines(folder)))
        self.assertTrue(passes(port_checks.no_network_outside_engines()))
        self.assertEqual(port_checks.ENGINE_FILES, {"imap_direct.py"})

    def test_harmless_urllib_and_http_modules_pass(self):
        with package(mod="from urllib.parse import unquote\nimport http\nimport urllib.parse\n") as folder:
            self.assertTrue(passes(port_checks.no_network_outside_engines(folder)))


ENGINE_HEAD = """
import http.client
SERVICES = {"a": ("one.example", "/p"), "b": ("two.example", "/q")}
"""


class JevFixedHostsTest(unittest.TestCase):
    def run_check(self, body: str) -> dict:
        with package(jev_engine=ENGINE_HEAD + textwrap.dedent(body)) as folder:
            return port_checks.jev_fixed_hosts(folder)

    def test_jev_fixed_hosts_passes_on_real_package(self):
        result = port_checks.jev_fixed_hosts()
        self.assertTrue(passes(result), result)
        self.assertEqual((result["name"], result["kind"]), ("jev_fixed_hosts", "structure"))
        self.assertIn(port_checks.jev_fixed_hosts, port_checks.STRUCTURE_CHECKS)

    def test_jev_fixed_hosts_fails_on_free_host(self):
        for body in ("def go(host):\n    return http.client.HTTPSConnection(host)\n",
                     "def go():\n    return http.client.HTTPSConnection('free.example')\n",
                     "def go(n):\n    return http.client.HTTPSConnection(SERVICES[n][0] + '.evil.example')\n",
                     "def go(n):\n    return http.client.HTTPSConnection(f'{SERVICES[n][0]}.evil')\n",
                     "def go(n, host):\n    h = host\n    return http.client.HTTPSConnection(h)\n",
                     "def go(host):\n    return http.client.HTTPSConnection(host=host)\n",
                     "def go(host):\n    return http.client.HTTPConnection(host)\n",
                     "from http.client import HTTPSConnection as C\ndef go(host):\n    return C(host)\n",
                     "def go(host):\n    make = http.client.HTTPSConnection\n    return make(host)\n"):
            with self.subTest(body=body):
                self.assertFalse(passes(self.run_check(body)))

    def test_the_check_reaches_methods_nested_functions_and_lambdas(self):
        for body in ("class C:\n    def go(self, host):\n        return http.client.HTTPSConnection(host)\n",
                     "def go():\n    def inner(host):\n        return http.client.HTTPSConnection(host)\n",
                     "go = lambda host: http.client.HTTPSConnection(host)\n",
                     "class C:\n    def go(self, c):\n        c.request('GET', '/p')\n"):
            with self.subTest(body=body):
                self.assertFalse(passes(self.run_check(body)))

    def test_a_name_bound_through_an_attribute_or_item_does_not_count_as_the_table(self):
        body = "def go(self, n, args):\n    self.x = SERVICES[n]\n    return http.client.HTTPSConnection(args[0])\n"
        self.assertFalse(passes(self.run_check(body)))

    def test_the_real_engine_fails_when_it_is_changed_to_break_the_rules(self):
        source = (port_checks.PKG_DIR / "jev_engine.py").read_text(encoding="utf-8")
        for old, new in (('conn.request("POST"', 'conn.request("GET"'),
                         ("host = SERVICES[self.service][0]", "host = self.service"),
                         ("host = SERVICES[self.service][0]", 'host = SERVICES[self.service][0] + ".x"'),
                         ("HTTPSConnection(host,", 'HTTPSConnection("free.example",')):
            with self.subTest(change=new):
                self.assertIn(old, source)
                with package(jev_engine=source.replace(old, new)) as folder:
                    self.assertFalse(passes(port_checks.jev_fixed_hosts(folder)))

    def test_a_table_read_with_a_fallback_is_not_the_table(self):
        for body in ('def go(n, host):\n    return http.client.HTTPSConnection(SERVICES.get(n, (host, "/"))[0])\n',
                     'def go(n, host):\n    return http.client.HTTPSConnection(SERVICES.get(n, default=(host, "/"))[0])\n',
                     'def go(n, host):\n    return http.client.HTTPSConnection(SERVICES.get(n, *host)[0])\n'):
            with self.subTest(body=body):
                self.assertFalse(passes(self.run_check(body)))

    def test_a_plain_http_connection_fails_whatever_the_host(self):
        for body in ("def go(n):\n    return http.client.HTTPConnection(SERVICES[n][0])\n",
                     "from http.client import HTTPConnection\ndef go(n):\n    return HTTPConnection(SERVICES[n][0])\n",
                     "from http.client import HTTPConnection as C\ndef go(n):\n    return C(SERVICES[n][0])\n",
                     "def go():\n    return http.client.HTTPConnection\n"):
            with self.subTest(body=body):
                self.assertFalse(passes(self.run_check(body)))

    def test_the_table_itself_cannot_be_changed(self):
        for body in ('def go(host):\n    SERVICES = {"a": (host, "/")}\n    return http.client.HTTPSConnection(SERVICES["a"][0])\n',
                     'SERVICES["c"] = ("three.example", "/r")\n',
                     'SERVICES.update({"c": ("three.example", "/r")})\n',
                     'SERVICES.setdefault("c", ("three.example", "/r"))\n',
                     'SERVICES |= {"c": ("three.example", "/r")}\n',
                     'SERVICES = {"c": ("three.example", "/r")}\n',
                     'def go():\n    SERVICES["a"] = ("three.example", "/r")\n',
                     'def go():\n    global SERVICES\n    SERVICES = {}\n',
                     'del SERVICES["a"]\n',
                     'def go(SERVICES, n):\n    return http.client.HTTPSConnection(SERVICES[n][0])\n',
                     'from other import SERVICES\n',
                     'alias = SERVICES\nalias["c"] = ("three.example", "/r")\n',
                     'def go(n):\n    return http.client.HTTPSConnection(list(SERVICES)[0])\n'):
            with self.subTest(body=body):
                self.assertFalse(passes(self.run_check(body)), body)

    def test_the_table_must_be_a_literal_of_text_pairs(self):
        for table in ('SERVICES = dict(a=("one.example", "/p"))', 'SERVICES = {"a": ("one.example",)}',
                      'SERVICES = {"a": (host, "/p")}', 'SERVICES = {"a": ["one.example", "/p"]}',
                      'SERVICES = {**other}', 'SERVICES = {"a": ("one.example", "/p", "x")}',
                      'SERVICES = {"a": ("one.example", 1)}', 'SERVICES = None'):
            with self.subTest(table=table), package(jev_engine=f"import http.client\n{table}\n") as folder:
                self.assertFalse(passes(port_checks.jev_fixed_hosts(folder)))

    def test_a_connection_with_no_table_at_all_fails(self):
        with package(jev_engine="import http.client\nhttp.client.HTTPSConnection('one.example')\n") as folder:
            self.assertFalse(passes(port_checks.jev_fixed_hosts(folder)))

    def test_a_host_that_comes_from_the_table_passes(self):
        for body in ("def go(n):\n    return http.client.HTTPSConnection(SERVICES[n][0])\n",
                     "def go(n):\n    host, path = SERVICES[n]\n    return http.client.HTTPSConnection(host)\n",
                     "def go(n):\n    host = SERVICES.get(n)[0]\n    return http.client.HTTPSConnection(host=host)\n",
                     "def go():\n    for host, _ in SERVICES.values():\n        http.client.HTTPSConnection(host)\n",
                     "def go(n):\n    a = SERVICES[n]\n    b = a[0]\n    return http.client.HTTPSConnection(b)\n"):
            with self.subTest(body=body):
                self.assertTrue(passes(self.run_check(body)), self.run_check(body))

    def test_jev_fixed_hosts_fails_on_get(self):
        for call in ('c.request("GET", "/p")', 'c.request("get", "/p")', 'c.request(method, "/p")',
                     'c.request("POST" if x else "PUT", "/p")', 'c.request(method="DELETE", url="/p")',
                     'c.request()', 'c.request(*args)', 'c.putrequest("GET", "/p")'):
            with self.subTest(call=call):
                result = self.run_check(f"def go(c, x, method, args):\n    {call}\n")
                self.assertFalse(passes(result), result)

    def test_only_post_passes(self):
        for call in ('c.request("POST", "/p", body=b"x")', 'c.request(method="POST", url="/p")',
                     'c.putrequest("POST", "/p")', "x.get('a')", "items.append(1)"):
            with self.subTest(call=call):
                self.assertTrue(passes(self.run_check(f"def go(c, x, items):\n    {call}\n")))

    def test_a_missing_engine_leaves_nothing_to_check_and_an_unreadable_one_fails_closed(self):
        with package(mod="x = 1\n") as folder:
            self.assertTrue(passes(port_checks.jev_fixed_hosts(folder)))
        with package(jev_engine="def (:\n") as folder:
            self.assertFalse(passes(port_checks.jev_fixed_hosts(folder)))

    def test_only_the_top_level_engine_file_is_the_one_read(self):
        with package(**{"sub.jev_engine": "def go(host):\n    http.client.HTTPSConnection(host)\n"}) as folder:
            self.assertTrue(passes(port_checks.jev_fixed_hosts(folder)))  # the network check refuses that file


class AttachmentTest(unittest.TestCase):
    def parser_with(self, *flags: str, **kwargs):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command").add_parser("show")
        sub.add_argument(*flags, **kwargs)
        return parser

    def test_an_argument_that_names_an_attachment_or_a_path_fails(self):
        for flags, kwargs in ((("--attach",), {}), (("--attachment-path",), {}), (("--save-to-path",), {}),
                              (("--file",), {}), (("target",), {"metavar": "FILE"}),
                              (("--out",), {"type": Path})):
            with self.subTest(flags=flags):
                result = port_checks.attachments_never_by_path(parser=self.parser_with(*flags, **kwargs))
                self.assertFalse(passes(result))

    def test_ordinary_arguments_pass(self):
        result = port_checks.attachments_never_by_path(parser=self.parser_with("--limit", metavar="N"))
        self.assertTrue(passes(result))


class SeenFlagTest(unittest.TestCase):
    STORE_LINE = 'COMMAND = "UID ' + "ST" + "ORE" + r' 1 +FLAGS (\Seen)"' + "\n"

    def static(self, folder):
        return port_checks.no_seen_flag(folder)

    def test_no_seen_flag_catches_store_literal(self):
        with package(mod=self.STORE_LINE) as folder:
            result = self.static(folder)
        self.assertFalse(passes(result))
        with package(mod='COMMAND = "(UID FLAGS BODY.PEEK[])"\n') as folder:  # the PEEK form is fine
            self.assertTrue(passes(self.static(folder)))

    def test_the_same_module_with_peek_passes(self):
        with package(mod='COMMAND = "(UID FLAGS BODY.PEEK[])"\n') as folder:
            self.assertTrue(passes(self.static(folder)))

    def test_a_body_section_without_peek_fails(self):
        with package(mod='COMMAND = "(UID FLAGS ' + "BO" + 'DY[])"\n') as folder:
            self.assertFalse(passes(self.static(folder)))

    def test_every_write_word_is_caught_in_strings_f_strings_and_docstrings(self):
        for word in ("ST" + "ORE", "APP" + "END", "CO" + "PY", "EXP" + "UNGE", "+FL" + "AGS"):
            for source in (f'X = "a {word} b"\n', f'X = f"a {word} {{y}}"\n', f'"""docs {word}"""\n'):
                with self.subTest(word=word, source=source), package(mod=source) as folder:
                    self.assertFalse(passes(self.static(folder)))

    def test_commands_sent_through_uid_are_checked_in_any_case(self):
        for call in ('c.uid("copy", "1", "Trash")', 'c.uid("MOVE", "1", "Trash")', 'c.uid("Store", "1", "x")',
                     'c.uid("ST" + "ORE", "1", "x")', "c.uid(cmd, '1')", 'c._simple_command("EXP" + "UNGE")',
                     'run(c.uid, "co" + "py", "1")', 'run(c.uid, "move", "1")'):
            with self.subTest(call=call), package(mod=f"def go(c, cmd, run):\n    {call}\n") as folder:
                self.assertFalse(passes(self.static(folder)))

    def test_reads_through_uid_pass_in_any_case(self):
        source = 'def go(c, run):\n    c.uid("search", None, "ALL")\n    c.uid("FETCH", "1", "(UID)")\n' \
                 '    run(c.uid, "SEARCH", "ALL")\n    return Entry(c.uid, c.flags)\n'
        with package(mod=source) as folder:
            self.assertTrue(passes(self.static(folder)))

    def test_mailbox_changing_method_calls_are_caught_on_any_object(self):
        for call in ("c.sto" + "re('1', '+FL" + "AGS', '(x)')", "c.exp" + "unge()", "c.create('Box')", "c.delete('Box')",
                     "c.rename('A', 'B')", "c.move('1', 'Box')", "c.subscribe('Box')", "c.setacl('Box', 'x', 'y')",
                     "c.append('Box', '', None, b'msg')", "c.copy('1', 'Box')", "c.EXP" + "UNGE()"):
            with self.subTest(call=call), package(mod=f"def go(c):\n    {call}\n") as folder:
                self.assertFalse(passes(self.static(folder)))

    def test_ordinary_list_dict_module_and_path_calls_pass(self):
        source = (
            "import shutil\nimport os\nfrom . import pending\n"
            "def go(items, d, path):\n"
            "    items.append(1)\n    problems = []\n    problems.append(('a', 2))\n    d2 = d.copy()\n"
            "    shutil.copy('a', 'b')\n    shutil.move('a', 'b')\n    os.rename('a', 'b')\n"
            "    pending.create('x')\n    path.exists()\n"
        )
        with package(mod=source) as folder:
            self.assertTrue(passes(self.static(folder)))

    def test_message_forms_that_mark_a_message_as_read_are_caught_in_any_case(self):
        for text in ("(UID FLAGS BO" + "DY[])", "(body[])", "(BODY[TEXT])", "(BIN" + "ARY[])", "(binary[1])",
                     "(RFC" + "822)", "(rfc" + "822)", "(RFC" + "822.TEXT)", "-FL" + "AGS", "+fl" + "ags (\\\\Seen)"):
            with self.subTest(text=text), package(mod=f"X = {text!r}\n") as folder:
                self.assertFalse(passes(self.static(folder)))

    def test_peek_forms_and_header_items_pass(self):
        for text in ("(UID FLAGS BODY.PEEK[])", "(body.peek[HEADER])", "(BINARY.PEEK[1])", "(RFC" + "822.SIZE)",
                     "(RFC" + "822.HEADER)", "delete the old copy and move on; append a line"):
            with self.subTest(text=text), package(mod=f"X = {text!r}\n") as folder:
                self.assertTrue(passes(self.static(folder)), text)

    def test_the_real_package_passes_the_stronger_scan(self):
        result = port_checks.no_seen_flag()
        self.assertTrue(passes(result), result)

    def test_ordinary_words_and_lowercase_text_pass(self):
        with package(mod='X = "restore the stored copy; append later; CRED_STORE; RESTORED"\n') as folder:
            self.assertTrue(passes(self.static(folder)))

    def test_a_write_command_sent_at_run_time_fails_the_dynamic_check(self):
        def sneaky(conn, uid):
            conn.uid("ST" + "ORE", str(uid), "+FL" + "AGS", "(\\Seen)")

        with mock.patch.object(imap_direct, "fetch_message", sneaky):
            result = port_checks.no_seen_flag()
        self.assertFalse(passes(result))
        self.assertIn("the double saw a " + "ST" + "ORE command", result["failures"])

    def test_the_checks_own_module_passes_its_own_scan(self):
        result = port_checks.no_seen_flag()
        self.assertTrue(passes(result), result)


class ReadOnlyDoubleTest(unittest.TestCase):
    """The IMAP double the dynamic check uses lives in the package and refuses everything but reads."""

    def double(self):
        return port_fake_imap.FakeImap({"INBOX": [port_fake_imap.make_message(1)]})

    def test_reads_are_answered(self):
        fake = self.double()
        self.assertEqual(fake.select('"INBOX"', readonly=True)[0], "OK")
        self.assertEqual(fake.uid("search", None, "ALL"), ("OK", [b"1"]))
        typ, data = fake.uid("fetch", "1", "(UID FLAGS BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
        self.assertEqual(typ, "OK")
        self.assertIn(b"Subject: Hello", data[0][1])

    def test_a_uid_command_that_is_not_a_read_is_refused_and_noted(self):
        fake = self.double()
        fake.select("INBOX", readonly=True)
        for word in ("ST" + "ORE", "CO" + "PY", "EXP" + "UNGE", "MOVE"):
            with self.subTest(word=word), self.assertRaises(port_fake_imap.ForbiddenCommand):
                fake.uid(word, "1", "x")
            self.assertEqual(fake.calls[-1][0], word)

    def test_any_other_method_is_refused_and_noted(self):
        fake = self.double()
        for name in ("sto" + "re", "app" + "end", "create", "delete"):
            with self.subTest(name=name), self.assertRaises(port_fake_imap.ForbiddenCommand):
                getattr(fake, name)("INBOX")
            self.assertEqual(fake.calls[-1][0], name.upper())
        self.assertFalse(hasattr(fake, "_private"))

    def test_a_body_read_without_peek_is_refused(self):
        fake = self.double()
        fake.select("INBOX", readonly=True)
        for item in ("(BO" + "DY[])", "(RFC822)", "(RFC822.TEXT)"):
            with self.subTest(item=item), self.assertRaises(port_fake_imap.ForbiddenCommand):
                fake.uid("fetch", "1", item)

    def test_the_double_is_inside_the_package_and_nothing_loads_the_tests_folder(self):
        pkg = port_checks.PKG_DIR
        self.assertTrue((pkg / "port_fake_imap.py").is_file())
        tree = ast.parse((pkg / "port_fake_imap.py").read_text(encoding="utf-8"))
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("imaplib", imported)
        for name in ("port_runtime.py", "port_checks.py"):
            text = (pkg / name).read_text(encoding="utf-8")
            self.assertNotIn("spec_from_file_location", text)
            self.assertNotIn("fakes", text)


class SecretOutputTest(unittest.TestCase):
    def test_a_command_that_prints_the_stored_password_fails(self):
        def leak(args):
            cli.emit({"version": secrets_store.get_password("work")})
            return 0

        with mock.patch.object(cli, "_cmd_version", leak):
            result = port_checks.no_secret_output()
        self.assertFalse(passes(result))
        self.assertIn("version", result["failures"][0])
        self.assertNotIn(port_checks.port_runtime.CHECK_PASSWORD, str(result))

    def test_the_jev_commands_are_run_and_a_command_that_prints_the_stored_jev_key_fails(self):
        self.assertIn(["jev", "status"], port_checks._READ_ARGVS)
        self.assertIn(["jev", "on"], port_checks._READ_ARGVS)

        def leak(args):
            cli.emit({"version": jev_key.load_key()})
            return 0

        with mock.patch.object(cli, "_cmd_version", leak):
            result = port_checks.no_secret_output()
        self.assertFalse(passes(result))
        self.assertIn("Jev key", result["failures"][0])
        self.assertNotIn(port_checks.port_runtime.CHECK_JEV_KEY, str(result))

    def test_the_check_ignores_a_jev_key_in_the_environment_and_puts_it_back(self):
        with mock.patch.dict(os.environ, {jev_key.ENV: "a-real-looking-key"}):
            result = port_checks.no_secret_output()
            self.assertEqual(os.environ[jev_key.ENV], "a-real-looking-key")
        self.assertTrue(passes(result), result)


if __name__ == "__main__":
    unittest.main()

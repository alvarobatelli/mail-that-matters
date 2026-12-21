import json
import os
import tempfile
import unittest
from unittest import mock

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import config, paths


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {paths.HOME_ENV: self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_config_is_empty(self):
        cfg = config.load()
        self.assertEqual(cfg.accounts, {})
        self.assertEqual(cfg.packs, ["essenciais"])
        self.assertIsNone(cfg.language)

    def test_config_roundtrip(self):
        acct = config.Account(
            name="work",
            email="me@example.com",
            imap_host="imap.example.com",
            folders=["INBOX", "Clients"],
            authserv_ids=["mx.example.com"],
        )
        config.save(config.Config(accounts={"work": acct}, packs=["a", "b"], language="pt"))
        raw = json.loads((paths.config_dir() / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 1)
        loaded = config.load()
        self.assertEqual(loaded.accounts["work"], acct)
        self.assertEqual(loaded.packs, ["a", "b"])
        self.assertEqual(loaded.language, "pt")

    def test_save_leaves_no_temp_files(self):
        config.save(config.Config(accounts={}))
        names = sorted(p.name for p in paths.config_dir().iterdir())
        self.assertEqual(names, ["config.json"])

    def test_config_round_trip_keeps_jev_flag(self):
        on = config.Account(name="work", email="me@example.com", imap_host="imap.example.com", jev=True)
        off = config.Account(name="home", email="me@example.org", imap_host="imap.example.org")
        self.assertFalse(off.jev)
        config.save(config.Config(accounts={"work": on, "home": off}))
        raw = json.loads((paths.config_dir() / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((raw["accounts"]["work"]["jev"], raw["accounts"]["home"]["jev"]), (True, False))
        loaded = config.load()
        self.assertEqual((loaded.accounts["work"].jev, loaded.accounts["home"].jev), (True, False))
        self.assertEqual(loaded.accounts["work"], on)

    def test_a_config_written_before_the_jev_flag_loads_with_it_off(self):
        body = {"schema": 1, "accounts": {"work": {"email": "me@example.com", "imap_host": "h"}}}
        (paths.config_dir() / "config.json").write_text(json.dumps(body), encoding="utf-8")
        self.assertFalse(config.load().accounts["work"].jev)

    def test_the_jev_flag_must_be_true_or_false(self):
        for bad in ("yes", 1, None):
            with self.assertRaises(ValueError):
                config.Account(name="x", email="x@example.com", imap_host="h", jev=bad)
        body = {"schema": 1, "accounts": {"work": {"email": "me@example.com", "imap_host": "h", "jev": "yes"}}}
        (paths.config_dir() / "config.json").write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load()

    def test_unknown_engine_rejected(self):
        with self.assertRaises(ValueError):
            config.Account(
                name="x", email="x@example.com", imap_host="h", engine="pop3"
            )

    def test_unknown_smtp_security_rejected(self):
        with self.assertRaises(ValueError):
            config.Account(
                name="x", email="x@example.com", imap_host="h", smtp_security="none"
            )

    def test_demo_engine_is_not_saved_for_a_user_account(self):
        demo = config.Account(
            name="demo", email="demo@example.com", imap_host="h", engine="demo"
        )
        with self.assertRaises(config.ConfigError):
            config.save(config.Config(accounts={"demo": demo}))

    def test_demo_engine_is_not_loaded_for_a_user_account(self):
        path = paths.config_dir() / "config.json"
        path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "accounts": {
                        "demo": {
                            "email": "d@example.com",
                            "imap_host": "h",
                            "engine": "demo",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaises(config.ConfigError):
            config.load()

    def test_broken_or_foreign_file_raises_config_error(self):
        path = paths.config_dir() / "config.json"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load()
        path.write_text(json.dumps({"schema": 2}), encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load()

    def test_account_write_flags_default_false(self):
        acct = config.Account(name="a", email="a@example.com", imap_host="h")
        self.assertIs(acct.allow_write, False)
        self.assertIs(acct.allow_send, False)
        self.assertEqual(acct.smtp_port, 587)
        self.assertEqual(acct.smtp_security, "starttls")
        self.assertEqual(acct.special_folders, {})
        self.assertEqual(acct.folders, ["INBOX"])
        self.assertEqual(acct.imap_port, 993)
        self.assertEqual(acct.engine, config.DEFAULT_ENGINE)

    def test_mutable_defaults_are_not_shared(self):
        one = config.Account(name="a", email="a@example.com", imap_host="h")
        two = config.Account(name="b", email="b@example.com", imap_host="h")
        one.folders.append("X")
        one.special_folders["sent"] = "Sent"
        self.assertEqual(two.folders, ["INBOX"])
        self.assertEqual(two.special_folders, {})

    def test_write_fields_survive_roundtrip(self):
        acct = config.Account(
            name="a",
            email="a@example.com",
            imap_host="h",
            allow_write=True,
            allow_send=True,
            display_name="Ana Example",
            smtp_host="smtp.example.com",
            smtp_port=465,
            smtp_security="ssl",
            special_folders={"drafts": "Drafts", "sent": "Sent"},
        )
        config.save(config.Config(accounts={"a": acct}))
        self.assertEqual(config.load().accounts["a"], acct)

    def test_load_account_missing_raises(self):
        with self.assertRaises(config.ConfigError) as ctx:
            config.load_account("ghost")
        self.assertIn("ghost", str(ctx.exception))
        self.assertIn("accounts add ghost --email", str(ctx.exception))

    def test_load_account_returns_saved_account(self):
        acct = config.Account(name="a", email="a@example.com", imap_host="h")
        config.save(config.Config(accounts={"a": acct}))
        self.assertEqual(config.load_account("a"), acct)

    def test_guess_imap_host_gmail(self):
        self.assertEqual(config.guess_imap_host("me@gmail.com"), "imap.gmail.com")
        self.assertEqual(config.guess_imap_host("Me@GoogleMail.com"), "imap.gmail.com")
        self.assertEqual(config.guess_imap_host("me@yahoo.com.br"), "imap.mail.yahoo.com")
        self.assertEqual(config.guess_imap_host("me@icloud.com"), "imap.mail.me.com")

    def test_guess_imap_host_outlook_is_none(self):
        for domain in ("outlook.com", "hotmail.com", "live.com"):
            self.assertIsNone(config.guess_imap_host(f"me@{domain}"))

    def test_guess_imap_host_unknown_or_malformed_is_none(self):
        self.assertIsNone(config.guess_imap_host("me@example.org"))
        self.assertIsNone(config.guess_imap_host("not-an-address"))

    def test_authserv_suffix_match_in_map(self):
        acct = config.Account(
            name="o", email="o@example.com", imap_host="outlook.office365.com"
        )
        self.assertEqual(config.authserv_ids_for(acct), [".outlook.com"])
        gmail = config.Account(name="g", email="g@example.com", imap_host="imap.gmail.com")
        self.assertEqual(config.authserv_ids_for(gmail), ["mx.google.com"])

    def test_authserv_account_value_wins_and_unknown_is_empty(self):
        own = config.Account(
            name="o",
            email="o@example.com",
            imap_host="imap.gmail.com",
            authserv_ids=["mx.example.net"],
        )
        self.assertEqual(config.authserv_ids_for(own), ["mx.example.net"])
        other = config.Account(name="p", email="p@example.com", imap_host="mail.example.org")
        self.assertEqual(config.authserv_ids_for(other), [])


    def _write_raw_account(self, **overrides):
        entry = {"email": "w@example.com", "imap_host": "imap.example.com"}
        entry.update(overrides)
        path = paths.config_dir() / "config.json"
        path.write_text(
            json.dumps({"schema": 1, "accounts": {"work": entry}}), encoding="utf-8"
        )

    def test_string_false_flag_in_file_is_rejected(self):
        self._write_raw_account(allow_write="false")
        with self.assertRaises(config.ConfigError) as ctx:
            config.load()
        self.assertIn("work", str(ctx.exception))
        self.assertIn("allow_write", str(ctx.exception))

    def test_wrongly_typed_values_in_file_are_rejected(self):
        bad = {
            "allow_send": "yes",
            "allow_write": 1,
            "imap_port": "993",
            "imap_port ": True,
            "smtp_port": 587.5,
            "folders": "INBOX",
            "authserv_ids": [1],
            "special_folders": {"drafts": 1},
            "special_folders ": {"trash": "Trash"},
            "special_folders  ": ["Drafts"],
            "display_name": 5,
            "smtp_host": ["smtp.example.com"],
            "email": 5,
            "imap_host": ["h"],
            "engine": ["imap"],
            "smtp_security": 5,
        }
        for key, value in bad.items():
            field_name = key.strip()
            with self.subTest(field=field_name, value=value):
                self._write_raw_account(**{field_name: value})
                with self.assertRaises(config.ConfigError) as ctx:
                    config.load()
                self.assertIn("work", str(ctx.exception))
                self.assertIn(field_name, str(ctx.exception))

    def test_account_constructor_checks_types(self):
        with self.assertRaises(ValueError):
            config.Account(name="a", email="a@example.com", imap_host="h", allow_write="false")
        with self.assertRaises(ValueError):
            config.Account(name="a", email="a@example.com", imap_host="h", imap_port=True)

    def test_none_is_allowed_where_the_field_is_optional(self):
        self._write_raw_account(display_name=None, smtp_host=None)
        acct = config.load().accounts["work"]
        self.assertIsNone(acct.display_name)
        self.assertIsNone(acct.smtp_host)

    def test_save_catches_a_field_changed_after_construction(self):
        acct = config.Account(name="a", email="a@example.com", imap_host="h")
        acct.allow_write = "false"
        with self.assertRaises(config.ConfigError) as ctx:
            config.save(config.Config(accounts={"a": acct}))
        self.assertIn("allow_write", str(ctx.exception))
        self.assertFalse((paths.config_dir() / "config.json").exists())

    def test_unusable_account_names_are_rejected_on_load_and_save(self):
        bad = ["", ".", "..", "../x", "a/b", "a\\b", "c:x", "a b", "x.", "CON", "con",
               "nul.txt", "Com1", "LPT9.log", "aux.", "caf\u00e9"]
        for name in bad:
            with self.subTest(name=name):
                acct = config.Account(name=name, email="a@example.com", imap_host="h")
                with self.assertRaises(config.ConfigError) as ctx:
                    config.save(config.Config(accounts={name: acct}))
                self.assertIn(f"'{name}' is not a usable account name", str(ctx.exception))
                path = paths.config_dir() / "config.json"
                path.write_text(
                    json.dumps(
                        {
                            "schema": 1,
                            "accounts": {
                                name: {"email": "a@example.com", "imap_host": "h"}
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(config.ConfigError) as ctx:
                    config.load()
                self.assertIn(f"'{name}' is not a usable account name", str(ctx.exception))

    def test_ordinary_account_names_are_accepted(self):
        for name in ("work", "my-mail_2", "a.b", "Ana.Example", "console", "com10", "lpt0"):
            with self.subTest(name=name):
                acct = config.Account(name=name, email="a@example.com", imap_host="h")
                config.save(config.Config(accounts={name: acct}))
                self.assertEqual(config.load().accounts[name], acct)

    def _accounts(self, *names):
        return {
            n: config.Account(name=n, email="a@example.com", imap_host="h") for n in names
        }

    def test_accounts_sharing_an_env_name_are_refused_on_save(self):
        for first, second in (("a.b", "a_b"), ("Work", "work"), ("a-b", "a.b")):
            with self.subTest(pair=(first, second)):
                cfg = config.Config(accounts=self._accounts(first, second))
                with self.assertRaises(config.ConfigError) as ctx:
                    config.save(cfg)
                text = str(ctx.exception)
                self.assertIn(f"'{first}'", text)
                self.assertIn(f"'{second}'", text)
                self.assertIn("share the environment variable MTM_SECRET_", text)
                self.assertIn("rename one", text)
                self.assertFalse((paths.config_dir() / "config.json").exists())

    def test_env_clash_message_is_plain(self):
        cfg = config.Config(accounts=self._accounts("a.b", "a_b"))
        with self.assertRaises(config.ConfigError) as ctx:
            config.save(cfg)
        self.assertEqual(
            str(ctx.exception),
            "accounts 'a.b' and 'a_b' would share the environment variable "
            "MTM_SECRET_A_B; rename one",
        )

    def test_accounts_sharing_an_env_name_are_refused_on_load(self):
        entry = {"email": "a@example.com", "imap_host": "h"}
        (paths.config_dir() / "config.json").write_text(
            json.dumps({"schema": 1, "accounts": {"Work": entry, "work": dict(entry)}}),
            encoding="utf-8",
        )
        with self.assertRaises(config.ConfigError) as ctx:
            config.load()
        self.assertIn("'Work'", str(ctx.exception))
        self.assertIn("'work'", str(ctx.exception))
        with self.assertRaises(config.ConfigError):
            config.load_account("work")

    def test_distinct_env_names_still_coexist(self):
        cfg = config.Config(accounts=self._accounts("a.b", "a-c", "work", "work2"))
        config.save(cfg)
        self.assertEqual(set(config.load().accounts), {"a.b", "a-c", "work", "work2"})

    def test_config_with_a_utf8_bom_loads(self):
        body = json.dumps(
            {"schema": 1, "accounts": {"w": {"email": "w@example.com", "imap_host": "h"}}}
        )
        (paths.config_dir() / "config.json").write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
        self.assertEqual(config.load().accounts["w"].email, "w@example.com")

    def test_save_syncs_the_file_before_replacing_it(self):
        events = []
        real_fsync, real_replace = os.fsync, os.replace

        def fsync(fd):
            events.append("fsync")
            return real_fsync(fd)

        def replace(src, dst):
            events.append("replace")
            return real_replace(src, dst)

        with mock.patch.object(config.os, "fsync", fsync), mock.patch.object(
            config.os, "replace", replace
        ):
            config.save(config.Config(accounts={}))
        self.assertEqual(events, ["fsync", "replace"])


if __name__ == "__main__":
    unittest.main()

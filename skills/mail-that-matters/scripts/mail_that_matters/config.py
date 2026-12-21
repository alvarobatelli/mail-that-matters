"""The configuration file: accounts, packs and language. Never holds a password."""
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields

from .names import is_usable_account_name, unusable_name_message
from .paths import config_dir
from .secrets_store import env_name_clash, secret_env_name

DEFAULT_ENGINE = "imap"
ENGINES = {"imap", "demo"}
SMTP_SECURITY = {"starttls", "ssl"}
SPECIAL_FOLDER_KEYS = {"drafts", "sent"}
CONFIG_SCHEMA = 1

# Outlook needs an OAuth login, which v1 does not have, so there is no guess for it.
IMAP_HOST_BY_DOMAIN = {
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "yahoo.com": "imap.mail.yahoo.com",
    "yahoo.com.br": "imap.mail.yahoo.com",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
}

# A leading "." means "any host ending with this".
AUTHSERV_BY_HOST = {
    "imap.gmail.com": ["mx.google.com"],
    "outlook.office365.com": [".outlook.com"],
}


class ConfigError(Exception):
    """A problem with the configuration, in plain words."""


def _need(ok: bool, key: str, expected: str) -> None:
    if not ok:
        raise ValueError(f"'{key}' must be {expected}.")


@dataclass
class Account:
    name: str
    email: str
    imap_host: str
    imap_port: int = 993
    engine: str = DEFAULT_ENGINE
    folders: list[str] = field(default_factory=lambda: ["INBOX"])
    authserv_ids: list[str] = field(default_factory=list)
    allow_write: bool = False
    allow_send: bool = False
    display_name: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_security: str = "starttls"
    special_folders: dict[str, str] = field(default_factory=dict)
    jev: bool = False  # the optional Jev pass (see `jev_key` and `commands_jev`); off unless the person turns it on

    def __post_init__(self):
        self.validate()

    def validate(self) -> None:
        """Raise ValueError naming the field when a value has the wrong type or is unknown."""
        for key in ("email", "imap_host"):
            _need(isinstance(getattr(self, key), str), key, "text")
        for key in ("display_name", "smtp_host"):
            value = getattr(self, key)
            _need(value is None or isinstance(value, str), key, "text or empty")
        for key in ("imap_port", "smtp_port"):
            value = getattr(self, key)
            _need(isinstance(value, int) and not isinstance(value, bool), key, "a whole number")
        for key in ("allow_write", "allow_send", "jev"):
            _need(isinstance(getattr(self, key), bool), key, "true or false")
        for key in ("folders", "authserv_ids"):
            value = getattr(self, key)
            _need(isinstance(value, list) and all(isinstance(i, str) for i in value),
                  key, "a list of text")
        folders = self.special_folders
        _need(
            isinstance(folders, dict)
            and set(folders) <= SPECIAL_FOLDER_KEYS
            and all(isinstance(v, str) for v in folders.values()),
            "special_folders",
            "an object with only 'drafts' and 'sent', each a folder name",
        )
        _need(isinstance(self.engine, str) and self.engine in ENGINES, "engine",
              "one of: imap, demo")
        _need(isinstance(self.smtp_security, str) and self.smtp_security in SMTP_SECURITY,
              "smtp_security", "starttls or ssl")


@dataclass
class Config:
    accounts: dict[str, Account]
    packs: list[str] = field(default_factory=lambda: ["essenciais"])
    language: str | None = None


def _config_path():
    return config_dir() / "config.json"


def _check_real_engine(name: str, engine: str) -> None:
    if engine == "demo":
        raise ConfigError(
            f"Account '{name}' uses the demo engine, which is only for the built-in "
            "sample mailbox. Use the imap engine for a real account."
        )


def _check_env_names(names) -> None:
    """Refuse two accounts that would read the same MTM_SECRET_* override."""
    seen = []
    for name in names:
        other = env_name_clash(name, seen)
        if other is not None:
            raise ConfigError(
                f"accounts '{other}' and '{name}' would share the environment variable "
                f"{secret_env_name(name)}; rename one"
            )
        seen.append(name)


def _account_from_dict(name: str, raw) -> Account:
    if not isinstance(raw, dict):
        raise ConfigError(f"Account '{name}' in the config file is not an object.")
    known = {f.name for f in fields(Account)} - {"name"}
    values = {key: value for key, value in raw.items() if key in known}
    if not is_usable_account_name(name):
        raise ConfigError(unusable_name_message(name))
    for required in ("email", "imap_host"):
        if not values.get(required):
            raise ConfigError(f"Account '{name}' has no '{required}' in the config file.")
    _check_real_engine(name, values.get("engine", DEFAULT_ENGINE))
    try:
        return Account(name=name, **values)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Account '{name}' in the config file is not valid: {exc}") from exc


def load() -> Config:
    """Read the config file. Keys this version does not know are ignored, never written back."""
    path = _config_path()
    if not path.exists():
        return Config(accounts={})
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"Could not read the config file {path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema") != CONFIG_SCHEMA:
        raise ConfigError(f"The config file {path} is not in the format this version reads.")
    accounts_raw = raw.get("accounts", {})
    if not isinstance(accounts_raw, dict):
        raise ConfigError("The 'accounts' entry of the config file is not an object.")
    accounts = {name: _account_from_dict(name, item) for name, item in accounts_raw.items()}
    _check_env_names(accounts)
    cfg = Config(accounts=accounts)
    if isinstance(raw.get("packs"), list):
        cfg.packs = [str(pack) for pack in raw["packs"]]
    if isinstance(raw.get("language"), str):
        cfg.language = raw["language"]
    return cfg


def save(cfg: Config) -> None:
    accounts = {}
    for name, acct in cfg.accounts.items():
        if not is_usable_account_name(name):
            raise ConfigError(unusable_name_message(name))
        try:
            acct.validate()
        except ValueError as exc:
            raise ConfigError(f"Account '{name}' cannot be saved: {exc}") from exc
        _check_real_engine(name, acct.engine)
        data = asdict(acct)
        del data["name"]
        accounts[name] = data
    _check_env_names(accounts)
    body = {
        "schema": CONFIG_SCHEMA,
        "accounts": accounts,
        "packs": cfg.packs,
        "language": cfg.language,
    }
    path = _config_path()
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix="config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(body, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def load_account(name: str) -> Account:
    acct = load().accounts.get(name)
    if acct is None:
        raise ConfigError(
            f"Account '{name}' is not configured. Run: accounts add {name} --email ..."
        )
    return acct


def guess_imap_host(email: str) -> str | None:
    _, sep, domain = email.rpartition("@")
    if not sep:
        return None
    return IMAP_HOST_BY_DOMAIN.get(domain.strip().lower())


def authserv_ids_for(acct: Account) -> list[str]:
    if acct.authserv_ids:
        return list(acct.authserv_ids)
    return list(AUTHSERV_BY_HOST.get(acct.imap_host.lower(), []))

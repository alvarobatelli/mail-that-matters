"""What the account commands and `uninstall` share: the language, fixed-sentence failures and the guard."""
import argparse

from . import config, secrets_store
from .lock import LockTimeout
from .messages import lang, t
from .pending import PendingError
from .seen import SeenError


def language() -> str:
    """The language for this run's sentences: the config's, else MTM_LANG, else the locale's."""
    try:
        return lang(config.load())
    except Exception:  # a broken config must not stop a command from explaining itself
        return lang(None)


def fail_code(code: str, exit_code: int = 1, **fmt) -> int:
    """Print the JSON error for `code` with its fixed sentence in the run's language."""
    from . import cli  # here, not at the top: `cli` imports the command modules, which import this one

    return cli.fail(code, t(code, language(), **fmt), exit_code)


def has_password(name: str) -> bool:
    """Whether a password is stored (or set in the environment) for the account. The password itself is not kept."""
    try:
        return secrets_store.get_password(name) is not None
    except Exception:
        return False


def guarded(func):
    """Run a command, turning every failure into the JSON error envelope with a fixed sentence: nothing of an
    exception, a path or a password reaches the output."""
    def run(args: argparse.Namespace) -> int:
        try:
            return func(args)
        except config.ConfigError:
            return fail_code("config_error")
        except PendingError as exc:
            return fail_code(exc.code)
        except (LockTimeout, SeenError):
            return fail_code("account_busy")
        except OSError:
            return fail_code("file_error")
        except Exception:
            return fail_code("internal_error")
    return run

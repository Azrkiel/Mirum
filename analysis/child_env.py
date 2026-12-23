"""The environment for the XFOIL and AVL child processes: the parent's, without its secrets."""
import os

_SECRET = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "COOKIE")


def child_env() -> dict:
    """Neither program needs a key, and any process of the same user can read what a child was started with."""
    return {k: v for k, v in os.environ.items() if not any(word in k.upper() for word in _SECRET)}

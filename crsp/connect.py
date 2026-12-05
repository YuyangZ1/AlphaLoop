"""
Thin wrapper around wrds.Connection() with friendly error messages.

WRDS auth model
---------------
The `wrds` Python library prompts for username + password on first use, and
optionally stores them in a `.pgpass` file in your home directory so future
runs are silent. If you have that file set up already, `wrds.Connection()`
just works.

If you haven't set it up:
  1. First call to `get_conn()` will prompt for your WRDS username + password
  2. It will offer to create ~/.pgpass — say yes so future runs don't prompt

Reference: https://wrds-www.wharton.upenn.edu/pages/support/programming-wrds/programming-python/
"""

from __future__ import annotations


def get_conn():
    """
    Return an authenticated wrds.Connection.

    Raises a friendly error if `wrds` isn't installed. The library itself
    handles the interactive password prompt.
    """
    try:
        import wrds  # noqa: F401
    except ImportError as e:
        raise SystemExit(
            "The `wrds` package isn't installed. Install it with:\n"
            "    pip install wrds\n"
            "then re-run this script."
        ) from e

    import wrds

    print("[wrds] connecting to WRDS...")
    try:
        conn = wrds.Connection()
    except Exception as e:
        raise SystemExit(
            f"WRDS connection failed: {e}\n\n"
            "Common causes:\n"
            "  - Wrong username/password (check https://wrds-www.wharton.upenn.edu/)\n"
            "  - Institution subscription doesn't include CRSP\n"
            "  - Firewall / VPN blocking outbound Postgres (WRDS uses port 9737)"
        ) from e
    print(f"[wrds] connected as {conn._username}")
    return conn

"""
Check whether your WRDS subscription includes Mergent FISD (or any other
bond-related database) — the only way to know for sure without the WRDS
web dashboard.

Usage:
    python -m scripts.check_wrds_mergent
"""

from __future__ import annotations

from crsp.connect import get_conn


BOND_KEYWORDS = ["fisd", "mergent", "bond", "corp_bond", "trace", "lseg"]


def main() -> None:
    conn = get_conn()

    print("\n[check] listing all WRDS libraries you have access to...")
    libs = conn.list_libraries()
    print(f"[check]   total libraries: {len(libs)}")

    matches = sorted(
        [lib for lib in libs if any(k in lib.lower() for k in BOND_KEYWORDS)]
    )

    print("\n=== Bond-related libraries found in your subscription ===")
    if not matches:
        print("  (NONE FOUND)")
        print("\n  → Your WRDS account does NOT have Mergent FISD access.")
        print("  → Task 4 (Bond analysis) cannot be done from this account.")
        print("  → This WRDS subscription does not include Mergent FISD,")
        print("     so bond analysis is out of scope.")
        conn.close()
        return

    print(f"  {len(matches)} match(es) found:\n")
    for lib in matches:
        print(f"  📚 Library: {lib}")
        try:
            tables = conn.list_tables(library=lib)
            print(f"     ({len(tables)} tables in this library)")
            for t in tables[:20]:
                print(f"       - {t}")
            if len(tables) > 20:
                print(f"       ... + {len(tables) - 20} more")
        except Exception as e:
            print(f"     [warn] could not list tables: {e}")
        print()

    print("=" * 60)
    print("  → Bond database ACCESSIBLE. Task 4 can proceed.")
    print("=" * 60)
    conn.close()


if __name__ == "__main__":
    main()

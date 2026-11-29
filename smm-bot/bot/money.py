from __future__ import annotations


def fmt_usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"

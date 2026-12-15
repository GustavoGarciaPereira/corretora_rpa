from __future__ import annotations


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    """Formata ``N <substantivo>`` com plural correto, sem ``(s)``."""
    noun = singular if count == 1 else (plural_form or f"{singular}s")
    return f"{count} {noun}"


__all__ = ["plural"]

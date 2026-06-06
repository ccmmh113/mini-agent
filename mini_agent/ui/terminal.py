"""Terminal output helpers."""

from __future__ import annotations

import sys


def safe_print(text: str = "") -> None:
    """Print text while degrading characters unsupported by the terminal."""

    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        safe_text = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe_text)

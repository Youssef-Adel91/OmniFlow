"""Windows consoles default to a legacy code page (cp1252 / cp437): printing Arabic raises UnicodeEncodeError and the script dies. Call `force_utf8()` first thing in a script that prints Arabic."""
import sys


def force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):         # not a text stream / already closed: nothing to do
            pass

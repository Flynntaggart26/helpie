"""Resolve conversation links only against currently saved notes."""
from __future__ import annotations


def resolve(links: dict, thread: str, saved: set) -> str | None:
    """Return the linked note ID for this thread if the note still exists."""
    if not isinstance(links, dict) or not isinstance(thread, str) or not thread:
        return None
    note = links.get(thread)
    return note if isinstance(note, str) and note and note in saved else None

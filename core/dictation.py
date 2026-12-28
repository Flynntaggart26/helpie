"""Insert dictation and revise only the last successfully dictated passage."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import re
import threading

import audit


@dataclass(frozen=True)
class Field:
    identity: tuple
    value: str
    start: int
    end: int


@contextmanager
def focused_field():
    import comtypes
    import comtypes.client
    comtypes.CoInitialize()
    try:
        uia = comtypes.client.GetModule("UIAutomationCore.dll")
        automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        element = automation.GetFocusedElement()
        if (element.CurrentIsPassword or not element.CurrentIsEnabled or
                element.CurrentControlType != uia.UIA_EditControlTypeId):
            raise ValueError("Focus an editable text field first.")
        value = element.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(uia.IUIAutomationValuePattern)
        if value.CurrentIsReadOnly:
            raise ValueError("This field is read-only.")
        content = value.CurrentValue or ""
        if len(content) > 32000:
            raise ValueError("This field is too large for dictation.")
        start = end = 0
        if content:
            pattern = element.GetCurrentPattern(uia.UIA_TextPatternId).QueryInterface(uia.IUIAutomationTextPattern)
            selections = pattern.GetSelection()
            if selections.Length != 1:
                raise ValueError("A single insertion point is required.")
            selection = selections.GetElement(0)
            prefix = pattern.DocumentRange.Clone()
            prefix.MoveEndpointByRange(1, selection, 0)
            before, selected = prefix.GetText(-1) or "", selection.GetText(-1) or ""
            if not content.startswith(before + selected) or pattern.DocumentRange.GetText(-1) != content:
                raise ValueError("The field selection could not be verified.")
            start, end = len(before), len(before) + len(selected)
        identity = (element.CurrentProcessId, tuple(element.GetRuntimeId()))
        yield Field(identity, content, start, end), value
    finally:
        comtypes.CoUninitialize()


class Dictation:
    def __init__(self):
        self.lock = threading.RLock()
        self.last = None

    def capture(self):
        with focused_field() as (field, _):
            return field

    def has_active_field(self):
        try:
            with self.lock:
                if not self.last:
                    return False
                field = self.capture()
                return (field.identity, sha256(field.value.encode("utf-8")).digest()) == self.last[:2]
        except Exception:
            return False

    def insert(self, field, text, cancel=None, original=None):
        if not text.strip() or len(text) > 8000 or "\x00" in text:
            return "No usable dictation text."
        with self.lock, focused_field() as (current, _):
            if (cancel and cancel.is_set()) or current != field:
                return "The field or selection changed. Focus it and try again."
            start, end = field.start, field.end
            if original is not None:
                if self.last != original:
                    return "The last dictation changed. Try again."
                start, end = original[2], original[2] + len(original[3])
            updated = field.value[:start] + text + field.value[end:]
            # UIA ValuePattern replaces the whole value. Reacquire focus and
            # selection immediately before writing to avoid overwriting edits
            # made while preparing the replacement.
            with focused_field() as (fresh, fresh_control):
                if ((cancel and cancel.is_set()) or fresh != field
                        or fresh_control.CurrentValue != field.value):
                    return "The field or selection changed. Focus it and try again."
                if cancel and cancel.is_set():
                    return "The field or selection changed. Focus it and try again."
                fresh_control.SetValue(updated)
                actual = fresh_control.CurrentValue
            self.last = None
            if actual != updated:
                return "The app changed the inserted text. Automatic revision is unavailable."
            self.last = (field.identity, sha256(updated.encode("utf-8")).digest(), start, text)
            audit.log("Revised dictation" if original else "Inserted dictation", source="voice")
            return "Updated the dictated text." if original else "Dictation inserted."

    def revise(self, instruction, model, cancel=None):
        try:
            with self.lock:
                last = self.last
                field = self.capture()
                if not last or (field.identity, sha256(field.value.encode("utf-8")).digest()) != last[:2]:
                    return "Focus the unchanged field containing your last dictation."
            revised = model.rewrite(last[3], instruction)
            if not revised:
                return "The model could not revise the dictation."
            return self.insert(field, revised, cancel, last)
        except Exception:
            return "I could not verify or edit the focused field."


REVISION = re.compile(
    r"(?:(?:son yazdığımı|son yazdigimi|son dikteyi|bu metni|metni) "
    r"(?:kısalt|kisalt|düzelt|duzelt|daha resmi yap|daha samimi yap)|"
    r"(?:shorten|correct|proofread) (?:my last dictation|the last text)|"
    r"make (?:it|my last dictation) (?:shorter|more formal|friendlier))[.!?]*", re.I)

EXPLICIT_REVISION = re.compile(
    r"(?:(?:shorten|correct|proofread) my last dictation|"
    r"make my last dictation (?:shorter|more formal|friendlier)|"
    r"son dikteyi (?:kısalt|kisalt|düzelt|duzelt|daha resmi yap|daha samimi yap))[.!?]*", re.I)

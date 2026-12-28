from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from dictation import Dictation, Field


class DictationTests(unittest.TestCase):
    def test_focus_change_between_checks_never_writes(self):
        engine = Dictation()
        control = Mock(CurrentValue="hello")
        original = Field((42, (1,)), "hello", 5, 5)
        checks = iter((original, Field((42, (2,)), "hello", 5, 5)))
        @contextmanager
        def focused():
            yield next(checks), control
        with patch("dictation.focused_field", focused):
            self.assertIn("changed", engine.insert(original, "!"))
        control.SetValue.assert_not_called()

    def test_value_change_after_focus_check_never_writes(self):
        engine = Dictation()
        control = Mock(CurrentValue="changed")
        original = Field((42, (1,)), "hello", 5, 5)
        @contextmanager
        def focused():
            yield original, control
        with patch("dictation.focused_field", focused):
            self.assertIn("changed", engine.insert(original, "!"))
        control.SetValue.assert_not_called()

    def test_explicit_revision_routes_from_chat_and_companion(self):
        import brain
        for source, command in (("chat", "shorten my last dictation"),
                                ("chat", "son dikteyi kısalt"),
                                ("companion", "make it shorter")):
            with self.subTest(source=source, command=command):
                instance = brain.Brain.__new__(brain.Brain)
                instance._model_proposal_lock = threading.Lock()
                instance._model_proposal_generation = 0
                instance._screen_capture_source = Mock()
                instance._screen_capture_source.get.return_value = source
                instance._turn_cancel = Mock()
                instance._turn_cancel.get.return_value = None
                instance.dictation, instance.llm = Mock(), Mock()
                instance.dictation.revise.return_value = "Updated"
                self.assertEqual(instance._handle(command), "Updated")
                instance.dictation.revise.assert_called_once_with(command, instance.llm, None)

    def test_ambiguous_revision_falls_through_without_active_dictation(self):
        import brain
        for command in ("make it shorter", "bu metni düzelt"):
            with self.subTest(command=command):
                instance = brain.Brain.__new__(brain.Brain)
                instance._model_proposal_lock = threading.Lock()
                instance._model_proposal_generation = 0
                instance._screen_capture_source = Mock()
                instance._screen_capture_source.get.return_value = "companion"
                instance.dictation = Mock()
                instance.dictation.has_active_field.return_value = False
                with patch.object(brain, "_norm", side_effect=ValueError("chat routing")):
                    with self.assertRaisesRegex(ValueError, "chat routing"):
                        instance._handle(command)
                instance.dictation.revise.assert_not_called()

    def test_active_field_requires_unchanged_identity_and_value(self):
        engine = Dictation()
        self.assertFalse(engine.has_active_field())
        control = Mock(CurrentValue="hello")
        control.SetValue.side_effect = lambda value: setattr(control, "CurrentValue", value)
        @contextmanager
        def focused():
            yield Field((42, (1,)), control.CurrentValue, 0, 0), control
        with patch("dictation.focused_field", focused), patch("dictation.audit.log"):
            engine.insert(engine.capture(), "dictated")
            self.assertTrue(engine.has_active_field())
            control.CurrentValue += "!"
            self.assertFalse(engine.has_active_field())

    def test_multilingual_punctuation_is_inserted_verbatim(self):
        for text in ("Merhaba, nasılsın?", "Hello, how are you?", "Merhaba, can you help?"):
            with self.subTest(text=text):
                engine = Dictation()
                control = Mock(CurrentValue="Before: ")
                control.SetValue.side_effect = lambda value: setattr(control, "CurrentValue", value)
                @contextmanager
                def focused():
                    yield Field((42, (1,)), control.CurrentValue, 8, 8), control
                with patch("dictation.focused_field", focused), patch("dictation.audit.log"):
                    self.assertEqual(engine.insert(engine.capture(), text), "Dictation inserted.")
                    self.assertEqual(control.CurrentValue, "Before: " + text)

    def test_cancel_or_changed_field_prevents_insert(self):
        engine = Dictation()
        control = Mock()
        original = Field((42, (1,)), "hello", 5, 5)
        cancel = threading.Event()
        @contextmanager
        def focused():
            yield Field((42, (2,)), "hello", 5, 5), control
        with patch("dictation.focused_field", focused):
            self.assertIn("changed", engine.insert(original, " world"))
        cancel.set()
        @contextmanager
        def same():
            yield original, control
        with patch("dictation.focused_field", same):
            self.assertIn("changed", engine.insert(original, " world", cancel))
        control.SetValue.assert_not_called()

    def test_empty_dictation_does_not_touch_field(self):
        engine = Dictation()
        with patch("dictation.focused_field") as focused:
            for text in ("", "  ", "bad\x00text", "a" * 8001):
                self.assertEqual(engine.insert(None, text), "No usable dictation text.")
            focused.assert_not_called()

    def test_cancel_or_edit_during_revision_does_not_replace_text(self):
        for cancel_turn in (True, False):
            with self.subTest(cancel=cancel_turn):
                engine = Dictation()
                control = Mock(CurrentValue="old")
                control.SetValue.side_effect = lambda value: setattr(control, "CurrentValue", value)
                @contextmanager
                def focused():
                    yield Field((42, (1,)), control.CurrentValue, 0, len(control.CurrentValue)), control
                cancel = threading.Event()
                model = Mock()
                def rewrite(*_args):
                    if cancel_turn:
                        cancel.set()
                    else:
                        control.CurrentValue = "edited"
                    return "new"
                model.rewrite.side_effect = rewrite
                with patch("dictation.focused_field", focused), patch("dictation.audit.log"):
                    engine.insert(engine.capture(), "passage")
                    control.SetValue.reset_mock()
                    engine.revise("shorten my last dictation", model, cancel)
                    control.SetValue.assert_not_called()
                    self.assertEqual(control.CurrentValue, "passage" if cancel_turn else "edited")

    def test_revises_only_inserted_span_and_checks_for_intervening_edits(self):
        engine = Dictation()
        control = Mock(CurrentValue="A xx Z")
        control.SetValue.side_effect = lambda text: setattr(control, "CurrentValue", text)
        @contextmanager
        def focused():
            yield Field((42, (1,)), control.CurrentValue, 2, 4), control
        model = Mock()
        model.rewrite.return_value = "short"
        with patch("dictation.focused_field", focused), patch("dictation.audit.log"):
            engine.insert(engine.capture(), "my long passage")
            self.assertEqual(control.CurrentValue, "A my long passage Z")
            engine.revise("kısalt", model)
            model.rewrite.assert_called_once_with("my long passage", "kısalt")
            self.assertEqual(control.CurrentValue, "A short Z")
            control.CurrentValue += "!"
            engine.revise("kısalt", model)
            self.assertEqual(model.rewrite.call_count, 1)
            self.assertEqual(control.CurrentValue, "A short Z!")

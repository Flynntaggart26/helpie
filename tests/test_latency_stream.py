from __future__ import annotations

import sys
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'core'))
from llm import Brain


class StreamTests(unittest.TestCase):
    def setUp(self):
        local = Path(__file__).resolve().parents[1] / '.codex-local' / 'qa'
        local.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(self.temp.cleanup)
        environment = patch.dict(os.environ, {'HELPIE_DATA_DIR': self.temp.name,
                                             'TEMP': self.temp.name, 'TMP': self.temp.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.cancel = threading.Event()
        self.llm = Brain(provider='openai')
        self.llm.openai_url = 'http://localhost:1234/v1'

    def response(self, chunks):
        response = Mock(status_code=200)
        response.raw = None
        response.iter_content.return_value = iter(chunks)
        return response

    def test_buffered_reader_yields_first_line_without_reading_ahead(self):
        from llm import _stream_lines
        raw = Mock()
        raw.read1.side_effect = [b'first\n'] + [b'x' * 4096] * 64 + [b'\xc3', b'\xa7\n', b'']
        response = Mock(raw=raw)
        lines = _stream_lines(response, self.cancel)
        self.assertEqual(next(lines), 'first')
        self.assertEqual(raw.read1.call_count, 1)
        self.assertEqual(next(lines), 'x' * (4096 * 64) + 'ç')
        self.assertEqual(list(lines), [])
        response.iter_content.assert_not_called()

    @patch('llm.requests.post')
    def test_buffered_reader_failure_is_interrupted(self, post):
        from llm import StreamInterrupted
        response = self.response([])
        response.raw = Mock()
        response.raw.read1.side_effect = OSError('synthetic read failure')
        post.return_value = response
        with self.assertRaises(StreamInterrupted):
            list(self.llm.stream_text('hello', self.cancel))
        post.assert_called_once()

    def test_reader_without_read1_requests_prompt_delivery(self):
        from llm import _stream_lines
        response = self.response([b'first\n', b'second\n'])
        lines = _stream_lines(response, self.cancel)
        self.assertEqual(next(lines), 'first')
        response.iter_content.assert_called_once_with(chunk_size=1)
        self.assertEqual(list(lines), ['second'])

    @patch('llm.requests.post')
    def test_latency_stream(self, post):
        post.return_value = self.response([b'data: {"choices":[{"delta":{"content":"\xc3',
            b'\xa7"}}]}\n\ndata: [DONE]\n\n'])
        self.assertEqual(''.join(self.llm.stream_text('hello', self.cancel)), 'ç')
        post.assert_called_once()

    @patch('llm.requests.post')
    def test_cancel_discards_late_chunk(self, post):
        def chunks():
            yield b'data: {"choices":[{"delta":{"content":"one"}}]}\n\n'
            self.cancel.set()
            yield b'data: {"choices":[{"delta":{"content":"late"}}]}\n\n'
            yield b'data: [DONE]\n\n'
        post.return_value = self.response(chunks())
        self.assertEqual(list(self.llm.stream_text('hello', self.cancel)), ['one'])
        self.assertEqual(self.llm.history, [])

    @patch('llm.requests.post')
    def test_two_chunks_one_history_reply(self, post):
        post.return_value = self.response([b'data: {"choices":[{"delta":{"content":"one"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":" two"}}]}\n\ndata: [DONE]\n\n'])
        self.assertEqual(''.join(self.llm.stream_text('hello', self.cancel)), 'one two')
        self.assertEqual(self.llm.history, [{'role':'user', 'text':'hello'},
                                            {'role':'model', 'text':'one two'}])

    @patch('llm.requests.post')
    def test_ollama_lines(self, post):
        self.llm.provider = 'ollama'
        post.return_value = self.response([b'{"message":{"content":"hi"},"done":false}\n',
            b'{"message":{"content":"!"},"done":true}\n'])
        self.assertEqual(''.join(self.llm.stream_text('hello', self.cancel)), 'hi!')

    @patch('llm.requests.post')
    def test_incomplete_stream_never_commits_or_retries(self, post):
        from llm import StreamInterrupted
        post.return_value = self.response([b'data: {"choices":[{"delta":{"content":"partial"}}]}\n'])
        with self.assertRaises(StreamInterrupted):
            list(self.llm.stream_text('hello', self.cancel))
        self.assertEqual(self.llm.history, [])
        post.assert_called_once()

    @patch('llm.requests.post')
    def test_real_chat_publishes_one_final_history_entry(self, post):
        import brain
        import test_lesson_session
        fixture = test_lesson_session.LessonIntegration()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with patch.object(brain.memory, 'as_prompt', return_value=''):
            fixture.app.brain = brain.Brain({'provider':'openai', 'openai_url':'http://localhost:1234/v1'})
        post.return_value = self.response([b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n',
            b'data: {"choices":[{"delta":{"content":"world"}}]}\n', b'data: [DONE]\n'])
        result = fixture.app._reply_turn('Tell me about clouds', 'chat', self.cancel)
        self.assertEqual(result, 'Hello world')
        events = [call.args[0] for call in fixture.app.bus.push.call_args_list]
        self.assertEqual(''.join(e['text'] for e in events if e['type'] == 'stream_text'), 'Hello world')
        self.assertEqual(sum(e.get('role') == 'assistant' for e in events), 1)
        assistant = [call for call in fixture.app.history.append.call_args_list if call.args[0] == 'assistant']
        self.assertEqual(len(assistant), 1)
        post.assert_called_once()

    @patch('llm.requests.post')
    def test_action_marker_never_streams_and_still_requires_review(self, post):
        import brain
        with patch.object(brain.memory, 'as_prompt', return_value=''):
            routed = brain.Brain({'provider':'openai', 'openai_url':'http://localhost:1234/v1'})
        post.return_value = self.response([
            b'data: {"choices":[{"delta":{"content":"Ready. ["}}]}\n',
            b'data: {"choices":[{"delta":{"content":"[ACTION]] {\\"name\\":\\"close_app\\",\\"args\\":{\\"app\\":\\"chrome\\"}}"}}]}\n',
            b'data: [DONE]\n'])
        visible = []
        answer = routed.handle('Tell me about clouds', cancel_event=self.cancel, stream_callback=visible.append)
        self.assertNotIn('[[ACTION]]', ''.join(visible))
        self.assertIn('confirm', answer.lower())

    @patch('llm.requests.post')
    def test_unsupported_stream_falls_back_once(self, post):
        import brain
        with patch.object(brain.memory, 'as_prompt', return_value=''):
            routed = brain.Brain({'provider':'openai', 'openai_url':'http://localhost:1234/v1'})
        unsupported = Mock(status_code=415)
        classic = Mock(status_code=200)
        classic.json.return_value = {'choices':[{'message':{'content':'Classic answer.'}}]}
        post.side_effect = [unsupported, classic]
        visible = []
        result = routed.handle('Tell me about clouds', cancel_event=self.cancel, stream_callback=visible.append)
        self.assertEqual(result, 'Classic answer.')
        self.assertEqual(visible, [])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(len(routed.llm.history), 2)

    @patch('llm.requests.post')
    def test_generic_bad_request_does_not_retry(self, post):
        import brain
        with patch.object(brain.memory, 'as_prompt', return_value=''):
            routed = brain.Brain({'provider':'openai', 'openai_url':'http://localhost:1234/v1'})
        response = self.response([b'{"error":{"message":"Invalid message payload"}}'])
        response.status_code = 400
        post.return_value = response
        result = routed.handle('Tell me about clouds', cancel_event=self.cancel, stream_callback=lambda _: None)
        self.assertIn('connection ended', result)
        post.assert_called_once()
        self.assertEqual(routed.llm.history, [])

    @patch('llm.requests.post')
    def test_explicit_unsupported_stream_400_allows_classic(self, post):
        import brain
        with patch.object(brain.memory, 'as_prompt', return_value=''):
            routed = brain.Brain({'provider':'openai', 'openai_url':'http://localhost:1234/v1'})
        unsupported = self.response([b'{"error":{"message":"Streaming is not supported"}}'])
        unsupported.status_code = 400
        classic = Mock(status_code=200)
        classic.json.return_value = {'choices':[{'message':{'content':'Classic answer.'}}]}
        post.side_effect = [unsupported, classic]
        result = routed.handle('Tell me about clouds', cancel_event=self.cancel, stream_callback=lambda _: None)
        self.assertEqual(result, 'Classic answer.')
        self.assertEqual(post.call_count, 2)


if __name__ == '__main__':
    unittest.main()

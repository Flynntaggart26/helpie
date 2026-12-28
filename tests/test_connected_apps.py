from __future__ import annotations

import importlib.util
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

import brain
import plugins


def load_plugin(name):
    spec = importlib.util.spec_from_file_location(
        f"test_{name}_plugin", ROOT / "plugins" / name / "plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Plugin()


class PluginSearchTests(unittest.TestCase):
    def test_saved_settings_are_live_and_requests_are_scoped(self):
        for name, setting, payload in (
            ("github", "token", {"items": [{"full_name": "owner/repo", "description": None}]}),
            ("notion", "api_key", {"results": [
                {"object": "page", "id": "12345678-1234-1234-1234-123456789abc",
                 "properties": {"Name": {"type": "title", "title": [{"plain_text": "Page"}]}}},
                {"object": "unknown", "id": "12345678-1234-1234-1234-123456789abc"}]}),
        ):
            with self.subTest(name=name):
                manifest = types.SimpleNamespace(permissions=["settings.read"])
                state = types.SimpleNamespace(manifest=manifest, settings={setting: "old"})
                api = plugins.PluginAPI(state)
                plugin = load_plugin(name)
                plugin.api = api
                state.settings = {setting: "new"}
                response = types.SimpleNamespace(status_code=200, content=b"{}", json=lambda: payload)
                request = Mock(return_value=response)
                with patch.dict(sys.modules, {"requests": types.SimpleNamespace(request=request)}):
                    rows = plugin.search_links("query")
                self.assertEqual(len(rows), 1)
                self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer new")
                state.settings = {}
                with patch.dict(sys.modules, {"requests": types.SimpleNamespace(request=request)}):
                    with self.assertRaises(ValueError):
                        plugin.search_links("query")
                self.assertEqual(request.call_count, 1)

    def test_api_errors_and_invalid_links(self):
        github = load_plugin("github")
        with patch.object(github, "_gh_request", return_value={"status": 200, "json": {
                "items": [{"full_name": "../evil"}, {"full_name": "owner/repo"},
                          {"full_name": "owner/repo?redirect"}]}}):
            self.assertEqual([row[0] for row in github.search_links("q")], ["owner/repo"])
        notion = load_plugin("notion")
        with patch.object(notion, "_notion_request", return_value={"error": "secret"}):
            with self.assertRaisesRegex(ValueError, "Notion search failed") as error:
                notion.search_links("q")
            self.assertNotIn("secret", str(error.exception))
        with patch.object(github, "_gh_request", side_effect=RuntimeError("secret")):
            with self.assertRaises(RuntimeError):
                github.search_links("q")

    def test_request_errors_never_echo_credentials(self):
        for name, key, method in (("github", "token", "_gh_request"),
                                  ("notion", "api_key", "_notion_request")):
            with self.subTest(name=name):
                plugin = load_plugin(name)
                plugin.api = types.SimpleNamespace(get_setting=lambda k, default: "secret" if k == key else default)
                request = Mock(side_effect=RuntimeError("Authorization: Bearer secret"))
                with patch.dict(sys.modules, {"requests": types.SimpleNamespace(request=request)}):
                    result = getattr(plugin, method)("GET", "/test")
                self.assertNotIn("secret", str(result))
                request.side_effect = None
                for status in (302, 400, 500):
                    request.return_value = types.SimpleNamespace(status_code=status, content=b"secret")
                    with patch.dict(sys.modules, {"requests": types.SimpleNamespace(request=request)}):
                        result = getattr(plugin, method)("GET", "/test")
                    self.assertNotIn("secret", str(result))


class ConnectedSearchTests(unittest.TestCase):
    def setUp(self):
        llm = Mock()
        with patch.object(brain, "LlmBrain", return_value=llm), \
             patch.object(brain.memory, "as_prompt", return_value=""):
            self.agent = brain.Brain({})
        self.github = types.SimpleNamespace(enabled=True, reviewed=True, instance=Mock(), settings={"token": "old"},
                                            settings_revision=0, lifecycle_revision=0, unload=Mock())
        self.notion = types.SimpleNamespace(enabled=False, reviewed=True, instance=Mock(), settings={"api_key": "old"})
        self.github.instance.search_links.return_value = [
            ("owner/repo", "https://github.com/owner/repo", "description")]
        self.app = types.SimpleNamespace(
            history=types.SimpleNamespace(current="one"),
            plugins=types.SimpleNamespace(plugins={"github": self.github, "notion": self.notion}))
        self.agent._app = self.app
        audit = patch.object(brain.audit, "log")
        self.audit = audit.start()
        self.addCleanup(audit.stop)

    def test_disabled_unreviewed_errors_and_invalid_links(self):
        self.notion.enabled = True
        self.notion.reviewed = False
        self.github.instance.search_links.return_value = [
            ("bad", "https://github.com.evil.example/a/b", ""),
            ("bad", "https://github.com/a/..", ""),
            ("good", "https://github.com/a/b", "private\ntext")]
        reply = self.agent.handle("search connected apps for private-query")
        self.assertIn("1. [github] good", reply)
        self.assertNotIn("bad", reply)
        self.notion.instance.search_links.assert_not_called()
        self.assertNotIn("private-query", str(self.audit.call_args_list))
        self.github.instance.search_links.side_effect = RuntimeError("secret")
        reply = self.agent.handle("search connected apps for private-query")
        self.assertIn("Search failed", reply)
        self.assertNotIn("secret", reply)
        self.assertIn("latest", self.agent.handle("open result 1"))

    def test_expiry_one_use_and_chat_bound_approval(self):
        self.agent.handle("search github for repo")
        self.agent._browser_results = (*self.agent._browser_results[:2], 0)
        self.assertIn("latest", self.agent.handle("open result 1"))
        self.agent.handle("search github for repo")
        self.assertIn("Proposed action", self.agent.handle("open result 1"))
        self.app.history.current = "two"
        with patch.object(self.agent, "_dispatch") as dispatch:
            self.assertIn("another chat", self.agent.handle("yes"))
            dispatch.assert_not_called()
        self.app.history.current = "one"
        self.assertIn("latest", self.agent.handle("open result 1"))

    def test_search_switch_and_cancel_do_not_publish(self):
        def switch(_query, **_kwargs):
            self.app.history.current = "two"
            return [("x", "https://github.com/a/b", "")]
        self.github.instance.search_links.side_effect = switch
        self.assertEqual(self.agent.handle("search github for repo"), "Search cancelled.")
        self.assertIsNone(self.agent._browser_results)
        self.github.instance.search_links.side_effect = lambda _, **kw: (
            self.agent.cancel_model_proposal() or [("x", "https://github.com/a/b", "")])
        self.assertEqual(self.agent.handle("search github for repo"), "Search cancelled.")
        self.assertIsNone(self.agent._browser_results)

    def test_late_search_cannot_overwrite_newer_results(self):
        started, finish = threading.Event(), threading.Event()
        def search(query, **_kwargs):
            if query == "old":
                started.set()
                if not finish.wait(5):
                    raise TimeoutError()
            return [(query, f"https://github.com/owner/{query}", "")]
        self.github.instance.search_links.side_effect = search
        replies = []
        worker = threading.Thread(target=lambda: replies.append(self.agent.handle("search github for old")))
        worker.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertIn("new", self.agent.handle("search github for new"))
        finally:
            finish.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(replies, ["Search cancelled."])
        self.assertEqual(self.agent._browser_results[1], ("https://github.com/owner/new",))

    def test_disabled_during_search_discards_results(self):
        def disable(_query, **_kwargs):
            self.github.enabled = False
            return [("private", "https://github.com/a/b", "")]
        self.github.instance.search_links.side_effect = disable
        reply = self.agent.handle("search github for repo")
        self.assertIn("Connection changed", reply)
        self.assertNotIn("private", reply)
        self.assertIn("latest", self.agent.handle("open result 1"))

    def test_combined_results_recheck_each_connection(self):
        self.notion.enabled = True
        url = "https://www.notion.so/12345678123412341234123456789abc"
        def notion_search(_query, **_kwargs):
            self.github.enabled = False
            return [("Page", url, "page")]
        self.notion.instance.search_links.side_effect = notion_search
        reply = self.agent.handle("search connected apps for design")
        self.assertIn("github: Connection changed", reply)
        self.assertNotIn("owner/repo", reply)
        self.assertIn("1. [notion] Page", reply)
        self.assertIn(url, self.agent.handle("open result 1"))
        with patch.object(self.agent, "_dispatch", return_value="Opened") as dispatch:
            self.assertEqual(self.agent.handle("yes"), "Opened")
            dispatch.assert_called_once_with("open_url", {"url": url}, confirmed=True)
            self.assertIn("latest", self.agent.handle("open result 1"))
            self.assertEqual(dispatch.call_count, 1)

    def test_cancel_before_second_provider_does_not_send_query(self):
        self.notion.enabled = True
        self.github.instance.search_links.side_effect = lambda _, **kw: (
            self.agent.cancel_model_proposal() or [("x", "https://github.com/a/b", "")])
        self.assertEqual(self.agent.handle("search connected apps for private"), "Search cancelled.")
        self.notion.instance.search_links.assert_not_called()

    def test_connection_changes_in_flight_before_selection_and_before_approval(self):
        def change(_query, **_kwargs):
            self.github.settings["token"] = "new"
            return [("private", "https://github.com/a/b", "")]
        self.github.instance.search_links.side_effect = change
        reply = self.agent.handle("search github for repo")
        self.assertIn("Connection changed", reply)
        self.assertNotIn("private", reply)
        self.github.instance.search_links.side_effect = None
        self.agent.handle("search github for repo")
        self.github.settings["token"] = ""
        self.assertIn("connection changed", self.agent.handle("open result 1"))
        self.github.settings["token"] = "third"
        self.agent.handle("search github for repo")
        self.assertIn("Proposed action", self.agent.handle("open result 1"))
        self.github.enabled = False
        with patch.object(self.agent, "_dispatch") as dispatch:
            self.assertIn("connection changed", self.agent.handle("yes"))
            dispatch.assert_not_called()

    def test_settings_aba_invalidates_search_and_approval(self):
        def change_twice():
            with patch.object(plugins, "_save_settings"):
                plugins.update_plugin_setting(self.github, "token", "other")
                plugins.update_plugin_setting(self.github, "token", "old")
        def search(_query, **_kwargs):
            change_twice()
            return [("private", "https://github.com/a/b", "")]
        self.github.instance.search_links.side_effect = search
        self.assertIn("Connection changed", self.agent.handle("search github for repo"))
        self.github.instance.search_links.side_effect = None
        self.agent.handle("search github for repo")
        change_twice()
        self.assertIn("connection changed", self.agent.handle("open result 1"))
        self.agent.handle("search github for repo")
        self.agent.handle("open result 1")
        change_twice()
        with patch.object(self.agent, "_dispatch") as dispatch:
            self.assertIn("connection changed", self.agent.handle("yes"))
            dispatch.assert_not_called()

    def test_disable_serializes_with_browser_dispatch(self):
        self.agent.handle("search github for repo")
        self.agent.handle("open result 1")
        manager = plugins.PluginManager()
        manager.plugins["github"] = self.github
        self.app.plugins = manager
        entered, release, disabling, disabled = (threading.Event() for _ in range(4))
        def dispatch(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            return "Opened"
        def disable():
            disabling.set()
            manager.disable("github")
            disabled.set()
        with patch.object(self.agent, "_dispatch", side_effect=dispatch):
            opener = threading.Thread(target=lambda: self.agent.handle("yes"))
            closer = threading.Thread(target=disable)
            opener.start()
            try:
                self.assertTrue(entered.wait(5))
                closer.start()
                self.assertTrue(disabling.wait(5))
                self.assertFalse(disabled.wait(0.05))
            finally:
                release.set()
                opener.join(5)
                if closer.ident is not None:
                    closer.join(5)
            self.assertTrue(disabled.is_set())

    def test_search_cannot_start_after_settings_change(self):
        entered, release = threading.Event(), threading.Event()
        actual = load_plugin("github")
        actual.api = types.SimpleNamespace(get_setting=lambda key, default: self.github.settings.get(key, default))
        self.github.instance = actual
        original = actual.search_links
        def delayed(query, *, settings, authorize):
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            return original(query, settings=settings, authorize=authorize)
        response = types.SimpleNamespace(status_code=200, content=b"{}", json=lambda: {
            "items": [{"full_name": "a/b"}]})
        request = Mock(return_value=response)
        replies = []
        with patch.object(actual, "search_links", side_effect=delayed), \
             patch.dict(sys.modules, {"requests": types.SimpleNamespace(request=request)}), \
             patch.object(plugins, "_save_settings"):
            worker = threading.Thread(target=lambda: replies.append(self.agent.handle("search github for repo")))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                plugins.update_plugin_setting(self.github, "token", "new")
            finally:
                release.set()
                worker.join(5)
        request.assert_not_called()
        self.assertIn("Connection changed", replies[0])
        self.assertEqual(self.agent._browser_results[1], ())

    def test_shutdown_runs_outside_state_lock_and_reload_respects_disable(self):
        manager = plugins.PluginManager()
        manager.plugins["github"] = self.github
        entered, finish = threading.Event(), threading.Event()
        def shutdown():
            entered.set()
            if not finish.wait(5):
                raise TimeoutError()
        self.github.instance.shutdown.side_effect = shutdown
        self.github.load = Mock(return_value=True)
        result = []
        worker = threading.Thread(target=lambda: result.append(manager.reload("github")))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertTrue(manager.disable("github"))
            self.assertFalse(manager.enable("github"))
        finally:
            finish.set()
            worker.join(5)
        self.assertEqual(result, [False])
        self.github.load.assert_not_called()

    def test_enable_waits_for_old_instance_to_finish_stopping(self):
        manager = plugins.PluginManager()
        manager.plugins["github"] = self.github
        entered, finish = threading.Event(), threading.Event()
        def shutdown():
            entered.set()
            if not finish.wait(5):
                raise TimeoutError()
        self.github.instance.shutdown.side_effect = shutdown
        self.github.load = Mock(return_value=True)
        worker = threading.Thread(target=lambda: manager.disable("github"))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertFalse(manager.enable("github"))
            self.github.load.assert_not_called()
        finally:
            finish.set()
            worker.join(5)
        self.assertTrue(manager.enable("github"))
        self.github.load.assert_called_once()


if __name__ == "__main__":
    unittest.main()

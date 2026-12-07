import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

from neon_atlas.model import ChatModel
from neon_atlas.server import build_server
from neon_atlas.session import AtlasError, Control, Session, parse_action


class FixtureDesktop:
    def __init__(self):
        self.actions = []

    def observe(self):
        return "Fixture", (0, 0, 100, 50), [
            Control((1,), "Save", "Button", (0, 0, 40, 20), True, False),
            Control((2,), "Title", "Edit", (40, 0, 100, 20), True, True),
        ]

    def screenshot(self, bounds):
        return b"fixture", 100, 50

    def act(self, title, bounds, control, action, description, previous_png, cancelled):
        self.actions.append((control, action, description))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.desktop = FixtureDesktop()
        self.session = Session(self.desktop)

    def test_action_can_only_use_a_snapshot_once(self):
        snapshot, _ = self.session.observe()
        action = parse_action({"action": "click", "control": 1})
        self.session.perform(snapshot["snapshot"], action)
        with self.assertRaisesRegex(AtlasError, "already used"):
            self.session.perform(snapshot["snapshot"], action)
        self.assertEqual(len(self.desktop.actions), 1)

    def test_fresh_observation_replaces_previous_snapshot(self):
        first, _ = self.session.observe()
        second, _ = self.session.observe()
        with self.assertRaises(AtlasError):
            self.session.perform(first["snapshot"], parse_action({"action": "click", "control": 1}))
        self.session.perform(second["snapshot"], parse_action({"action": "click", "control": 2}))
        self.assertEqual(self.desktop.actions[0][0].name, "Title")

    def test_unscoped_coordinates_and_unsupported_edits_are_rejected(self):
        with self.assertRaisesRegex(AtlasError, "disabled"):
            self.session.observe(capture=True)
        snapshot, _ = self.session.observe()
        with self.assertRaisesRegex(AtlasError, "inside"):
            self.session.perform(snapshot["snapshot"], parse_action({"action": "click_at", "x": 1, "y": 2}))
        snapshot, _ = self.session.observe()
        with self.assertRaisesRegex(AtlasError, "does not allow text"):
            self.session.perform(snapshot["snapshot"], parse_action(
                {"action": "set_text", "control": 1, "text": "test"}
            ))
        self.assertEqual(self.desktop.actions, [])

    def test_image_edges_are_exclusive(self):
        session = Session(self.desktop, allow_images=True)
        snapshot, _ = session.observe(capture=True)
        with self.assertRaises(AtlasError):
            session.perform(snapshot["snapshot"], parse_action({"action": "click_at", "x": 100, "y": 49}))
        snapshot, _ = session.observe(capture=True)
        session.perform(snapshot["snapshot"], parse_action({"action": "click_at", "x": 99, "y": 49}))
        self.assertEqual(self.desktop.actions[0][1].point, (99, 49))

    def test_unknown_actions_and_control_characters_are_rejected(self):
        for data in (
            {"action": "shell", "command": "example"},
            {"action": "click", "control": True},
            {"action": "set_text", "control": 2, "text": "hello\nworld"},
            {"action": "click", "control": 2, "ignored": True},
        ):
            with self.subTest(data=data), self.assertRaises(AtlasError):
                parse_action(data)

    def test_denial_consumes_the_snapshot(self):
        snapshot, _ = self.session.observe()
        action = parse_action({"action": "click", "control": 1})
        with patch.object(self.desktop, "act", side_effect=AtlasError("The user declined.")):
            with self.assertRaisesRegex(AtlasError, "user declined"):
                self.session.perform(snapshot["snapshot"], action)
        with self.assertRaisesRegex(AtlasError, "already used"):
            self.session.perform(snapshot["snapshot"], action)


class ModelTests(unittest.TestCase):
    def test_local_openai_compatible_endpoint(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, payload))
                content = json.dumps({"action": "click", "control": 1})
                buffer = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(buffer)))
                self.end_headers()
                self.wfile.write(buffer)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                model = ChatModel(f"http://127.0.0.1:{server.server_port}/v1", "fixture", None)
                action = model.propose("Click Save", {"title": "Fixture"}, None, [])
                self.assertEqual((action.kind, action.control), ("click", 1))
                self.assertEqual(requests[0][0], "/v1/chat/completions")
                self.assertEqual(requests[0][1]["model"], "fixture")
            finally:
                server.shutdown()
                worker.join()


class McpTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_returns_image_content_and_validates_actions(self):
        desktop = FixtureDesktop()
        session = Session(desktop, allow_images=True)

        async def observe(include_image):
            return session.observe(include_image)

        async def perform(token, action):
            return session.perform(token, action)

        server = build_server(observe, perform)
        response = await server.call_tool("window_snapshot", {"include_image": True})
        self.assertEqual([block.type for block in response], ["text", "image"])
        snapshot = json.loads(response[0].text)["snapshot"]
        await server.call_tool("window_action", {"snapshot": snapshot, "action": "click", "control": 1})
        self.assertEqual(desktop.actions[0][0].name, "Save")

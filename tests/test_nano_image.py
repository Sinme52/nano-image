"""Tests for nano-image/scripts/nano_image.py against a local mock of the Gemini Interactions API
(no network, no cost), plus checks that its command line matches the gpt-image skill's.

Run: python3 -m unittest discover -s tests
"""
import base64
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "nano-image" / "scripts" / "nano_image.py"


def png_bytes(w, h):
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Mock(BaseHTTPRequestHandler):
    requests = []
    reply = None  # (status, dict) to override the next replies

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Mock.requests.append({"path": self.path, "key": self.headers.get("x-goog-api-key"),
                              "revision": self.headers.get("Api-Revision"), "json": body})
        if Mock.reply:
            status, out = Mock.reply
        else:
            n = len(Mock.requests)
            status, out = 200, {
                "id": f"int_{n}",
                "steps": [
                    {"type": "user_input"},
                    {"type": "model_output", "content": [
                        {"type": "image", "mime_type": "image/png", "data": base64.b64encode(png_bytes(8, 8)).decode()},
                        {"type": "text", "text": "done"},
                        {"type": "image", "mime_type": "image/png", "data": base64.b64encode(png_bytes(16, 9)).decode()},
                    ]},
                ],
                "usage": {"total_tokens": 1120},
            }
        data = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class NanoBananaCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.home = tempfile.TemporaryDirectory()  # keeps the real ~/.gemini_key out of the tests
        base = {k: v for k, v in os.environ.items() if k not in ("NANOBANANA_API_KEY", "GEMINI_API_KEY")}
        cls.env = dict(base, NANOBANANA_API_KEY="test-key", HOME=cls.home.name,
                       GEMINI_BASE_URL=f"http://127.0.0.1:{cls.server.server_port}/v1beta",
                       NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.home.cleanup()

    def setUp(self):
        Mock.requests.clear()
        Mock.reply = None
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env=None):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           env=env or self.env, cwd=self.dir)
        return r.returncode, r.stdout, r.stderr

    def test_generate_maps_shared_options(self):
        code, out, err = self.run_cli("generate", "--prompt", "a cat", "--size", "1536x1024", "--quality", "xhigh",
                                      "--complexity", "low", "--background", "transparent", "--n", "2",
                                      "--name", "cat", "--out-dir", str(self.dir))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(Mock.requests), 2)  # one request per image
        req = Mock.requests[0]
        self.assertEqual(req["path"], "/v1beta/interactions")
        self.assertEqual(req["key"], "test-key")
        self.assertEqual(req["revision"], "2026-05-20")
        body = req["json"]
        self.assertEqual(body["model"], "gemini-nano-banana-3")
        self.assertEqual(body["input"], [{"type": "text", "text": "a cat"}])
        self.assertEqual(body["response_format"], {"type": "image", "mime_type": "image/png", "background": "transparent",
                                                   "aspect_ratio": "3:2", "image_size": "4K"})
        self.assertEqual(body["generation_config"], {"thinking_level": "minimal"})
        result = json.loads(out)
        self.assertEqual([Path(f).name for f in result["files"]], ["cat_1.png", "cat_2.png"])
        self.assertEqual(result["size"], "16x9")  # the real size of the (last) returned image
        self.assertEqual((self.dir / "cat_1.png").read_bytes(), png_bytes(16, 9))
        side = json.loads((self.dir / "cat_1.json").read_text())
        self.assertEqual(side["kind"], "generate")
        self.assertEqual(side["requested_size"], "1536x1024")
        self.assertEqual(side["request_id"], ["int_1", "int_2"])

    def test_generate_defaults(self):
        code, out, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir))
        self.assertEqual(code, 0, err)
        body = Mock.requests[0]["json"]
        self.assertEqual(body["response_format"]["image_size"], "1K")
        self.assertEqual(body["response_format"]["aspect_ratio"], "1:1")
        self.assertNotIn("background", body["response_format"])
        self.assertNotIn("generation_config", body)
        self.assertTrue(Path(json.loads(out)["files"][0]).name.startswith("draft-"))

    def test_pose_doll_command(self):
        """The exact command pose-doll's pose2image.py builds for the gpt-image skill."""
        a = self.dir / "input1.png"
        a.write_bytes(png_bytes(1024, 1024))
        b = self.dir / "input2.png"
        b.write_bytes(png_bytes(1024, 1024))
        meta = self.dir / "meta.json"
        meta.write_text(json.dumps({"character": "c.png", "input_files": ["c.png", "pose.png"], "prompt": "keep mine"}))
        help_out = subprocess.run([sys.executable, str(SCRIPT), "edit", "--help"], capture_output=True, text=True)
        self.assertEqual(help_out.returncode, 0)
        self.assertIn("--image", help_out.stdout)  # pose-doll checks this to pick the 'edit' command
        code, out, err = self.run_cli("edit", "--image", str(a), "--image", str(b), "--prompt", "Draw IMAGE 1 in the pose of IMAGE 2",
                                      "--quality", "medium", "--size", "1024x1024", "--format", "png", "--n", "1",
                                      "--name", "walk", "--out-dir", str(self.dir / "out"), "--meta-json", str(meta),
                                      "--complexity", "low", "--background", "transparent",
                                      "--release-prompt", "a knight walking")
        self.assertEqual(code, 0, err)
        body = Mock.requests[0]["json"]
        parts = body["input"]
        self.assertEqual([p["type"] for p in parts], ["text", "image", "text", "image", "text"])
        self.assertEqual(parts[0]["text"], "IMAGE 1:")
        self.assertEqual(base64.b64decode(parts[1]["data"]), a.read_bytes())
        self.assertEqual(parts[1]["mime_type"], "image/png")
        self.assertEqual(parts[2]["text"], "IMAGE 2:")
        self.assertEqual(parts[4]["text"], "Draw IMAGE 1 in the pose of IMAGE 2")
        result = json.loads(out)
        self.assertEqual(set(result), {"ok", "files", "model", "quality", "size", "elapsed_sec", "usage"})
        self.assertEqual([Path(f).name for f in result["files"]], ["walk.png"])
        side = json.loads((self.dir / "out" / "walk.json").read_text())
        self.assertEqual(side["kind"], "edit")
        self.assertEqual(side["prompt"], "Draw IMAGE 1 in the pose of IMAGE 2")  # not overwritten by --meta-json
        self.assertEqual(side["input_files"], ["c.png", "pose.png"])
        self.assertEqual(side["release_prompt"], "a knight walking")

    def test_edit_shape_follows_first_image(self):
        a = self.dir / "tall.png"
        a.write_bytes(png_bytes(90, 160))
        code, _, err = self.run_cli("edit", "--image", str(a), "--prompt", "x", "--out-dir", str(self.dir))
        self.assertEqual(code, 0, err)
        self.assertEqual(Mock.requests[0]["json"]["response_format"]["aspect_ratio"], "9:16")

    def test_release_of_an_edit_uses_its_release_prompt(self):
        a = self.dir / "c.png"
        a.write_bytes(png_bytes(1024, 1024))
        code, out, err = self.run_cli("edit", "--image", str(a), "--prompt", "IMAGE 1 walking", "--name", "d",
                                      "--out-dir", str(self.dir), "--release-prompt", "a knight walking to the left")
        self.assertEqual(code, 0, err)
        draft = json.loads(out)["files"][0]
        Path(draft).write_bytes(png_bytes(1024, 1024))
        code, out, err = self.run_cli("release", "--image", draft)
        self.assertEqual(code, 0, err)
        body = Mock.requests[-1]["json"]
        self.assertEqual(body["input"][0]["type"], "image")
        self.assertIn("a knight walking to the left", body["input"][1]["text"])
        self.assertEqual(body["response_format"]["image_size"], "4K")
        self.assertEqual(body["response_format"]["aspect_ratio"], "1:1")
        self.assertEqual(Path(json.loads(out)["files"][0]).name, "d-release.png")

    def test_release_upscale_sends_image_only(self):
        a = self.dir / "draft-1.png"
        a.write_bytes(png_bytes(1024, 1024))
        code, out, err = self.run_cli("release", "--image", str(a), "--mode", "upscale", "--quality", "max")
        self.assertEqual(code, 0, err)
        body = Mock.requests[0]["json"]
        self.assertEqual([p["type"] for p in body["input"]], ["image"])
        self.assertNotIn("aspect_ratio", body["response_format"])
        self.assertEqual(body["response_format"]["image_size"], "8K")
        self.assertEqual(body["generation_config"], {"image_config": {"task": "upscale"}})
        self.assertEqual(Path(json.loads(out)["files"][0]).name, "release-1.png")

    def test_release_of_a_gpt_image_draft_switches_model(self):
        a = self.dir / "draft-2.png"
        a.write_bytes(png_bytes(1536, 1024))
        a.with_suffix(".json").write_text(json.dumps({"prompt": "a dog", "model": "gpt-image-2.5-sunburst"}))
        code, _, err = self.run_cli("release", "--image", str(a))
        self.assertEqual(code, 0, err)
        self.assertEqual(Mock.requests[0]["json"]["model"], "gemini-nano-banana-3")
        self.assertEqual(Mock.requests[0]["json"]["response_format"]["aspect_ratio"], "3:2")

    def test_errors_before_any_request(self):
        cases = [
            (("generate", "--prompt", "x", "--model", "gpt-image-2.5-sunburst"), "OpenAI model"),
            (("generate", "--prompt", "x", "--format", "webp"), "PNG or JPEG"),
            (("generate", "--prompt", "x", "--format", "jpeg", "--background", "transparent"), "needs --format png"),
            (("generate", "--prompt", "x", "--size", "big"), "Bad --size"),
            (("generate", "--prompt", "x", "--n", "0"), "--n must be"),
            (("edit", "--image", str(self.dir / "missing.png"), "--prompt", "x"), "Image not found"),
            (("release", "--image", str(self.dir / "missing.png")), "Image not found"),
        ]
        for args, msg in cases:
            code, _, err = self.run_cli(*args)
            self.assertEqual(code, 1, args)
            self.assertIn(msg, json.loads(err)["error"])
        bad = self.dir / "a.gif"
        bad.write_bytes(b"GIF89a")
        code, _, err = self.run_cli("edit", "--image", str(bad), "--prompt", "x")
        self.assertIn("Unsupported image type", json.loads(err)["error"])
        nosidecar = self.dir / "up.png"
        nosidecar.write_bytes(png_bytes(64, 64))
        code, _, err = self.run_cli("release", "--image", str(nosidecar))
        self.assertIn("No prompt", json.loads(err)["error"])
        self.assertEqual(Mock.requests, [])

    def no_key_env(self):
        return {k: v for k, v in self.env.items() if k != "NANOBANANA_API_KEY"}

    def test_missing_key(self):
        code, _, err = self.run_cli("generate", "--prompt", "x", env=self.no_key_env())
        self.assertEqual(code, 1)
        self.assertIn("API key not found", json.loads(err)["error"])
        self.assertIn(".gemini_key", json.loads(err)["error"])
        self.assertNotIn("test-key", err)

    def test_gemini_api_key_env_also_works(self):
        env = dict(self.no_key_env(), GEMINI_API_KEY="gemini-key")
        code, _, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir), env=env)
        self.assertEqual(code, 0, err)
        self.assertEqual(Mock.requests[0]["key"], "gemini-key")

    def test_key_from_dotenv_in_working_dir(self):
        (self.dir / ".env").write_text('export GEMINI_API_KEY="other"\nNANOBANANA_API_KEY="dotenv-key"\n')
        code, out, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir), env=self.no_key_env())
        self.assertEqual(code, 0, err)
        self.assertEqual(Mock.requests[0]["key"], "dotenv-key")  # NANOBANANA_API_KEY wins
        self.assertNotIn("dotenv-key", out + err)

    def test_key_from_home_gemini_key(self):
        key_file = Path(self.home.name) / ".gemini_key"
        key_file.write_text("NANOBANANA_API_KEY=home-key\n")
        try:
            code, out, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir), env=self.no_key_env())
        finally:
            key_file.unlink()
        self.assertEqual(code, 0, err)
        self.assertEqual(Mock.requests[0]["key"], "home-key")
        self.assertNotIn("home-key", out + err)

    def test_api_error_and_blocked_reply(self):
        Mock.reply = (400, {"error": {"code": 400, "message": "bad ratio", "status": "INVALID_ARGUMENT"}})
        code, _, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(err)["error"], "Gemini API error 400: INVALID_ARGUMENT bad ratio")
        Mock.reply = (200, {"id": "i", "steps": [{"type": "model_output", "content": [{"type": "text", "text": "I can't draw that."}]}]})
        code, _, err = self.run_cli("generate", "--prompt", "x", "--out-dir", str(self.dir))
        self.assertEqual(code, 1)
        self.assertIn("I can't draw that.", json.loads(err)["error"])
        self.assertEqual(list(self.dir.glob("*.png")), [])


# The gpt-image skill's command line (gpt-image/scripts/gpt_image.py in Sinme52/gpt-image), as
# {command: {option: (required, repeatable, choices, default)}}. "*" = default not compared
# (--model and --out-dir differ by design). Update this when gpt-image's command line changes.
_Q = ("low", "medium", "high", "xhigh", "max", "auto")
_C = ("low", "medium", "high")
_F = ("png", "jpeg", "webp")
_B = ("transparent", "opaque", "auto")
GPT_IMAGE_CLI = {
    "generate": {
        "--prompt": (True, False, None, None), "--quality": (False, False, _Q, "medium"),
        "--complexity": (False, False, _C, None), "--model": (False, False, None, "*"),
        "--size": (False, False, None, "1024x1024"), "--format": (False, False, _F, "png"),
        "--background": (False, False, _B, None), "--n": (False, False, None, 1),
        "--name": (False, False, None, None), "--out-dir": (False, False, None, "*"),
    },
    "edit": {
        "--image": (True, True, None, None), "--prompt": (True, False, None, None),
        "--quality": (False, False, _Q, "medium"), "--complexity": (False, False, _C, None),
        "--model": (False, False, None, "*"), "--size": (False, False, None, None),
        "--format": (False, False, _F, "png"), "--background": (False, False, _B, None),
        "--n": (False, False, None, 1), "--name": (False, False, None, None),
        "--out-dir": (False, False, None, "*"), "--release-prompt": (False, False, None, None),
        "--meta-json": (False, False, None, None),
    },
    "release": {
        "--image": (True, False, None, None), "--prompt": (False, False, None, None),
        "--mode": (False, False, ("edit", "regenerate"), "edit"), "--quality": (False, False, _Q, "xhigh"),
        "--complexity": (False, False, _C, None), "--model": (False, False, None, None),
        "--size": (False, False, None, None), "--format": (False, False, _F, None),
        "--background": (False, False, _B, None), "--name": (False, False, None, None),
        "--out-dir": (False, False, None, None),
    },
}


class SameInterfaceAsGptImage(unittest.TestCase):
    """Every option gpt_image.py takes must be accepted by nano_image.py, with the same defaults."""

    def test_options_are_a_superset(self):
        parser = load(SCRIPT, "nano_image").build_parser()
        sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction").choices
        self.assertEqual(set(GPT_IMAGE_CLI), set(sub))
        for cmd, options in GPT_IMAGE_CLI.items():
            ours = {o: a for a in sub[cmd]._actions for o in a.option_strings}
            for opt, (required, repeat, choices, default) in options.items():
                with self.subTest(command=cmd, option=opt):
                    self.assertIn(opt, ours)
                    a = ours[opt]
                    self.assertEqual(a.required, required)
                    self.assertEqual(a.__class__.__name__ == "_AppendAction", repeat)
                    if choices:
                        self.assertTrue(set(choices) <= set(a.choices or ()), a.choices)
                    if default != "*":
                        self.assertEqual(a.default, default)


if __name__ == "__main__":
    unittest.main()

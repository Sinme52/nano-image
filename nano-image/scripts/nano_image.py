#!/usr/bin/env python3
"""Google Nano Banana (Gemini image model) client for the nano-image skill.

The command line is the same as the gpt-image skill's scripts/gpt_image.py, so
tools that call that script (pose-doll and others) can call this one instead,
for example with GPT_IMAGE_SCRIPT=/path/to/nano-image/scripts/nano_image.py.

Three subcommands, as in gpt-image:
  generate  Draft image from a prompt (default quality: medium).
  edit      New image from a prompt plus one or more reference images.
  release   Re-render a draft at a higher resolution, keeping its composition
            (or --mode upscale: Nano Banana's own upscaler, no prompt).

How the shared options map onto Nano Banana:
  --size        the shape of the picture: WxH, a ratio such as 16:9, or auto.
                It becomes the nearest aspect ratio the model offers.
  --quality     the resolution tier: low/medium -> 1K, high -> 2K,
                xhigh -> 4K, max -> 8K, auto -> the model's default.
  --complexity  the thinking level: low -> minimal, medium, high.
  --n           sends one request per image.

Uses the Gemini Interactions API. Standard library only. The API key is read
from NANOBANANA_API_KEY (or GEMINI_API_KEY), falling back to a .env file in the
skill root or the working directory, then ~/.gemini_key. The key is never printed.
"""

import argparse
import base64
import datetime as _dt
import json
import math
import os
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
API_KEY_NAMES = ("NANOBANANA_API_KEY", "GEMINI_API_KEY")  # first one found wins
HOME_KEY_FILE = ".gemini_key"  # ~/.gemini_key, written as NANOBANANA_API_KEY=...
BASE_URL_ENV = "GEMINI_BASE_URL"  # override for proxies / local testing
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
API_REVISION = "2026-05-20"  # the revision the Nano Banana 3 docs use

DEFAULT_MODEL = "gemini-nano-banana-3"
QUALITIES = ("low", "medium", "high", "xhigh", "max", "auto")
COMPLEXITIES = ("low", "medium", "high")
DRAFT_QUALITY = "medium"
RELEASE_QUALITY = "xhigh"
IMAGE_SIZE_FOR_QUALITY = {"low": "1K", "medium": "1K", "high": "2K", "xhigh": "4K", "max": "8K", "auto": None}
THINKING_FOR_COMPLEXITY = {"low": "minimal", "medium": "medium", "high": "high"}
ASPECT_RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9",
                 "1:4", "4:1", "1:8", "8:1")
FORMATS = ("png", "jpeg", "webp")  # webp is accepted for gpt-image compatibility, then refused
MIME_FOR_FORMAT = {"png": "image/png", "jpeg": "image/jpeg"}
MAX_EDIT_IMAGES = 14  # Nano Banana 3 takes up to 14 reference images
REQUEST_TIMEOUT = 600  # 4K/8K renders and upscales can take minutes

RELEASE_INSTRUCTION = (
    "Re-render this exact image as a final, release-quality version at a higher resolution. "
    "Keep the composition, framing, subjects, poses, colors, lighting, style "
    "and any text exactly as they are. Do not add, remove or move anything. "
    "Only increase detail, sharpness and clean up artifacts."
)


class SkillError(Exception):
    pass


# ---------------------------------------------------------------- config

def _key_from_env_file(env_file):
    if not env_file.is_file():
        return None
    found = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export "):].strip()
        if name in API_KEY_NAMES:
            value = value.strip().strip('"').strip("'")
            if value:
                found[name] = value
    for name in API_KEY_NAMES:
        if name in found:
            return found[name]
    return None


def load_api_key():
    for name in API_KEY_NAMES:
        key = os.environ.get(name, "").strip()
        if key:
            return key
    candidates = [SKILL_ROOT / ".env", Path.cwd() / ".env", Path.home() / HOME_KEY_FILE]
    for env_file in candidates:
        key = _key_from_env_file(env_file)
        if key:
            return key
    raise SkillError(
        f"API key not found. Set the environment variable {API_KEY_NAMES[0]}, "
        f"or put '{API_KEY_NAMES[0]}=...' in one of: "
        + ", ".join(str(p) for p in candidates)
    )


def base_url():
    return os.environ.get(BASE_URL_ENV, DEFAULT_BASE_URL).rstrip("/")


def default_out_dir():
    claude_ai_outputs = Path("/mnt/user-data/outputs")
    if claude_ai_outputs.is_dir():
        return claude_ai_outputs
    return Path.cwd() / "nano-image-outputs"


def check_model(model):
    if model.startswith(("gpt-image", "dall-e", "chatgpt-image")):
        raise SkillError(
            f"'{model}' is an OpenAI model; this is the nano-image skill. "
            "Use the gpt-image skill for it, or pass a Gemini image model ID "
            f"(default: {DEFAULT_MODEL})."
        )


def check_format(fmt, background):
    if fmt == "webp":
        raise SkillError("Nano Banana returns PNG or JPEG only: use --format png or jpeg.")
    if fmt == "jpeg" and background == "transparent":
        raise SkillError("A transparent background needs --format png.")


# ---------------------------------------------------------------- sizes

def image_size(path_or_bytes):
    """Return (width, height) for PNG/JPEG/WebP, or None if unknown."""
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + seg_len
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X":
            return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L":
            b = data[21:25]
            w = 1 + (((b[1] & 0x3F) << 8) | b[0])
            h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
            return w, h
    return None


def nearest_ratio(w, h):
    """The offered aspect ratio closest to w:h (compared on a log scale)."""
    target = math.log(w / h)
    def dist(r):
        a, b = (int(x) for x in r.split(":"))
        return abs(math.log(a / b) - target)
    return min(ASPECT_RATIOS, key=dist)


def aspect_ratio_for(size):
    """--size (WxH, W:H or auto) -> an aspect ratio string, or None for the model's choice."""
    if not size or size == "auto":
        return None
    for sep in ("x", ":"):
        if sep in size:
            try:
                w, h = (int(v) for v in size.lower().split(sep))
            except ValueError:
                break
            if w > 0 and h > 0:
                return nearest_ratio(w, h)
    raise SkillError(f"Bad --size '{size}': use WxH (e.g. 1536x1024), a ratio (e.g. 16:9) or auto.")


def mime_for(path):
    ext = Path(path).suffix.lower()
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp"}.get(ext, "application/octet-stream")


def sniff_ext(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:2] == b"\xff\xd8":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


# ---------------------------------------------------------------- HTTP

def _post(path, body, api_key):
    url = f"{base_url()}/{path}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
    req.add_header("x-goog-api-key", api_key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Api-Revision", API_REVISION)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(detail)["error"]
            detail = f"{err.get('status', '')} {err.get('message', '')}".strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        raise SkillError(f"Gemini API error {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise SkillError(
            f"Could not reach {url}: {e.reason}. If this runs on claude.ai, allow network "
            "egress to generativelanguage.googleapis.com in Settings > Capabilities."
        ) from None
    return payload, time.time() - started


def image_part(path):
    mime = mime_for(path)
    if mime == "application/octet-stream":
        raise SkillError(f"Unsupported image type (use PNG, JPEG or WebP): {path}")
    return {"type": "image", "mime_type": mime,
            "data": base64.b64encode(Path(path).read_bytes()).decode("ascii")}


def interaction_body(model, input_parts, *, aspect_ratio, image_size_tier, fmt, background,
                     thinking=None, task=None):
    response_format = {"type": "image", "mime_type": MIME_FOR_FORMAT[fmt]}
    if background:
        response_format["background"] = background
    if aspect_ratio:
        response_format["aspect_ratio"] = aspect_ratio
    if image_size_tier:
        response_format["image_size"] = image_size_tier
    body = {"model": model, "input": input_parts, "response_format": response_format}
    generation_config = {}
    if thinking:
        generation_config["thinking_level"] = thinking
    if task:
        generation_config["image_config"] = {"task": task}
    if generation_config:
        body["generation_config"] = generation_config
    return body


def output_images(payload):
    """The final image (bytes) of an interaction, plus any text the model wrote."""
    images, texts = [], []
    for step in payload.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if block.get("type") == "image" and block.get("data"):
                images.append(base64.b64decode(block["data"]))
            elif block.get("type") == "text" and block.get("text"):
                texts.append(block["text"])
    return images, " ".join(texts)


def run_requests(body, n, api_key):
    """Send the request n times (one image each). Returns (images, ids, usage list, seconds)."""
    images, ids, usages, elapsed = [], [], [], 0.0
    for _ in range(n):
        payload, secs = _post("interactions", body, api_key)
        elapsed += secs
        got, text = output_images(payload)
        if not got:
            why = text or json.dumps(payload, ensure_ascii=False)[:500]
            raise SkillError(f"API returned no image (it may have been blocked): {why}")
        images.append(got[-1])  # the last image is the result; earlier ones would be interim
        ids.append(payload.get("id"))
        usages.append(payload.get("usage") or payload.get("usage_metadata"))
    return images, ids, usages, elapsed


# ---------------------------------------------------------------- output

def sidecar_path(image_path):
    return Path(image_path).with_suffix(".json")


def read_sidecar(image_path):
    p = sidecar_path(image_path)
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def save_results(images, out_dir, stem, fmt, meta):
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for idx, data in enumerate(images):
        suffix = f"_{idx + 1}" if len(images) > 1 else ""
        ext = sniff_ext(data) or ("jpg" if fmt == "jpeg" else fmt)
        path = out_dir / f"{stem}{suffix}.{ext}"
        path.write_bytes(data)
        saved.append(path)
    dims = image_size(images[0])
    meta["size"] = f"{dims[0]}x{dims[1]}" if dims else meta.get("size")
    for path in saved:
        sidecar_path(path).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return saved


def timestamp():
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def now():
    return _dt.datetime.now().isoformat(timespec="seconds")


def usage_summary(usages):
    usages = [u for u in usages if u]
    if not usages:
        return None
    return usages[0] if len(usages) == 1 else usages


# ---------------------------------------------------------------- commands

def cmd_generate(args):
    check_model(args.model)
    check_format(args.format, args.background)
    api_key = load_api_key()
    ratio = aspect_ratio_for(args.size)
    tier = IMAGE_SIZE_FOR_QUALITY[args.quality]
    thinking = THINKING_FOR_COMPLEXITY.get(args.complexity)
    body = interaction_body(args.model, [{"type": "text", "text": args.prompt}], aspect_ratio=ratio,
                            image_size_tier=tier, fmt=args.format, background=args.background, thinking=thinking)
    images, ids, usages, elapsed = run_requests(body, args.n, api_key)
    meta = {
        "kind": "draft" if args.quality == DRAFT_QUALITY else "generate",
        "prompt": args.prompt,
        "model": args.model,
        "quality": args.quality,
        "image_size": tier,
        "complexity": args.complexity,
        "thinking_level": thinking,
        "requested_size": args.size,
        "aspect_ratio": ratio,
        "size": args.size,
        "output_format": args.format,
        "background": args.background,
        "created_at": now(),
        "request_id": ids[0] if len(ids) == 1 else ids,
        "elapsed_sec": round(elapsed, 1),
        "usage": usage_summary(usages),
    }
    stem = args.name or f"draft-{timestamp()}"
    saved = save_results(images, Path(args.out_dir), stem, args.format, meta)
    report(saved, meta)


def cmd_edit(args):
    check_model(args.model)
    check_format(args.format, args.background)
    api_key = load_api_key()
    paths = [Path(p) for p in args.image]
    if len(paths) > MAX_EDIT_IMAGES:
        raise SkillError(f"Too many input images: {len(paths)} (at most {MAX_EDIT_IMAGES}).")
    parts = []
    for i, src in enumerate(paths):
        if not src.is_file():
            raise SkillError(f"Image not found: {src}")
        part = image_part(src)
        parts += [{"type": "text", "text": f"IMAGE {i + 1}:"}, part]
    parts.append({"type": "text", "text": args.prompt})

    extra = {}
    if args.meta_json:
        try:
            extra = json.loads(Path(args.meta_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SkillError(f"Could not read --meta-json {args.meta_json}: {e}") from None
        if not isinstance(extra, dict):
            raise SkillError("--meta-json must hold a JSON object")

    size = args.size
    if not size:
        dims = image_size(paths[0])
        size = f"{dims[0]}x{dims[1]}" if dims else "auto"
    ratio = aspect_ratio_for(size)
    tier = IMAGE_SIZE_FOR_QUALITY[args.quality]
    thinking = THINKING_FOR_COMPLEXITY.get(args.complexity)
    body = interaction_body(args.model, parts, aspect_ratio=ratio, image_size_tier=tier,
                            fmt=args.format, background=args.background, thinking=thinking)
    images, ids, usages, elapsed = run_requests(body, args.n, api_key)
    meta = {
        "kind": "edit",
        "prompt": args.prompt,
        "input_images": [str(p) for p in paths],
        "model": args.model,
        "quality": args.quality,
        "image_size": tier,
        "complexity": args.complexity,
        "thinking_level": thinking,
        "requested_size": size,
        "aspect_ratio": ratio,
        "size": size,
        "output_format": args.format,
        "background": args.background,
        "created_at": now(),
        "request_id": ids[0] if len(ids) == 1 else ids,
        "elapsed_sec": round(elapsed, 1),
        "usage": usage_summary(usages),
    }
    if args.release_prompt:
        meta["release_prompt"] = args.release_prompt
    for k, v in extra.items():  # caller's own notes; never overwrite the fields above
        meta.setdefault(k, v)
    stem = args.name or f"edit-{timestamp()}"
    saved = save_results(images, Path(args.out_dir), stem, args.format, meta)
    report(saved, meta)


def cmd_release(args):
    src = Path(args.image)
    if not src.is_file():
        raise SkillError(f"Image not found: {src}")
    draft = read_sidecar(src)
    model = args.model or draft.get("model") or DEFAULT_MODEL
    if model.startswith(("gpt-image", "dall-e", "chatgpt-image")) and not args.model:
        model = DEFAULT_MODEL  # a draft made by gpt-image: finish it with Nano Banana
    check_model(model)
    fmt = args.format or draft.get("output_format") or "png"
    background = args.background or draft.get("background")
    check_format(fmt, background)

    prompt = args.prompt or draft.get("release_prompt") or draft.get("prompt")
    if args.mode != "upscale" and not prompt:
        raise SkillError(
            "No prompt for this image: no sidecar JSON was found next to it. "
            "Pass --prompt with a description of the image, or use --mode upscale."
        )
    api_key = load_api_key()
    tier = IMAGE_SIZE_FOR_QUALITY[args.quality]
    thinking = THINKING_FOR_COMPLEXITY.get(args.complexity or draft.get("complexity"))

    size = args.size
    if not size:
        dims = image_size(src)
        size = f"{dims[0]}x{dims[1]}" if dims else (draft.get("requested_size") or draft.get("size") or "auto")
    ratio = aspect_ratio_for(size)

    if args.mode == "upscale":
        # The upscaler takes the image alone: no text and no aspect ratio (both are refused).
        body = interaction_body(model, [image_part(src)], aspect_ratio=None, image_size_tier=tier or "2K",
                                fmt=fmt, background=background, task="upscale")
    elif args.mode == "edit":
        parts = [image_part(src), {"type": "text", "text": f"{RELEASE_INSTRUCTION}\n\nImage description: {prompt}"}]
        body = interaction_body(model, parts, aspect_ratio=ratio, image_size_tier=tier, fmt=fmt,
                                background=background, thinking=thinking)
    else:
        body = interaction_body(model, [{"type": "text", "text": prompt}], aspect_ratio=ratio,
                                image_size_tier=tier, fmt=fmt, background=background, thinking=thinking)

    images, ids, usages, elapsed = run_requests(body, 1, api_key)
    meta = {
        "kind": "release",
        "mode": args.mode,
        "source_image": str(src),
        "prompt": prompt,
        "model": model,
        "quality": args.quality,
        "image_size": tier or ("2K" if args.mode == "upscale" else None),
        "complexity": args.complexity or draft.get("complexity"),
        "thinking_level": thinking if args.mode != "upscale" else None,
        "requested_size": size,
        "aspect_ratio": ratio if args.mode != "upscale" else None,
        "size": size,
        "output_format": fmt,
        "background": background,
        "created_at": now(),
        "request_id": ids[0],
        "elapsed_sec": round(elapsed, 1),
        "usage": usage_summary(usages),
    }
    out_dir = Path(args.out_dir) if args.out_dir else src.parent
    if args.name:
        stem = args.name
    elif src.stem.startswith("draft-"):
        stem = f"release-{src.stem[len('draft-'):]}"
    else:
        stem = f"{src.stem}-release"
    saved = save_results(images, out_dir, stem, fmt, meta)
    report(saved, meta)


def report(saved, meta):
    print(json.dumps({
        "ok": True,
        "files": [str(p) for p in saved],
        "model": meta["model"],
        "quality": meta["quality"],
        "size": meta["size"],
        "elapsed_sec": meta["elapsed_sec"],
        "usage": meta.get("usage"),
    }, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- CLI

QUALITY_HELP = "resolution: low/medium=1K, high=2K, xhigh=4K, max=8K, auto=model default"
COMPLEXITY_HELP = "thinking level: low=minimal, medium, high (default: the model's own, medium)"
SIZE_HELP = "shape of the picture: WxH (e.g. 1536x1024), a ratio (e.g. 16:9) or auto; becomes the nearest aspect ratio"


def build_parser():
    p = argparse.ArgumentParser(description="Nano Banana (Gemini) image generator, gpt-image compatible")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="create a draft image (default: medium = 1K)")
    g.add_argument("--prompt", required=True)
    g.add_argument("--quality", default=DRAFT_QUALITY, choices=QUALITIES, help=QUALITY_HELP)
    g.add_argument("--complexity", choices=COMPLEXITIES, help=COMPLEXITY_HELP)
    g.add_argument("--model", default=DEFAULT_MODEL)
    g.add_argument("--size", default="1024x1024", help=SIZE_HELP)
    g.add_argument("--format", default="png", choices=FORMATS)
    g.add_argument("--background", choices=("transparent", "opaque", "auto"))
    g.add_argument("--n", type=int, default=1)
    g.add_argument("--name", help="output file stem (no extension)")
    g.add_argument("--out-dir", default=str(default_out_dir()))
    g.set_defaults(func=cmd_generate)

    e = sub.add_parser("edit", help="create an image from a prompt and reference images (default: medium = 1K)")
    e.add_argument("--image", action="append", required=True,
                   help=f"input image (PNG/JPEG/WebP); repeat for several (up to {MAX_EDIT_IMAGES}), "
                        "in the order the prompt refers to them")
    e.add_argument("--prompt", required=True, help="what to draw; refer to the inputs as IMAGE 1, IMAGE 2, ...")
    e.add_argument("--quality", default=DRAFT_QUALITY, choices=QUALITIES, help=QUALITY_HELP)
    e.add_argument("--complexity", choices=COMPLEXITIES, help=COMPLEXITY_HELP)
    e.add_argument("--model", default=DEFAULT_MODEL)
    e.add_argument("--size", help="defaults to the first image's shape; " + SIZE_HELP)
    e.add_argument("--format", default="png", choices=FORMATS)
    e.add_argument("--background", choices=("transparent", "opaque", "auto"))
    e.add_argument("--n", type=int, default=1)
    e.add_argument("--name", help="output file stem (no extension); several images get _1, _2, ...")
    e.add_argument("--out-dir", default=str(default_out_dir()))
    e.add_argument("--release-prompt",
                   help="plain description of the result, stored for a later 'release' (the edit prompt refers to the inputs)")
    e.add_argument("--meta-json", help="JSON file with extra fields to store in the sidecar (for tools that call this script)")
    e.set_defaults(func=cmd_edit)

    r = sub.add_parser("release", help="re-render a draft image at a higher resolution (default: xhigh = 4K)")
    r.add_argument("--image", required=True, help="path to the draft image")
    r.add_argument("--prompt", help="defaults to the prompt in the draft's sidecar JSON")
    r.add_argument("--mode", default="edit", choices=("edit", "regenerate", "upscale"),
                   help="edit: re-render the draft itself (keeps composition); "
                        "regenerate: run the prompt again from scratch; "
                        "upscale: Nano Banana's upscaler (no prompt, keeps the picture as it is)")
    r.add_argument("--quality", default=RELEASE_QUALITY, choices=QUALITIES, help=QUALITY_HELP)
    r.add_argument("--complexity", choices=COMPLEXITIES, help=COMPLEXITY_HELP)
    r.add_argument("--model", help="defaults to the draft's model")
    r.add_argument("--size", help="defaults to the draft image's shape")
    r.add_argument("--format", choices=FORMATS)
    r.add_argument("--background", choices=("transparent", "opaque", "auto"))
    r.add_argument("--name", help="output file stem (no extension)")
    r.add_argument("--out-dir", help="defaults to the draft image's folder")
    r.set_defaults(func=cmd_release)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "n", 1) < 1:
            raise SkillError("--n must be 1 or more")
        args.func(args)
    except SkillError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

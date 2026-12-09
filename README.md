# nano-image

English | [日本語](README.ja.md)

`nano-image` is a Claude skill that makes images with Google's Nano Banana (Gemini image models). The default model is Nano Banana 3 (`gemini-nano-banana-3`).

**It has the same command line as the [gpt-image](https://github.com/Sinme52/gpt-image) skill.** The `generate` / `edit` / `release` subcommands, options, sidecar JSON and success/error JSON are the same, so tools that call the gpt-image script (such as pose-doll) can generate with Nano Banana instead.

- Makes drafts at `medium` (1K) by default
- Generates from your own images, such as character sheets and pose references (`edit`, up to 14 images)
- Ask for a "release" version, and it redraws the draft at `xhigh` (4K) while keeping the composition; `--mode upscale` uses Nano Banana's own upscaler instead
- Python standard library only (nothing to install)

## Layout

```
nano-image/
├── SKILL.md                   # instructions for Claude
├── scripts/nano_image.py     # generate / edit / release
└── .env.example
```

## Install

### claude.ai

1. Download the skill zip [`nano-image-skill.zip`](https://github.com/Sinme52/nano-image/raw/main/nano-image-skill.zip), or build it from the `nano-image` folder:

   ```bash
   zip -r nano-image-skill.zip nano-image -x '*/.env' '*/__pycache__/*' '*.DS_Store'
   ```

2. Upload it in Settings > Capabilities > Skills
3. Allow network egress to `generativelanguage.googleapis.com` in Settings > Capabilities

### Claude Code (plugin)

This repository is also a plugin marketplace. In Claude Code:

```text
/plugin install nano-image --marketplace Sinme52/nano-image
```

On Claude Code older than 2.1.275, add the marketplace first:

```text
/plugin marketplace add Sinme52/nano-image
/plugin install nano-image@nano-image
```

### Plugin zip

Where a plugin zip is asked for, use [`nano-image.zip`](https://github.com/Sinme52/nano-image/raw/main/nano-image.zip). It holds the same skill as a plugin:

```
.claude-plugin/plugin.json
skills/nano-image/SKILL.md
skills/nano-image/scripts/nano_image.py
skills/nano-image/.env.example
```

### Claude Code (local)

```bash
cp -r nano-image ~/.claude/skills/
```

## API key

Create a key in Google AI Studio. Nano Banana 3 is only available on the paid tier of the Gemini API. The key is looked up in this order:

1. The environment variable `NANOBANANA_API_KEY` (or `GEMINI_API_KEY`)
2. `.env` in the skill folder
3. `.env` in the directory the script runs from
4. `~/.gemini_key` in your home folder

See `.env.example` for the format. `.env` files are ignored by git.

## Usage

Ask Claude, for example "make a picture of ... with Nano Banana". You can also run the script directly:

```bash
# Draft (medium = 1K)
python3 nano-image/scripts/nano_image.py generate --prompt "..." --size 16:9

# From reference images. Refer to the inputs as IMAGE 1, IMAGE 2, ... in the prompt
python3 nano-image/scripts/nano_image.py edit --image character.png --image pose.png \
  --prompt "Draw the character from IMAGE 1 in the pose of IMAGE 2 ..." --release-prompt "a knight walking to the left"

# Release (xhigh = 4K). The prompt and shape come from the draft's sidecar JSON
python3 nano-image/scripts/nano_image.py release --image nano-image-outputs/draft-xxxx.png

# Upscale to 8K without changing the picture
python3 nano-image/scripts/nano_image.py release --image draft.png --mode upscale --quality max
```

### Options that mean something different from gpt-image

| Option | Meaning with Nano Banana |
|---|---|
| `--quality` | Resolution: `low`/`medium` = 1K, `high` = 2K, `xhigh` = 4K, `max` = 8K |
| `--size` | Shape: WxH, a ratio such as `16:9`, or `auto`; becomes the nearest of 14 aspect ratios (1:1 to 8:1) |
| `--complexity` | Thinking level: `low` = minimal, `medium`, `high` |
| `--n` | Sends one request per image |
| `--format` | `png` or `jpeg` (no `webp`) |

## Using it from pose-doll

pose-doll takes another image script through the `GPT_IMAGE_SCRIPT` environment variable:

```bash
GPT_IMAGE_SCRIPT=~/.claude/skills/nano-image/scripts/nano_image.py \
  python3 <pose-doll>/scripts/pose2image.py ...
```

Without `--model` it uses Nano Banana 3. Passing `--model gpt-image-...` is an error.

## Tests

The tests run the CLI against a local mock of the Gemini API (no network, no cost), and check that it accepts every option of the gpt-image skill.

```bash
python3 -m unittest discover -s tests
```

`nano-image-skill.zip` and `nano-image.zip` must match the `nano-image/` folder. The plugin's `plugin.json` takes its name from `SKILL.md`, and its description (500 characters at most, as the Claude apps require) and version from `.claude-plugin/marketplace.json`. After changing anything in `nano-image/`, raise the version in `marketplace.json` (so installed plugins pick up the change), rebuild and check both zips, then commit them:

```bash
python3 tools/check_zip.py --build
```

GitHub Actions runs the tests and the zip check on every push to `main` and every pull request.

## Notes

- API usage is billed to your Google account. Roughly $0.034 per image at 1K, $0.11 at 4K and $0.34 at 8K (December 2026).
- Images carry Google's invisible SynthID watermark and C2PA Content Credentials.
- Checked against the real API on 2026-12-09: `generate`, `edit` with a transparent background, and `release --mode upscale`.

## License

[MIT License](LICENSE)

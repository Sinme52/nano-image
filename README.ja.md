# nano-image

[English](README.md) | 日本語

Claude から Google の Nano Banana（Gemini の画像モデル）を呼び出して画像を作る Claude スキル `nano-image` です。既定のモデルは Nano Banana 3（`gemini-nano-banana-3`）です。

**コマンドは [gpt-image](https://github.com/Sinme52/gpt-image) スキルと同じです。** `generate` / `edit` / `release` のサブコマンド、オプション、サイドカー JSON、成功時・失敗時の JSON が共通なので、pose-doll のように gpt-image のスクリプトを呼ぶツールからも、そのまま Nano Banana で生成できます。

- 通常は `medium`（1K）で下書きを作成
- キャラ設定画やポーズ参照など、手元の画像を入力にした生成（`edit`、最大14枚）
- 「リリース用に」と頼むと、下書きを入力にして構図を保ったまま `xhigh`（4K）で再出力。`--mode upscale` で Nano Banana の拡大機能も使える
- Python 標準ライブラリのみで動作（追加インストール不要）

## 構成

```
nano-image/
├── SKILL.md                   # Claude 向けの手順
├── scripts/nano_image.py     # generate / edit / release
└── .env.example
```

## インストール

### claude.ai

1. このリポジトリのスキルの zip [`nano-image-skill.zip`](https://github.com/Sinme52/nano-image/raw/main/nano-image-skill.zip) をダウンロードする。または `nano-image` フォルダから自分で zip を作る

   ```bash
   zip -r nano-image-skill.zip nano-image -x '*/.env' '*/__pycache__/*' '*.DS_Store'
   ```

2. claude.ai の 設定 > 機能 > スキル から zip をアップロード
3. 設定 > 機能 のネットワーク通信で `generativelanguage.googleapis.com` を許可する

### Claude Code（プラグイン）

このリポジトリはプラグインのマーケットプレイスにもなっています。Claude Code で次を実行します。

```text
/plugin install nano-image --marketplace Sinme52/nano-image
```

Claude Code が 2.1.275 より古いときは、先にマーケットプレイスを追加します。

```text
/plugin marketplace add Sinme52/nano-image
/plugin install nano-image@nano-image
```

### プラグインの zip

プラグインの zip を求められる所では、[`nano-image.zip`](https://github.com/Sinme52/nano-image/raw/main/nano-image.zip) を使います。中身は同じスキルを、プラグインの形にしたものです。

```
.claude-plugin/plugin.json
skills/nano-image/SKILL.md
skills/nano-image/scripts/nano_image.py
skills/nano-image/.env.example
```

### Claude Code（ローカル）

```bash
cp -r nano-image ~/.claude/skills/
```

## API キーの設定

キーは Google AI Studio で作ります。Nano Banana 3 は Gemini API の有料枠でだけ使えます。キーは次の順に探します。

1. 環境変数 `NANOBANANA_API_KEY`（または `GEMINI_API_KEY`）
2. スキルフォルダ直下の `.env`
3. スクリプトを実行したディレクトリの `.env`
4. ホームの `~/.gemini_key`

`.env` の書式は `.env.example` を参照してください。`.env` は `.gitignore` で除外しています。

## 使い方

Claude に「Nano Banana で〜を作って」と頼むだけで使えます。スクリプトを直接実行することもできます。

```bash
# 下書き (medium = 1K)
python3 nano-image/scripts/nano_image.py generate --prompt "..." --size 16:9

# 参照画像を使って作る。入力画像はプロンプトの中で IMAGE 1, IMAGE 2 ... と呼ぶ
python3 nano-image/scripts/nano_image.py edit --image character.png --image pose.png \
  --prompt "Draw the character from IMAGE 1 in the pose of IMAGE 2 ..." --release-prompt "a knight walking to the left"

# リリース (xhigh = 4K)。プロンプトと形は下書きのサイドカー JSON から引き継ぐ
python3 nano-image/scripts/nano_image.py release --image nano-image-outputs/draft-xxxx.png

# 絵を変えずに 8K へ拡大
python3 nano-image/scripts/nano_image.py release --image draft.png --mode upscale --quality max
```

### gpt-image と意味が違うオプション

| オプション | Nano Banana での意味 |
|---|---|
| `--quality` | 解像度。`low`／`medium` = 1K、`high` = 2K、`xhigh` = 4K、`max` = 8K |
| `--size` | 絵の形。WxH・`16:9` のような比・`auto`。一番近い縦横比（1:1〜8:1 の 14 種類）になる |
| `--complexity` | 考える量（thinking level）。`low` = minimal、`medium`、`high` |
| `--n` | 1 枚ずつ n 回リクエストする |
| `--format` | `png` か `jpeg`（`webp` は不可） |

## pose-doll から使う

pose-doll は環境変数 `GPT_IMAGE_SCRIPT` で画像生成のスクリプトを差し替えられます。

```bash
GPT_IMAGE_SCRIPT=~/.claude/skills/nano-image/scripts/nano_image.py \
  python3 <pose-doll>/scripts/pose2image.py ...
```

`--model` を付けなければ Nano Banana 3 で生成します。`--model gpt-image-...` を渡すとエラーになります。

## テスト

Gemini API を模した手元のサーバーに対して、送信内容と保存結果を確認します（ネットワーク・課金なし）。gpt-image スキルと同じオプションを受け付けることも確認します。

```bash
python3 -m unittest discover -s tests
```

`nano-image-skill.zip` と `nano-image.zip` は `nano-image/` フォルダと一致している必要があります。プラグインの `plugin.json` は、名前を `SKILL.md` から、説明（Claude のアプリの決まりで 500 字まで）と版を `.claude-plugin/marketplace.json` から取ります。`nano-image/` 内を変更したら、`marketplace.json` の版を上げ（入れてあるプラグインが更新されるように）、2 つの zip を作り直して確認し、コミットしてください。

```bash
python3 tools/check_zip.py --build
```

GitHub Actions が、`main` への push とプルリクエストのたびにテストと zip の確認を実行します。

## 注意

- API の利用料金は Google のアカウントに課金されます。目安は 1 枚あたり 1K で約 $0.034、4K で約 $0.11、8K で約 $0.34 です（2026 年 12 月時点）。
- 作った画像には Google の見えない透かし（SynthID）と C2PA の情報が入ります。
- 2026-12-09 に実際の API で `generate`、透過背景の `edit`、`release --mode upscale` が動くことを確認しています。

## ライセンス

[MIT License](LICENSE)

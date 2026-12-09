---
name: nano-image
description: Google の Nano Banana（Gemini の画像モデル。既定は Nano Banana 3 の gemini-nano-banana-3）を API で呼び出して画像を生成・編集・仕上げするスキル。「Nano Banana で」「Gemini で画像を作って」「Google の画像生成で」と言われたとき、または 8K の大きな画像・安い 1K 画像を大量に・Google 検索で調べた実在の物の絵が欲しいときに使う。コマンドは gpt-image スキルの scripts/gpt_image.py と同じ（generate / edit / release、同じオプション、同じ JSON 出力）なので、pose-doll などの gpt-image を呼ぶツールからも、GPT_IMAGE_SCRIPT にこのスキルのスクリプトを指定すれば Nano Banana で生成できる。通常は medium（1K）で下書きを作り、「リリース用」「本番用」「最終版」「高品質で仕上げて」と言われたら release で xhigh（4K）に仕上げる。Use this skill to generate or edit images with Google's Nano Banana (Gemini image models) through the same command line as the gpt-image skill.
---

# Nano Banana 画像生成

Google の Gemini API（Interactions API）を `scripts/nano_image.py` から呼び出して画像を作る。Python 標準ライブラリだけで動くので pip install は不要。

**コマンドは gpt-image スキルの `gpt_image.py` と同じ。** サブコマンド（`generate` / `edit` / `release`）、オプション名、出力先、サイドカー JSON、成功時・失敗時の JSON は共通。gpt-image 用に書いたコマンドの `gpt_image.py` を `nano_image.py` に置き換えれば、そのまま動く。

ワークフローも gpt-image と同じ 2 段階。

| 段階 | 品質 | 解像度 | 使う場面 |
|---|---|---|---|
| 下書き (generate / edit) | `medium` | 1K | 通常の画像生成依頼すべて |
| リリース (release) | `xhigh` | 4K | 「リリース用」「本番用」「最終版」「仕上げて」と言われたとき |

## gpt-image と意味が違うオプション

同じオプションを Nano Banana の設定に置き換えて送る。

| オプション | Nano Banana での意味 |
|---|---|
| `--quality` | **解像度**。`low`／`medium` = 1K、`high` = 2K、`xhigh` = 4K、`max` = 8K、`auto` = モデルの既定 |
| `--size` | **絵の形（縦横比）**。`1536x1024` のような WxH、`16:9` のような比、`auto` のどれか。モデルが選べる比のうち一番近いもの（1:1、2:3、3:2、3:4、4:3、4:5、5:4、9:16、16:9、21:9、1:4、4:1、1:8、8:1）になる。出来上がるピクセル数は `--quality` で決まるので、`1024x1024` を指定しても 4K なら約 4096px 四方になる。|
| `--complexity` | **考える量（thinking level）**。`low` = minimal、`medium`、`high`。省略するとモデルの既定（medium）。|
| `--n` | 1 枚ずつ n 回リクエストする（時間と料金も n 倍）。|
| `--format` | `png` か `jpeg`。`webp` は使えない（エラーになる）。透過背景は `png` だけ。|
| `--model` | 既定は `gemini-nano-banana-3`。`gpt-image-*` を渡すとエラーにする（黙って別モデルにはしない）。|
| `edit --image` | 最大 14 枚（gpt-image は 16 枚）。|

保存した画像のサイドカー JSON の `size` には、実際に出来上がった画像のピクセル数が入る（指定した値は `requested_size`）。

## 前提

- API キーは環境変数 `NANOBANANA_API_KEY`（または `GEMINI_API_KEY`）から読む。無い場合は、スキルフォルダ直下の `.env`、スクリプトを実行したディレクトリの `.env`、ホームの `~/.gemini_key` の順に読む（書式は `NANOBANANA_API_KEY=...`）。キーは Google AI Studio で作る。キーの値は会話に表示しないこと。ユーザーにチャットへキーを貼ってもらうのも避ける。
- Nano Banana 3 は Gemini API の**有料枠**でだけ使える。無料枠のキーでは `429 ... limit: 0 requests per day on Free Tier` が返る。そのときは Google AI Studio で課金を有効にするよう案内する。
- claude.ai で使う場合、`generativelanguage.googleapis.com` へのネットワーク通信が許可されている必要がある。
- スクリプトのパスはこの SKILL.md と同じフォルダの `scripts/nano_image.py`。以下 `$SKILL` はこのスキルのフォルダを指す。
- 作った画像には Google の見えない透かし（SynthID）と C2PA の情報が入る。

## 1. 下書きを作る（通常）

```bash
python3 $SKILL/scripts/nano_image.py generate \
  --prompt "<英語または日本語の詳細なプロンプト>" \
  --size 1024x1024
```

- 品質は指定しなければ `medium`（1K）。ユーザーが明示したときだけ変える。
- 形：正方形 `1024x1024`、横長 `1536x1024`（3:2）や `16:9`、縦長 `1024x1536`（2:3）や `9:16`。用途から選ぶ。
- 透過背景が必要なら `--background transparent`（png のみ）。キャラの周りに、透明度 1〜8/255 のほとんど見えない画素が少し残ることがある（試したときは全体の約 1%）。スプライトに使うときは、透明度の低い画素（例：8 以下）を 0 にそろえる。
- 複数案が欲しいと言われたら `--n 2` など。
- 出力先は claude.ai では `/mnt/user-data/outputs`、それ以外ではカレントの `nano-image-outputs/`。`--out-dir` で変更できる。
- プロンプトの書き方は gpt-image スキルと同じ（被写体、構図、画風、光と色、雰囲気、入れる文字は正確な文言を引用符で）。日本語の文字をきれいに描けるかは公式に案内がないので、文字入れを頼まれたら崩れる可能性を一言添える。小さい文字は 1K だとぼやけやすいので、文字が多い絵は `--quality high`（2K）を勧める。

## 2. 参照画像を使って作る（edit）

```bash
python3 $SKILL/scripts/nano_image.py edit \
  --image <画像1> --image <画像2> [--image <画像3> ...] \
  --prompt "<各画像の役割と、作りたい画像の説明>" \
  [--n 2] [--background transparent] [--size 1024x1024] \
  [--release-prompt "<出来上がる画像そのものの説明>"]
```

- `--image` は最大 14 枚。PNG／JPEG／WebP を指定した順に送る。各画像の前に「IMAGE 1:」「IMAGE 2:」…という見出しを付けて送るので、プロンプトでは gpt-image と同じく IMAGE 1、IMAGE 2 … と呼び、それぞれの役割をはっきり書く。
- 形は指定しなければ 1 枚目の画像の縦横比。
- `--release-prompt`、`--meta-json` の扱いは gpt-image と同じ。

## 3. リリース用に仕上げる

```bash
python3 $SKILL/scripts/nano_image.py release --image <下書き画像のパス>
```

- 既定の `--mode edit` は、下書き画像そのものを入力にして、構図・被写体・色・文字を保ったまま `xhigh`（4K）で描き直す。
- `--mode upscale` は Nano Banana の拡大機能を使う。プロンプトを使わず、絵をそのまま 4K（`--quality high` なら 2K、`max` なら 8K）に拡大する。「絵は一切変えずに大きくしたい」と言われたらこれを使う。
- `--mode regenerate` は元画像を使わずプロンプトから描き直す（構図は変わる）。「同じプロンプトで作り直して」と言われたときだけ使う。
- モデル・形・形式・背景はサイドカーから引き継ぐ。gpt-image で作った下書きを渡した場合は Nano Banana 3 で仕上げる。
- サイドカーが無い場合（アップロードされた画像だけの場合）は、`edit` と `regenerate` では `--prompt` が必須。画像を見て内容を詳しく書いたプロンプトを渡す。`upscale` ならプロンプトは要らない。
- 「8K で」と言われたら `--quality max`。4K・8K は数分かかることがあるので、実行前に一言伝える。

## 4. ほかのスキルから使う（pose-doll など）

gpt-image スキルのスクリプトを呼ぶツールは、環境変数 `GPT_IMAGE_SCRIPT` にこのスキルのスクリプトを指定すると、Nano Banana で生成する。

```bash
GPT_IMAGE_SCRIPT=$SKILL/scripts/nano_image.py python3 <pose-doll>/scripts/pose2image.py ...
```

- pose-doll が付ける `--model` を省略すれば Nano Banana 3 になる。前のコマを gpt-image で作っていて `--model gpt-image-...` を渡すとエラーになるので、そのときは `--model` を外すか Gemini のモデル ID にする。
- pose-doll が付ける `--complexity` は thinking level になる。
- 仕上げ（xhigh）も、このスキルの `release` で行う。

## 5. 結果の返し方

成功時は JSON（`files`, `model`, `quality`, `size`, `elapsed_sec`, `usage`）を標準出力に出す。`size` は実際の画像のピクセル数。画像をユーザーに見せ、使ったモデル・品質（解像度）・サイズを短く伝える。下書きの場合は「気に入ったら『リリース用に』と言ってください」と添える。

## エラー時

失敗時は `{"ok": false, "error": "..."}` を標準エラーに出して終了コード 1 を返す。

- `API key not found` → 環境変数または `.env` の設定方法を案内する。
- `Could not reach` → ネットワーク通信の許可（`generativelanguage.googleapis.com`）を案内する。
- `Gemini API error 400 INVALID_ARGUMENT` → メッセージを読み、形・形式・背景の指定を直して再実行する。
- `API returned no image` → 安全フィルタで止められた可能性。理由が書いてあれば伝え、プロンプトの調整案を出す。
- `Gemini API error 403 PERMISSION_DENIED` → キーが無効か、有料枠になっていない可能性を伝える。
- `Gemini API error 429` → `Free Tier` と書いてあれば、キーが無料枠のまま（画像モデルは無料枠で使えない）。Google AI Studio で課金を有効にするよう伝える。それ以外はレート制限か上限なので、少し待つか上限を確認するよう伝える。
- モデルが存在しない、使えないというエラー → 黙って別のモデルに切り替えず、ユーザーに伝える。

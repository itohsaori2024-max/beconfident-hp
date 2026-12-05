# クロコの自動動画編集パイプライン

長い講義・ライブ・撮影素材から、テロップ入りの縦型ショート（1080×1920）を自動で作る仕組み。

```
素材(mp4/mov/mp3) ─▶ ①transcribe.py ─▶ transcript.json
                                         │
                         ②クロコが読んで判断（使う箇所・テロップ文言・強調語・フック・CTA）
                                         ▼
                                     edit.edl.json ─▶ ③render.py ─▶ short.mp4
```

| 工程 | 中身 |
|---|---|
| ① 文字起こし | 音量正規化 → VAD(silero)で発話区間検出 → 日本語専用モデル ReazonSpeech で認識。1文字ごとの時刻つき。9分の音声で約15秒（CPU） |
| ② 編集判断 | クロコが全文を読んで「伸びる箇所」を選び、誤認識を直したテロップ、強調語、冒頭フック、エンドカードを書く（EDL） |
| ③ 書き出し | 選んだ区間内の「間」も自動ジェットカット／テロップのポップイン＋強調色／フック見出し／進捗バー／CTAエンドカード／-14 LUFS 音量正規化。動画素材はぼかし背景＋中央配置、音声素材は波形ビジュアル |

## 使い方

```bash
./setup.sh ~/.cache/video-autoedit
python3 transcribe.py input.mp4 transcript.json --models ~/.cache/video-autoedit
# ← ここでクロコが transcript.json を読んで edit.edl.json を書く
python3 render.py input.mp4 transcript.json edit.edl.json short.mp4
```

## EDL の書き方

`examples/closing-talk-short.edl.json` を参照。

- `clips[].from/to` … 元素材の秒数。区間内の0.6秒以上の間は自動カット（`gap` で調整可）
- `clips[].telop` … テロップを1行ずつ。表示タイミングは発話の文字時刻に自動で合わせる
- `clips[].emph` … 黄色＋拡大で強調する語
- `hook` … 上部見出し。`**語**` で強調色
- `end_card` … 最後に出すメッセージとCTAボタン
- `theme` … 色・フォントの上書き（既定はHPのネイビー #0F2338 ＋ピンク）

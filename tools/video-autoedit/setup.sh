#!/usr/bin/env bash
# 自動動画編集の環境構築（初回のみ）。モデルは MODELS_DIR に置く。
set -euo pipefail
MODELS_DIR="${1:-$HOME/.cache/video-autoedit}"
mkdir -p "$MODELS_DIR" && cd "$MODELS_DIR"
pip install -q sherpa-onnx numpy
command -v ffmpeg >/dev/null || apt-get install -y -q ffmpeg
fc-list | grep -q "Noto Sans CJK JP" || apt-get install -y -q fonts-noto-cjk fonts-noto-cjk-extra
R=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
[ -f silero_vad.onnx ] || curl -sSLO "$R/silero_vad.onnx"
Z=sherpa-onnx-zipformer-ja-reazonspeech-2024-08-01
if [ ! -d "$Z" ]; then
  curl -sSLO "$R/$Z.tar.bz2" && tar xjf "$Z.tar.bz2" && rm "$Z.tar.bz2"
  rm -f "$Z"/{encoder,decoder,joiner}-epoch-99-avg-1.onnx   # int8版だけ残す
fi
echo "models ready: $MODELS_DIR"

#!/usr/bin/env python3
"""Step 1: 音声/動画 → 発話区間ごとの文字起こし(JSON)。

VAD(silero) で発話区間を検出し、SenseVoice(日本語対応)で認識。
トークン単位のタイムスタンプも保存するので、テロップの細かい分割に使える。

usage: transcribe.py INPUT OUT.json --models MODEL_DIR
"""
import argparse, json, subprocess, sys
import numpy as np
import sherpa_onnx

SR = 16000


def load_audio(path):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-af", "loudnorm=I=-16", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("out")
    ap.add_argument("--models", required=True)
    ap.add_argument("--engine", choices=["reazon", "sensevoice"], default="reazon")
    ap.add_argument("--pad", type=float, default=0.15, help="区間の前後に足す余白(秒)。頭切れ防止")
    ap.add_argument("--min-silence", type=float, default=0.35, help="これ以上の無音で区間を区切る(秒)")
    ap.add_argument("--vad-threshold", type=float, default=0.4)
    a = ap.parse_args()

    if a.engine == "reazon":
        z = f"{a.models}/sherpa-onnx-zipformer-ja-reazonspeech-2024-08-01"
        rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=f"{z}/encoder-epoch-99-avg-1.int8.onnx",
            decoder=f"{z}/decoder-epoch-99-avg-1.int8.onnx",
            joiner=f"{z}/joiner-epoch-99-avg-1.int8.onnx",
            tokens=f"{z}/tokens.txt", num_threads=4, decoding_method="modified_beam_search")
    else:
        sv = f"{a.models}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=f"{sv}/model.int8.onnx", tokens=f"{sv}/tokens.txt",
            language="ja", use_itn=True, num_threads=4)

    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = f"{a.models}/silero_vad.onnx"
    cfg.silero_vad.threshold = a.vad_threshold
    cfg.silero_vad.min_silence_duration = a.min_silence
    cfg.silero_vad.min_speech_duration = 0.2
    cfg.silero_vad.max_speech_duration = 12
    cfg.sample_rate = SR
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=600)

    audio = load_audio(a.input)
    win = cfg.silero_vad.window_size
    segs = []
    for i in range(0, len(audio), win):
        vad.accept_waveform(audio[i:i + win])
        while not vad.empty():
            segs.append((vad.front.start, np.array(vad.front.samples)))
            vad.pop()
    vad.flush()
    while not vad.empty():
        segs.append((vad.front.start, np.array(vad.front.samples)))
        vad.pop()

    out = []
    for idx, (start, samples) in enumerate(segs):
        p = int(a.pad * SR)
        s0, s1 = max(0, start - p), min(len(audio), start + len(samples) + p)
        samples = audio[s0:s1]
        st = rec.create_stream()
        st.accept_waveform(SR, samples)
        rec.decode_stream(st)
        r = st.result
        t0 = s0 / SR
        out.append({
            "id": idx,
            "start": round(t0, 3),
            "end": round(t0 + len(samples) / SR, 3),
            "text": r.text.strip(),
            "tokens": [{"t": tok, "time": round(t0 + ts, 3)} for tok, ts in zip(r.tokens, r.timestamps)],
        })
        print(f"[{t0:7.2f}] {r.text}", file=sys.stderr)

    json.dump({"source": a.input, "duration": len(audio) / SR, "segments": out},
              open(a.out, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

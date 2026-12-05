#!/usr/bin/env python3
"""Step 3: 編集プラン(EDL JSON) + 文字起こし → 縦型ショート動画(1080x1920)を書き出す。

やること
- EDLで選んだ区間だけを使い、区間内の「間」(トークン間の無音)も自動でジェットカット
- テロップ(ASS字幕)を焼き込み: ポップイン、強調語は色+拡大
- 上部にフック見出し、下部に進捗バー、最後にCTAのエンドカード
- 音声だけの素材 → 波形ビジュアライザー / 動画素材 → ぼかし背景+中央配置
- 音量はSNS向けに -14 LUFS へ正規化

usage: render.py SOURCE TRANSCRIPT.json EDL.json OUT.mp4 [--fontsdir DIR]
"""
import argparse, json, os, re, subprocess

W, H = 1080, 1920


def keep_ranges(clip, tokens, gap=0.6, head=0.12, tail=0.38):
    """clip範囲内のトークンを見て、gap秒以上の間で区切った「残す区間」を返す。"""
    a, b = clip["from"], clip["to"]
    ts = [t["time"] for t in tokens if a - 0.05 <= t["time"] <= b]
    if not ts:
        return [(a, b)]
    groups, cur = [], [ts[0]]
    for t in ts[1:]:
        if t - cur[-1] > gap:
            groups.append(cur)
            cur = [t]
        else:
            cur.append(t)
    groups.append(cur)
    return [(max(a, g[0] - head), min(b, g[-1] + tail)) for g in groups]


def src_to_out(t, ranges):
    """元素材の時刻 → 書き出し後の時刻"""
    acc = 0.0
    for s, e in ranges:
        if t < s:
            return acc
        if t <= e:
            return acc + (t - s)
        acc += e - s
    return acc


def ass_time(t):
    t = max(0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def esc(s):
    return s.replace("{", "｛").replace("}", "｝")


def styled(line, emph, color):
    out = esc(line)
    for w in sorted(emph, key=len, reverse=True):
        w2 = esc(w)
        if w2 in out:
            out = out.replace(w2, r"{\c&H%s&\fscx112\fscy112}%s{\r}" % (color, w2), 1)
    return out


def bgr(hex6):
    h = hex6.lstrip("#")
    return f"{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def build_ass(edl, events, total, content_end, theme):
    f = theme["font"]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Telop,{f},96,&H00FFFFFF,&H00FFFFFF,&H00{bgr(theme['outline'])},&H64000000,1,0,0,0,100,100,2,0,1,9,4,2,60,60,{theme['telop_margin']},1
Style: Hook,{f},104,&H00{bgr(theme['hook'])},&H00FFFFFF,&H00{bgr(theme['bg'])},&H00000000,1,0,0,0,100,100,2,0,1,0,0,8,50,50,250,1
Style: Label,{f},40,&H00{bgr(theme['accent'])},&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,6,0,1,0,0,8,50,50,150,1
Style: End,{f},88,&H00FFFFFF,&H00FFFFFF,&H00{bgr(theme['outline'])},&H00000000,1,0,0,0,100,100,2,0,1,6,0,5,60,60,0,1
Style: Cta,{f},64,&H00{bgr(theme['bg'])},&H00FFFFFF,&H00{bgr(theme['emph'])},&H00000000,1,0,0,0,100,100,2,0,3,22,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if edl.get("label"):
        ev.append(f"Dialogue: 1,{ass_time(0)},{ass_time(content_end)},Label,,0,0,0,,{esc(edl['label'])}")
    hook = esc(edl.get("hook", "")).replace("\n", r"\N")
    hook = re.sub(r"\*\*(.+?)\*\*", lambda m: r"{\c&H%s&}%s{\c&H%s&}" % (bgr(theme["emph"]), m.group(1), bgr(theme["hook"])), hook)
    if hook:
        ev.append(f"Dialogue: 1,{ass_time(0)},{ass_time(content_end)},Hook,,0,0,0,,"
                  r"{\fad(200,0)\fscx90\fscy90\t(0,180,\fscx100\fscy100)}" + hook)
    pop = r"{\fscx86\fscy86\t(0,110,\fscx100\fscy100)}"
    for s, e, txt in events:
        ev.append(f"Dialogue: 2,{ass_time(s)},{ass_time(e)},Telop,,0,0,0,,{pop}{txt}")
    end = edl.get("end_card")
    if end:
        ev.append(f"Dialogue: 3,{ass_time(content_end)},{ass_time(total)},End,,0,0,0,,"
                  r"{\pos(540,820)\fad(250,0)}" + esc(end["text"]).replace("\n", r"\N"))
        if end.get("cta"):
            ev.append(f"Dialogue: 3,{ass_time(content_end + 0.4)},{ass_time(total)},Cta,,0,0,0,,"
                      r"{\pos(540,1180)\fad(200,0)\fscx80\fscy80\t(0,200,\fscx100\fscy100)}" + esc(end["cta"]))
    return head + "\n".join(ev) + "\n"


def telop_events(edl, segs_tokens, ranges_per_clip, all_ranges, theme):
    events = []
    for clip, rngs in zip(edl["clips"], ranges_per_clip):
        lines = clip["telop"]
        toks = [t for t in segs_tokens if clip["from"] - 0.05 <= t["time"] <= clip["to"]]
        n = len(toks)
        lens = [len(re.sub(r"\s", "", l)) for l in lines]
        tot = sum(lens) or 1
        cum = 0
        starts = []
        for L in lens:
            i = min(n - 1, int(round(cum / tot * n))) if n else 0
            starts.append(toks[i]["time"] if n else clip["from"] + (clip["to"] - clip["from"]) * cum / tot)
            cum += L
        clip_end = rngs[-1][1]
        for k, line in enumerate(lines):
            s = src_to_out(max(starts[k], rngs[0][0]), all_ranges)
            e = src_to_out(starts[k + 1], all_ranges) if k + 1 < len(lines) else src_to_out(clip_end, all_ranges)
            if e - s < 0.3:
                e = s + 0.3
            events.append((s, e, styled(line, clip.get("emph", []), bgr(theme["emph"]))))
    return events


def has_video(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                        "stream=codec_type,disposition", "-of", "json", path], capture_output=True, text=True)
    st = json.loads(r.stdout or "{}").get("streams", [])
    return any(not s.get("disposition", {}).get("attached_pic") for s in st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source"); ap.add_argument("transcript"); ap.add_argument("edl"); ap.add_argument("out")
    ap.add_argument("--fontsdir", default="/usr/share/fonts/opentype/noto")
    ap.add_argument("--gap", type=float, default=0.6, help="これ以上の間はカット(秒)")
    a = ap.parse_args()

    tr = json.load(open(a.transcript))
    edl = json.load(open(a.edl))
    theme = {"font": "Noto Sans CJK JP Black", "bg": "#0F2338", "accent": "#F7B8C8", "hook": "#FFFFFF",
             "emph": "#FFD84D", "outline": "#0F2338", "wave": "#F7B8C8", "telop_margin": 430}
    theme.update(edl.get("theme", {}))

    tokens = [t for s in tr["segments"] for t in s["tokens"]]
    per_clip = [keep_ranges(c, tokens, gap=c.get("gap", a.gap)) for c in edl["clips"]]
    ranges = [r for rs in per_clip for r in rs]
    content = sum(e - s for s, e in ranges)
    end_dur = edl.get("end_card", {}).get("duration", 0) if edl.get("end_card") else 0
    total = content + end_dur

    events = telop_events(edl, tokens, per_clip, ranges, theme)
    ass_path = os.path.splitext(a.out)[0] + ".ass"
    open(ass_path, "w").write(build_ass(edl, events, total, content, theme))

    video = has_video(a.source)
    fc = []
    for i, (s, e) in enumerate(ranges):
        d = e - s
        fc.append(f"[0:a]atrim={s:.3f}:{e:.3f},asetpts=PTS-STARTPTS,"
                  f"afade=t=in:d=0.015,afade=t=out:st={max(0, d - 0.03):.3f}:d=0.03[a{i}]")
        if video:
            fc.append(f"[0:v]trim={s:.3f}:{e:.3f},setpts=PTS-STARTPTS,fps=30[v{i}]")
    n = len(ranges)
    fc.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,loudnorm=I=-14:TP=-1.5:LRA=11,"
              f"aresample=48000,apad,atrim=0:{total:.3f}[acat]")
    bg = theme["bg"].lstrip("#")
    if video:
        fc.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,"
                  f"tpad=stop_mode=clone:stop_duration={end_dur + 0.1},split[vs1][vs2]")
        fc.append(f"[vs1]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,"
                  f"eq=brightness=-0.25[bgv]")
        fc.append(f"[vs2]scale={W}:-2[fgv]")
        fc.append("[bgv][fgv]overlay=(W-w)/2:(H-h)/2-80[base]")
        fc.append("[acat]anull[aout]")
    else:
        wave = theme["wave"].lstrip("#")
        fc.append("[acat]asplit[aout][aw]")
        fc.append(f"[aw]showwaves=s=1000x420:mode=cline:rate=30:colors=#{wave}|#{wave}:scale=cbrt:draw=full[wv]")
        fc.append(f"color=c=#{bg}:s={W}x{H}:r=30:d={total:.3f},"
                  f"drawbox=x=440:y=600:w=200:h=6:color=#{theme['accent'].lstrip('#')}:t=fill[bgc]")
        fc.append("[bgc][wv]overlay=40:700:shortest=1[base]")
    accent = theme["accent"].lstrip("#")
    fc.append(f"color=c=#{accent}:s={W}x18:r=30:d={total:.3f}[bar]")
    fc.append(f"[base][bar]overlay=x='min(0,-{W}+{W}*t/{content:.3f})':y={H - 18}:shortest=1,"
              f"ass='{ass_path}':fontsdir='{a.fontsdir}',format=yuv420p[vout]")

    cmd = ["ffmpeg", "-y", "-v", "error", "-i", a.source, "-filter_complex", ";".join(fc),
           "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", "30",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", a.out]
    subprocess.run(cmd, check=True)
    print(f"done: {a.out}  ({content:.1f}s + end {end_dur}s, {n} cuts from {len(edl['clips'])} clips)")


if __name__ == "__main__":
    main()

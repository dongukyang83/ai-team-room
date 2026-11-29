#!/usr/bin/env python3
"""올레마 자동 편집기 (시제품) — 말하는 유튜브 본편을 '그 사람 스타일'로 1차 편집한다.

  style   참고 영상(예전 업로드 10개) → 스타일 카드(JSON). 컷 빠르기·말 사이 쉼·음량을 재고, 자막 참고용 캡처를 뽑는다.
  edit    촬영 원본 1개 + 스타일 카드 → 완성 영상·자막·편집 프로그램용 컷 목록(EDL)·제목/설명/챕터 초안
  watch   드라이브 폴더 감시: 고객폴더/01_원본 에 새 영상이 오면 편집해서 _검토대기 에 둔다
  deliver 대표님 확인이 끝난 결과를 고객폴더/03_완성 으로 보낸다 (고객에게 나가는 일이라 사람이 실행)

편집 순서: 무음·'음/어' 자르기 → 컷마다 확대 번갈아(점프컷 가리기) → 강조 문장 확대·노란 자막 → 음량 맞추기(+BGM 자동 줄이기)
필요: ffmpeg(libass 포함). 받아쓰기는 맥이면 mlx-whisper, 아니면 faster-whisper. 강조·제목은 로컬 올라마(없으면 규칙으로 대신).

환경 변수
  AUTOEDIT_WHISPER_MODEL  받아쓰기 모델 (기본: mlx 는 mlx-community/whisper-large-v3-turbo, faster-whisper 는 large-v3)
  AUTOEDIT_VCODEC         영상 코덱 (기본 libx264, 맥은 h264_videotoolbox 가 빠름)
  OLLAMA_URL / OLLAMA_MODEL / ROOM_URL / ROOM_API_KEY  — tools/ollema.py 와 같음
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
try:
    from ollema import post_room  # 회의실 보고 (같은 저장소 tools/ollema.py)
except Exception:  # noqa: BLE001
    def post_room(room, content):
        print("(회의실 보고 건너뜀: tools/ollema.py 를 못 읽음)", file=sys.stderr)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gpt-oss:120b")
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv"}
FILLERS = {"음", "어", "으", "엄", "흠", "음음", "어어", "아아"}
EMPH_WORDS = ["중요", "핵심", "진짜", "꼭", "절대", "포인트", "결론", "제일", "가장"]
DEFAULT_STYLE = HERE / "styles" / "기본_말하는영상.json"


# ---------------------------------------------------------------- 공용
def run(cmd, cwd=None, quiet=True):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"[막힘] 명령 실패: {' '.join(map(str, cmd[:6]))} …\n{p.stderr[-2000:]}")
    return p.stdout + p.stderr if quiet else p.stdout


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    j = json.loads(out[out.index("{"):])
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    if not v or not a:
        sys.exit(f"[막힘] 영상/소리 트랙이 없음: {path}")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(num) else 30.0
    w, h = int(v["width"]), int(v["height"])
    rot = int((v.get("tags") or {}).get("rotate", 0) or 0)
    for sd in v.get("side_data_list") or []:
        rot = int(sd.get("rotation", rot) or rot)
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"dur": float(j["format"]["duration"]), "w": w, "h": h, "fps": fps}


def silences(path, db, min_d):
    out = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
               "-af", f"silencedetect=noise={db}dB:d={min_d}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", out)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def merge(segs, gap=0.0, min_len=0.0):
    out = []
    for s, e in sorted(segs):
        if out and s - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out if e - s >= min_len]


def subtract(segs, holes):
    res = []
    for s, e in segs:
        cur = [(s, e)]
        for hs, he in holes:
            nxt = []
            for a, b in cur:
                if he <= a or hs >= b:
                    nxt.append((a, b))
                    continue
                if hs > a:
                    nxt.append((a, hs))
                if he < b:
                    nxt.append((he, b))
            cur = nxt
        res += cur
    return [(a, b) for a, b in res if b - a >= 0.08]


def ollama_json(system, prompt):
    body = json.dumps({"model": OLLAMA_MODEL, "stream": False, "format": "json",
                       "options": {"num_ctx": 32768, "temperature": 0.4},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            return json.loads(json.load(r)["message"]["content"])
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as e:
        print(f"(올라마 사용 못 함 → 규칙으로 대신: {e})", file=sys.stderr)
        return None


def tc(sec, fps):
    f = int(round(sec * fps))
    return f"{f // (3600 * fps):02d}:{f // (60 * fps) % 60:02d}:{f // fps % 60:02d}:{f % fps:02d}"


def hhmmss(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


# ---------------------------------------------------------------- 받아쓰기
def transcribe(path, work):
    cache = work / "transcript.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    wav = work / "audio16k.wav"
    run(["ffmpeg", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    model = os.environ.get("AUTOEDIT_WHISPER_MODEL")
    segs = None
    try:
        import mlx_whisper  # 맥(애플 실리콘)
        r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=model or "mlx-community/whisper-large-v3-turbo",
                                   language="ko", word_timestamps=True)
        segs = [{"start": s["start"], "end": s["end"], "text": s["text"].strip(),
                 "words": [{"start": w["start"], "end": w["end"], "word": w["word"]} for w in s.get("words", [])]}
                for s in r["segments"]]
    except ImportError:
        try:
            from faster_whisper import WhisperModel
            m = WhisperModel(model or "large-v3", device="auto", compute_type="int8")
            it, _ = m.transcribe(str(wav), language="ko", word_timestamps=True)
            segs = [{"start": s.start, "end": s.end, "text": s.text.strip(),
                     "words": [{"start": w.start, "end": w.end, "word": w.word} for w in (s.words or [])]} for s in it]
        except ImportError:
            print("(받아쓰기 도구 없음 → 자막·강조 없이 진행. 맥: pip install mlx-whisper)", file=sys.stderr)
            segs = []
        except Exception as e:  # noqa: BLE001  모델 다운로드 실패 등
            print(f"(받아쓰기 실패 → 자막 없이 진행, 다음에 다시 시도: {e})", file=sys.stderr)
            wav.unlink(missing_ok=True)
            return []
    except Exception as e:  # noqa: BLE001
        print(f"(받아쓰기 실패 → 자막 없이 진행, 다음에 다시 시도: {e})", file=sys.stderr)
        wav.unlink(missing_ok=True)
        return []
    wav.unlink(missing_ok=True)
    cache.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
    return segs


# ---------------------------------------------------------------- 스타일 카드
def cmd_style(a):
    card = json.loads(DEFAULT_STYLE.read_text(encoding="utf-8"))
    out = pathlib.Path(a.out)
    shots, pauses, speech, lufs, total = [], [], 0.0, [], 0.0
    frames = out.parent / (out.stem + "_참고캡처")
    frames.mkdir(parents=True, exist_ok=True)
    for i, ref in enumerate(a.refs, 1):
        info = probe(ref)
        total += info["dur"]
        o = run(["ffmpeg", "-hide_banner", "-nostats", "-i", ref, "-an", "-vf",
                 "scale=320:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"])
        cuts = len(re.findall(r"pts_time:", o))
        shots.append(info["dur"] / (cuts + 1))
        sil = silences(ref, card["cut"]["silence_db"], 0.25)
        gaps = [(e or info["dur"]) - s for s, e in sil]
        pauses += gaps
        speech += info["dur"] - sum(gaps)
        o = run(["ffmpeg", "-hide_banner", "-nostats", "-i", ref, "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-"])
        m = re.search(r'"input_i"\s*:\s*"(-?[\d.]+)"', o)
        if m:
            lufs.append(float(m.group(1)))
        run(["ffmpeg", "-y", "-ss", f"{info['dur'] * 0.3:.2f}", "-i", ref, "-frames:v", "1", str(frames / f"{i:02d}.jpg")])
        print(f"분석 {ref}: {info['dur']:.0f}초, 컷 {cuts}개")
    avg_shot = sum(shots) / len(shots)
    ratio = speech / total if total else 0
    avg_pause = sum(pauses) / len(pauses) if pauses else 0.5
    meas = {"refs": len(a.refs), "avg_shot_sec": round(avg_shot, 1), "speech_ratio": round(ratio, 2),
            "avg_pause_sec": round(avg_pause, 2), "lufs": round(sum(lufs) / len(lufs), 1) if lufs else None,
            "analyzed": str(dt.date.today())}
    card["measured"] = meas
    card["name"] = a.name or out.stem
    # 잰 값을 편집 규칙으로 바꾼다
    card["cut"]["min_silence"] = 0.35 if ratio > 0.9 else (0.5 if ratio > 0.8 else 0.7)  # 빽빽하게 편집하는 사람일수록 짧은 쉼도 자름
    card["zoom"]["jump_cut_alt"] = 1.08 if avg_shot < 6 else 1.0  # 컷이 잦은 채널이면 확대를 번갈아 점프컷을 가림
    if meas["lufs"] is not None:
        card["audio"]["target_lufs"] = max(-18.0, min(-12.0, meas["lufs"]))
    out.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"만듦 {out}\n  잰 값: {meas}\n  자막 글꼴·색·위치는 {frames} 캡처를 보고 subtitle 칸을 직접 맞추세요.")


# ---------------------------------------------------------------- 편집
def build_cues(segs, max_chars):
    """받아쓰기 문장 → 한 줄 자막들. 단어 시각이 있으면 단어 경계에서 자른다."""
    cues = []
    for si, s in enumerate(segs):
        words = [w for w in s.get("words") or [] if w["word"].strip()]
        if words:
            cur = []
            for w in words:
                if cur and len("".join(x["word"] for x in cur + [w]).strip()) > max_chars:
                    cues.append((cur[0]["start"], cur[-1]["end"], "".join(x["word"] for x in cur).strip(), si))
                    cur = []
                if w["word"].strip().strip(".,!?") in FILLERS:
                    continue
                cur.append(w)
            if cur:
                cues.append((cur[0]["start"], cur[-1]["end"], "".join(x["word"] for x in cur).strip(), si))
        else:
            parts, line = [], ""
            for tok in s["text"].split():
                if line and len(line) + 1 + len(tok) > max_chars:
                    parts.append(line)
                    line = tok
                else:
                    line = f"{line} {tok}".strip()
            parts.append(line)
            n = sum(len(p) for p in parts) or 1
            t = s["start"]
            for p in parts:
                d = (s["end"] - s["start"]) * len(p) / n
                cues.append((t, t + d, p, si))
                t += d
    return cues


def to_out(a, b, keep):
    """원본 시각 구간 → 완성본 시각 구간 (잘린 곳은 건너뜀)."""
    off, res = 0.0, []
    for s, e in keep:
        x, y = max(a, s), min(b, e)
        if x < y:
            res.append((off + x - s, off + y - s))
        off += e - s
    return (res[0][0], res[-1][1]) if res else None


def ass_color(hexrgb):
    h = hexrgb.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def write_ass(path, cues, emph, W, H, st):
    sub = st["subtitle"]
    size = int(H * sub["size"])
    out = int(max(1, H * sub["outline"]))
    def style(name, color, scale):
        return (f"Style: {name},{sub['font']},{int(size * scale)},{ass_color(color)},&H000000FF,"
                f"{ass_color(sub['outline_color'])},&H80000000,-1,0,0,0,100,100,0,0,1,{out},0,2,40,40,{int(H * sub['margin_bottom'])},1")
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
             "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             style("Default", sub["color"], 1.0), style("Em", sub["emphasis_color"], sub["emphasis_scale"]), "",
             "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    def t(x):
        cs = int(round(x * 100))
        return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"
    for (s, e, text, si) in cues:
        txt = text.replace("{", "(").replace("}", ")").replace("\n", " ")
        lines.append(f"Dialogue: 0,{t(s)},{t(e)},{'Em' if si in emph else 'Default'},,0,0,0,,{txt}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_srt(path, cues):
    def t(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    path.write_text("".join(f"{i}\n{t(s)} --> {t(e)}\n{text}\n\n" for i, (s, e, text, _) in enumerate(cues, 1)), encoding="utf-8")


def write_edl(path, keep, src_name, fps):
    fi = int(round(fps))
    rows = [f"TITLE: {pathlib.Path(src_name).stem}", "FCM: NON-DROP FRAME", ""]
    off = 0.0
    for i, (s, e) in enumerate(keep, 1):
        rows.append(f"{i:03d}  AX       B     C        {tc(s, fi)} {tc(e, fi)} {tc(off, fi)} {tc(off + e - s, fi)}")
        rows.append(f"* FROM CLIP NAME: {src_name}")
        off += e - s
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def between(ranges):
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ranges) or "0"


def pick_emphasis(segs, keep, st, memo):
    """강조할 문장 번호 + 제목·설명·챕터·썸네일 초안. 올라마가 없으면 규칙으로."""
    out_len = sum(e - s for s, e in keep)
    n = max(1, round(out_len / 60 * st["zoom"]["emphasis_per_min"]))
    sents = [(i, s["text"]) for i, s in enumerate(segs) if s["text"].strip() and to_out(s["start"], s["end"], keep)]
    meta = None
    if sents:
        listing = "\n".join(f"{i}: {t}" for i, t in sents)
        meta = ollama_json(
            "너는 한국 유튜브 편집자다. 말하는 영상의 대본을 보고 편집 지시를 JSON 으로만 낸다. 없는 내용은 지어내지 않는다.",
            f"대본(번호: 문장)\n{listing}\n\n"
            + (f"고객 요청 메모: {memo}\n\n" if memo else "")
            + f"다음 JSON 을 내라: {{\"emphasis\": [화면 확대+노란 자막으로 강조할 핵심 문장 번호 {n}개], "
              "\"titles\": [유튜브 제목 후보 3개, 30자 이내, 낚시·과장 금지], \"description\": \"설명란 3~5줄\", "
              "\"chapters\": [{\"id\": 시작 문장 번호, \"title\": \"챕터 이름\"}] (첫 챕터는 첫 문장, 3~8개), "
              "\"thumbnail\": [썸네일 큰 글씨 후보 3개, 12자 이내]}")
    ids = {i for i, _ in sents}
    if meta and isinstance(meta.get("emphasis"), list):
        emph = {int(x) for x in meta["emphasis"] if str(x).isdigit() and int(x) in ids}
    else:
        scored = sorted(sents, key=lambda it: (-sum(w in it[1] for w in EMPH_WORDS) - ("!" in it[1]), -len(it[1])))
        emph = {i for i, _ in scored[:n]}
        meta = None
    return emph, meta


def cmd_edit(a, notify=True):
    src = pathlib.Path(a.input).resolve()
    st = json.loads(pathlib.Path(a.style or DEFAULT_STYLE).read_text(encoding="utf-8"))
    out = pathlib.Path(a.out).resolve()
    work = out / "_작업"
    work.mkdir(parents=True, exist_ok=True)
    info = probe(src)
    fps = st.get("fps") or round(info["fps"])
    W, H = info["w"] - info["w"] % 2, info["h"] - info["h"] % 2
    cut = st["cut"]

    # 1) 말하는 구간 찾기 (무음 빼기)
    sil = silences(src, cut["silence_db"], cut["min_silence"])
    talk, t = [], 0.0
    for s, e in sil:
        if s > t:
            talk.append((t, s))
        t = e if e is not None else info["dur"]
    if t < info["dur"]:
        talk.append((t, info["dur"]))
    p = cut["pad"]
    keep = merge([(max(0, s - p), min(info["dur"], e + p)) for s, e in talk], gap=cut["merge_gap"], min_len=0.3)
    if not keep:
        sys.exit("[막힘] 말소리를 찾지 못함 — cut.silence_db 를 낮춰(예: -45) 다시")

    # 2) 받아쓰기 + '음/어' 빼기
    if a.transcript:
        segs = json.loads(pathlib.Path(a.transcript).read_text(encoding="utf-8"))
        (work / "transcript.json").write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        segs = transcribe(src, work)
    fillers = []
    if cut.get("remove_fillers"):
        for s in segs:
            for w in s.get("words") or []:
                if w["word"].strip().strip(".,!?") in FILLERS and w["end"] - w["start"] >= 0.15:
                    fillers.append((w["start"], w["end"]))
        keep = merge(subtract(keep, fillers), gap=0.04)

    # 3) 강조 문장·메타
    memo = a.memo or ""
    emph, meta = pick_emphasis(segs, keep, st, memo)

    # 4) 자막 (완성본 시각으로)
    cues = []
    for s, e, text, si in build_cues(segs, st["subtitle"]["max_chars"]):
        r = to_out(s, e, keep)
        if r and text:
            cues.append((r[0], max(r[1], r[0] + 0.4), text, si))
    for i in range(len(cues) - 1):  # 겹치지 않게
        if cues[i][1] > cues[i + 1][0]:
            cues[i] = (cues[i][0], cues[i + 1][0], cues[i][2], cues[i][3])
    stem = src.stem
    write_ass(work / "subs.ass", cues, emph, W, H, st)
    write_srt(out / f"{stem}.srt", cues)
    write_edl(out / f"{stem}_컷목록.edl", keep, src.name, fps)

    # 5) 확대 구간: 컷마다 번갈아(점프컷 가림) + 강조 문장
    off, alt = 0.0, []
    for i, (s, e) in enumerate(keep):
        if i % 2 == 1:
            alt.append((off, off + e - s))
        off += e - s
    out_len = off
    em_r = [r for r in (to_out(segs[i]["start"], segs[i]["end"], keep) for i in sorted(emph)) if r]
    z1, z2 = st["zoom"]["jump_cut_alt"], st["zoom"]["emphasis"]

    # 6) ffmpeg 필터 (설명: fps 고정 → 구간만 남김 → 확대 겹치기 → 자막 → 소리 맞추기)
    sel = between(keep)
    v = [f"[0:v]fps={fps},scale={W}:{H},setsar=1,select='{sel}',setpts=N/FRAME_RATE/TB,split=3[b][za][ze]",
         f"[za]crop=iw/{z1}:ih/{z1},scale={W}:{H},setsar=1[za2]",
         f"[ze]crop=iw/{z2}:ih/{z2},scale={W}:{H},setsar=1[ze2]",
         f"[b][za2]overlay=enable='{between(alt) if z1 > 1.0 else '0'}'[v1]",
         f"[v1][ze2]overlay=enable='{between(em_r)}'[v2]",
         "[v2]ass=subs.ass" + (f":fontsdir='{st['subtitle']['fonts_dir']}'" if st["subtitle"].get("fonts_dir") else "") + "[vout]"]
    au = st["audio"]
    v.append(f"[0:a]aselect='{sel}',asetpts=N/SR/TB,loudnorm=I={au['target_lufs']}:TP=-1.5:LRA=11,aresample=48000[voice]")
    inputs = ["-i", str(src)]
    bgm = au.get("bgm") and pathlib.Path(au["bgm"]).expanduser()
    if bgm and bgm.exists():
        inputs += ["-stream_loop", "-1", "-i", str(bgm)]
        v += ["[voice]asplit[va][vsc]",
              f"[1:a]aresample=48000,volume={au['bgm_db']}dB[bg]",
              "[bg][vsc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[bgd]",
              "[va][bgd]amix=inputs=2:duration=first:normalize=0[aout]"]
    else:
        v.append("[voice]anull[aout]")
    (work / "filter.txt").write_text(";\n".join(v), encoding="utf-8")
    final = out / f"{stem}_완성.mp4"
    vcodec = os.environ.get("AUTOEDIT_VCODEC", "libx264")
    vq = ["-preset", "veryfast", "-crf", "20"] if vcodec == "libx264" else ["-b:v", "12M"]
    t0 = time.time()
    run(["ffmpeg", "-y", "-hide_banner", *inputs, "-filter_complex_script", "filter.txt",
         "-map", "[vout]", "-map", "[aout]", "-c:v", vcodec, *vq, "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(final)], cwd=work)
    shutil.copy(work / "subs.ass", out / f"{stem}.ass")

    # 7) 메타·보고
    md = [f"# {stem} — 편집 초안 ({dt.date.today()})", ""]
    if meta:
        md += ["## 제목 후보", *[f"- {x}" for x in meta.get("titles", [])], "", "## 설명란", meta.get("description", ""), "",
               "## 챕터 (설명란에 그대로 붙여넣기)"]
        for c in meta.get("chapters", []):
            cid = c.get("id")
            if isinstance(cid, int) and 0 <= cid < len(segs):
                r = to_out(segs[cid]["start"], segs[cid]["end"], keep)
                if r:
                    md.append(f"{hhmmss(r[0])} {c.get('title', '')}")
        md += ["", "## 썸네일 글씨 후보", *[f"- {x}" for x in meta.get("thumbnail", [])]]
    else:
        md += ["(올라마 연결이 안 돼 제목·설명·챕터는 비워 둠. 강조 문장은 규칙으로 골랐음)"]
    md += ["", "## 강조한 문장", *[f"- {segs[i]['text']}" for i in sorted(emph)]]
    (out / f"{stem}_제목설명.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    report = (f"[완료] 편집 초안 · {stem}\n- 원본 {hhmmss(info['dur'])} → 완성 {hhmmss(out_len)} "
              f"(줄인 비율 {100 - out_len / info['dur'] * 100:.0f}%) · 컷 {len(keep)}개 · '음/어' {len(fillers)}곳 · 강조 {len(emph)}곳 · 자막 {len(cues)}줄\n"
              f"- 렌더 {time.time() - t0:.0f}초 · 스타일 {st.get('name')}\n- 위치: {out}\n"
              + (f"- 고객 메모: {memo}\n" if memo else "")
              + "- 다음: 대표님 확인(강조·자막 오타) → `deliver` 로 고객 03_완성 에 전달")
    (out / "보고.md").write_text(report + "\n", encoding="utf-8")
    print(report)
    if notify and a.post:
        post_room(a.post, report)
    return report


# ---------------------------------------------------------------- 드라이브 폴더 감시
def client_dirs(root):
    return [d for d in sorted(root.iterdir()) if d.is_dir() and (d / "01_원본").is_dir() and not d.name.startswith("_")]


def cmd_watch(a):
    root = pathlib.Path(a.root).expanduser().resolve()
    review = root / "_검토대기"
    seen_size = {}
    while True:
        for c in client_dirs(root):
            if (c / "brief.json").exists():  # 인스타 광고 고객 → 기획안부터 (ads.py)
                from ads import watch_ads_client
                watch_ads_client(c, review, seen_size, a.once, a.post)
                continue
            done_f = c / ".autoedit_done.json"
            done = set(json.loads(done_f.read_text(encoding="utf-8"))) if done_f.exists() else set()
            for f in sorted((c / "01_원본").iterdir()):
                if f.suffix.lower() not in VIDEO_EXT or f.name in done:
                    continue
                size = f.stat().st_size
                if not a.once and seen_size.get(f) != size:  # 드라이브 업로드 중이면 다음 바퀴에
                    seen_size[f] = size
                    continue
                memo_f = c / "02_요청" / (f.stem + ".txt")
                style = c / "style.json"
                ns = argparse.Namespace(input=str(f), out=str(review / c.name / f.stem),
                                        style=str(style) if style.exists() else None, transcript=None,
                                        memo=memo_f.read_text(encoding="utf-8").strip() if memo_f.exists() else "", post=None)
                print(f"편집 시작: {c.name}/{f.name}")
                report = cmd_edit(ns, notify=False)
                done.add(f.name)
                done_f.write_text(json.dumps(sorted(done), ensure_ascii=False), encoding="utf-8")
                if a.post:
                    post_room(a.post, report.replace("[완료]", f"[완료] ({c.name})", 1))
        if a.once:
            break
        time.sleep(a.interval)


def cmd_deliver(a):
    root = pathlib.Path(a.root).expanduser().resolve()
    src = root / "_검토대기" / a.client / a.video
    dst = root / a.client / "03_완성" / a.video
    if not src.is_dir():
        sys.exit(f"[막힘] 검토대기에 없음: {src}")
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file() and f.name != "보고.md":
            shutil.copy2(f, dst / f.name)
    print(f"전달함 → {dst}")
    if a.post:
        post_room(a.post, f"[완료] 전달 · {a.client} · {a.video} → 03_완성")


def main():
    p = argparse.ArgumentParser(description="올레마 자동 편집기 (시제품)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("style", help="참고 영상 → 스타일 카드")
    s.add_argument("refs", nargs="+")
    s.add_argument("--out", required=True)
    s.add_argument("--name")
    s.set_defaults(fn=cmd_style)
    e = sub.add_parser("edit", help="원본 1개 편집")
    e.add_argument("input")
    e.add_argument("--out", required=True)
    e.add_argument("--style")
    e.add_argument("--transcript", help="받아쓰기 대신 쓸 대본 JSON [{start,end,text,words?}]")
    e.add_argument("--memo", help="고객 요청 메모")
    e.add_argument("--post", metavar="ROOM")
    e.set_defaults(fn=cmd_edit)
    w = sub.add_parser("watch", help="드라이브 폴더 감시")
    w.add_argument("--root", required=True, help="드라이브 동기화 폴더 (고객 폴더들이 들어 있는 곳)")
    w.add_argument("--interval", type=int, default=600)
    w.add_argument("--once", action="store_true", help="한 바퀴만 (시험·예약 실행용)")
    w.add_argument("--post", metavar="ROOM")
    w.set_defaults(fn=cmd_watch)
    d = sub.add_parser("deliver", help="확인 끝난 결과를 고객 03_완성 으로")
    d.add_argument("--root", required=True)
    d.add_argument("--client", required=True)
    d.add_argument("--video", required=True, help="원본 파일 이름(확장자 빼고)")
    d.add_argument("--post", metavar="ROOM")
    d.set_defaults(fn=cmd_deliver)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""올레마 인스타 광고 편집기 — 촬영본 전체 분석 → 기획안 → (수정) → 광고·쇼츠 자동 편집.

  client  새 고객 폴더 만들기 (01_원본 · 02_요청 · 03_완성 · brief.json)
  plan    촬영본 폴더 전체 → 장면 목록 + 스틸 + 초 단위 기획안(15초·30초) + 후킹 3종 + 쇼츠 3개 안 (HTML·JSON)
  revise  고객 수정 요청(말로) → 기획안 JSON 고침 → HTML 다시
  ads     승인된 기획안 → 후킹 3종 × (9:16 릴스, 4:5 피드) 광고 + 9:16 쇼츠 3개

흐름: plan → 대표님이 기획안.html 을 고객에게 보여 줌(승인방 거쳐) → revise 로 고침 → ads → deliver(autoedit.py)
"""
import argparse
import base64
import datetime as dt
import json
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from autoedit import (VIDEO_EXT, hhmmss, ollama_json, post_room, run, transcribe)  # noqa: E402

RATIOS = {"9x16": (1080, 1920), "4x5": (1080, 1350)}
# 릴스는 아래쪽(설명·버튼)과 위쪽(계정 이름)이 가려진다 → 자막을 안전 구역에
SAFE = {"9x16": {"bottom": 0.30, "top": 0.16}, "4x5": {"bottom": 0.10, "top": 0.08}}
ROLES = ["후킹", "문제", "해결", "혜택", "증거", "행동유도"]

BRIEF_TEMPLATE = {
    "type": "ads",
    "client": "",
    "product": "무엇을 파나 (예: 수제 소금빵)",
    "offer": "이번 광고의 혜택 (예: 오픈 기념 2+1, 12/20까지)",
    "target": "누구에게 (예: 근처 직장인 30대)",
    "cta": "마지막에 시킬 행동 (예: 프로필 링크에서 예약)",
    "tone": "말투·분위기 (예: 밝고 빠르게, 반말 금지)",
    "must_say": ["꼭 넣을 말"],
    "avoid": ["최고·1등·효능 같은 과장 표현"],
    "lengths": [15, 30],
    "ratios": ["9x16", "4x5"],
    "bgm": "",
    "bgm_db": -18,
    "font": "Pretendard",
}


# ---------------------------------------------------------------- 공용
def probe2(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    j = json.loads(out[out.index("{"):])
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if not v:
        return None
    w, h = int(v["width"]), int(v["height"])
    rot = int((v.get("tags") or {}).get("rotate", 0) or 0)
    for sd in v.get("side_data_list") or []:
        rot = int(sd.get("rotation", rot) or rot)
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"dur": float(j["format"]["duration"]), "w": w, "h": h,
            "audio": any(s["codec_type"] == "audio" for s in j["streams"])}


def scene_cuts(path):
    o = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
             "scale=320:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"])
    return [float(x) for x in re.findall(r"pts_time:([\d.]+)", o)]


def yavg(img):
    o = run(["ffmpeg", "-hide_banner", "-i", str(img), "-vf", "signalstats,metadata=print:key=lavfi.signalstats.YAVG",
             "-f", "null", "-"])
    m = re.search(r"YAVG=([\d.]+)", o)
    return float(m.group(1)) if m else 128.0


def load_brief(path):
    b = dict(BRIEF_TEMPLATE)
    if path and pathlib.Path(path).exists():
        b.update(json.loads(pathlib.Path(path).read_text(encoding="utf-8")))
    return b


# ---------------------------------------------------------------- 장면 목록
def catalog(clips, work, transcript_dir=None):
    stills = work / "stills"
    stills.mkdir(parents=True, exist_ok=True)
    shots, n = [], 0
    for ci, clip in enumerate(clips):
        info = probe2(clip)
        if not info:
            continue
        tdir = work / "tr" / clip.stem
        tdir.mkdir(parents=True, exist_ok=True)
        tfile = pathlib.Path(transcript_dir) / f"{clip.stem}.json" if transcript_dir else None
        segs = json.loads(tfile.read_text(encoding="utf-8")) if tfile and tfile.exists() else (
            transcribe(clip, tdir) if info["audio"] else [])
        bounds = [0.0] + [c for c in scene_cuts(clip) if 0.5 < c < info["dur"] - 0.5] + [info["dur"]]
        pieces = []
        for s, e in zip(bounds, bounds[1:]):  # 긴 장면은 6초 단위로 쪼개 고르기 쉽게
            while e - s > 8:
                pieces.append((s, s + 6))
                s += 6
            pieces.append((s, e))
        merged = []
        for s, e in pieces:  # 0.8초 미만 조각은 앞 장면에 붙임
            if merged and e - s < 0.8:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        for s, e in merged:
            n += 1
            sid = f"S{n:02d}"
            img = stills / f"{sid}.jpg"
            run(["ffmpeg", "-y", "-ss", f"{(s + e) / 2:.2f}", "-i", str(clip), "-frames:v", "1",
                 "-vf", "scale=360:-2", "-q:v", "4", str(img)])
            text = " ".join(x["text"] for x in segs if x["end"] > s and x["start"] < e).strip()
            y = yavg(img)
            flags = (["어두움"] if y < 35 else []) + (["짧음"] if e - s < 1.2 else [])
            shots.append({"id": sid, "clip": str(clip), "clip_name": clip.name, "start": round(s, 2), "end": round(e, 2),
                          "dur": round(e - s, 2), "speech": text, "flags": flags, "still": str(img),
                          "vertical": info["h"] > info["w"], "audio": info["audio"]})
        print(f"분석 {clip.name}: {info['dur']:.0f}초 → 장면 {len(merged)}개")
    return shots


# ---------------------------------------------------------------- 기획안
def fallback_plan(shots, brief):
    """올라마가 없을 때: 말이 있는 장면 → 밝은 장면 순으로 채운다."""
    usable = [s for s in shots if "어두움" not in s["flags"]] or shots
    order = sorted(usable, key=lambda s: (not s["speech"], -s["dur"]))
    def rows_for(length):
        caps = [brief["product"], brief["offer"], *brief.get("must_say", [])]
        rows, t, i = [], 0.0, 0
        body_end = length - 2.5  # 마지막 2.5초는 행동유도
        while t < body_end - 0.4 and i < 60:
            s = order[i % len(order)]
            lap = i // len(order)  # 같은 장면을 다시 쓰면 다른 부분부터
            f = min(lap * 2.0, max(0.0, s["dur"] - 1.5))
            d = round(min(s["dur"] - f, 2.0 if not rows else 3.0, body_end - t), 2)
            if d >= 0.5:
                role = "후킹" if not rows else ROLES[1 + (len(rows) - 1) % 4]
                cap = s["speech"][:30] if s["speech"] and lap == 0 else caps[len(rows) % len(caps)]
                rows.append({"role": role, "shot": s["id"], "from": f, "dur": d, "caption": cap})
                t += d
            i += 1
        last = order[0]
        rows.append({"role": "행동유도", "shot": last["id"], "from": max(0.0, last["dur"] - 2.5),
                     "dur": round(min(2.5, last["dur"]), 2), "caption": brief["cta"]})
        return rows
    hooks_cap = [f"{brief['target']}, 잠깐만요!", brief["offer"], f"{brief['product']}, 아직 모르세요?"]
    hooks = [{"name": n, "shot": order[k % len(order)]["id"], "from": 0.0, "caption": c}
             for k, (n, c) in enumerate(zip("ABC", hooks_cap))]
    sp = [s for s in sorted(shots, key=lambda s: -len(s["speech"])) if s["speech"]][:3] or order[:3]
    shorts = [{"title": s["speech"][:20] or f"쇼츠 {k + 1}", "rows": [
        {"role": "본문", "shot": s["id"], "from": 0.0, "dur": s["dur"], "caption": s["speech"][:40]}]} for k, s in enumerate(sp)]
    return {"concept": f"{brief['product']} — {brief['offer']}", "versions": [{"length": L, "rows": rows_for(L)} for L in brief["lengths"]],
            "hooks": hooks, "shorts": shorts, "made_by": "규칙(올라마 없음)"}


def llm_plan(shots, brief, request=None, current=None):
    cat = "\n".join(f"{s['id']} | {s['clip_name']} {hhmmss(s['start'])}~ | {s['dur']}초 | "
                    f"{'세로' if s['vertical'] else '가로'} | {','.join(s['flags']) or '-'} | 말: {s['speech'][:80] or '(없음)'}"
                    for s in shots)
    schema = ('{"concept": "한 줄 콘셉트", "versions": [{"length": 15, "rows": [{"role": "후킹|문제|해결|혜택|증거|행동유도", '
              '"shot": "S03", "from": 장면 안에서 시작 초, "dur": 길이 초, "caption": "화면 자막(20자 안팎)", "note": "화면 설명"}]}], '
              '"hooks": [{"name": "A", "shot": "S05", "from": 0, "caption": "첫 2초 자막"} 3개], '
              '"shorts": [{"title": "쇼츠 제목", "rows": [위와 같은 형식, 합 15~30초]} 3개]}')
    sys_p = ("너는 한국 인스타그램 광고(릴스) 기획자다. 주어진 장면 목록에서만 골라 기획한다. 없는 장면·사실·가격·효능은 지어내지 않는다. "
             "첫 2초에 멈추게 하고, 마지막은 행동유도로 끝낸다. 어두운 장면은 피한다. JSON 만 낸다.")
    if current:
        prompt = (f"장면 목록\n{cat}\n\n현재 기획안\n{json.dumps(current, ensure_ascii=False)}\n\n"
                  f"고객 수정 요청: {request}\n\n요청대로 고친 기획안 전체를 같은 형식으로 내라. 요청과 관계없는 곳은 그대로 둔다.")
    else:
        prompt = (f"브리프\n{json.dumps({k: v for k, v in brief.items() if k not in ('bgm', 'bgm_db', 'font')}, ensure_ascii=False)}\n\n"
                  f"장면 목록 (id | 파일 시각 | 길이 | 방향 | 문제 | 말)\n{cat}\n\n"
                  f"길이 {brief['lengths']}초 버전마다 rows 를 짜라 (row 하나 1.5~4초, 합이 길이와 같게). 형식: {schema}")
    return ollama_json(sys_p, prompt)


def validate(plan, shots):
    by = {s["id"]: s for s in shots}
    def fix_rows(rows):
        out = []
        for r in rows or []:
            s = by.get(str(r.get("shot")))
            if not s:
                continue
            f = max(0.0, min(float(r.get("from") or 0), s["dur"] - 0.5))
            d = max(0.5, min(float(r.get("dur") or 2), s["dur"] - f))
            out.append({"role": r.get("role", ""), "shot": s["id"], "from": round(f, 2), "dur": round(d, 2),
                        "caption": str(r.get("caption", ""))[:60], "note": str(r.get("note", ""))[:80]})
        return out
    plan["versions"] = [{"length": v.get("length"), "rows": fix_rows(v.get("rows"))} for v in plan.get("versions", [])]
    plan["versions"] = [v for v in plan["versions"] if v["rows"]]
    hooks = []
    for h in plan.get("hooks", []):
        fr = fix_rows([dict(h, dur=2)])
        if fr:
            hooks.append({"name": str(h.get("name", "?")), "shot": fr[0]["shot"], "from": fr[0]["from"], "caption": fr[0]["caption"]})
    plan["hooks"] = hooks[:3]
    plan["shorts"] = [{"title": s.get("title", ""), "rows": fix_rows(s.get("rows"))} for s in plan.get("shorts", [])]
    plan["shorts"] = [s for s in plan["shorts"] if s["rows"]][:3]
    return plan


def img64(path):
    return "data:image/jpeg;base64," + base64.b64encode(pathlib.Path(path).read_bytes()).decode()


def render_html(plan, shots, brief, out):
    by = {s["id"]: s for s in shots}
    esc = lambda x: (str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))  # noqa: E731
    def table(rows):
        t, h = 0.0, ['<table><tr><th>시간</th><th>역할</th><th>장면</th><th>자막</th><th>원본</th></tr>']
        for r in rows:
            s = by[r["shot"]]
            h.append(f"<tr><td class=t>{t:.1f}–{t + r['dur']:.1f}초</td><td>{esc(r['role'])}</td>"
                     f"<td><img src='{img64(s['still'])}'><br><small>{s['id']}</small></td>"
                     f"<td><b>{esc(r['caption'])}</b><br><small>{esc(r.get('note', ''))}</small></td>"
                     f"<td><small>{esc(s['clip_name'])}<br>{hhmmss(s['start'] + r['from'])} · 말: {esc(s['speech'][:40]) or '-'}</small></td></tr>")
            t += r["dur"]
        return "".join(h) + "</table>"
    parts = [f"<h1>{esc(brief.get('client') or '')} 인스타 광고 기획안</h1>",
             f"<p class=m>{dt.date.today()} · 콘셉트: <b>{esc(plan.get('concept', ''))}</b> · 혜택: {esc(brief['offer'])} · "
             f"행동유도: {esc(brief['cta'])}</p>",
             "<h2>첫 2초 후킹 3종 (광고는 3개를 같이 돌려 반응 좋은 것을 남깁니다)</h2><div class=hk>"]
    for hk in plan["hooks"]:
        parts.append(f"<div><img src='{img64(by[hk['shot']]['still'])}'><b>{esc(hk['name'])}</b> {esc(hk['caption'])}</div>")
    parts.append("</div>")
    for v in plan["versions"]:
        tot = sum(r["dur"] for r in v["rows"])
        gap = tot - (v["length"] or tot)
        warn = f" <span class=w>⚠ 목표보다 {abs(gap):.1f}초 {'짧음' if gap < 0 else '김'} — 길이 조정 필요</span>" if abs(gap) > 1 else ""
        parts += [f"<h2>{v['length']}초 버전 (실제 {tot:.1f}초){warn}</h2>", table(v["rows"])]
    for i, s in enumerate(plan["shorts"], 1):
        parts += [f"<h2>쇼츠 {i} — {esc(s['title'])}</h2>", table(s["rows"])]
    parts.append("<p class=m>수정하실 곳은 '몇 초 줄 → 이렇게' 로 알려 주세요. 승인 후 9:16(릴스)·4:5(피드) 로 편집합니다.</p>")
    css = ("body{font-family:-apple-system,'Pretendard','Noto Sans KR',sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#222}"
           "table{border-collapse:collapse;width:100%;margin:8px 0 24px}td,th{border:1px solid #ddd;padding:6px;vertical-align:top;font-size:14px}"
           "th{background:#f4f4f4}img{max-width:140px;max-height:120px;border-radius:6px;object-fit:contain}.t{white-space:nowrap}"
           ".m{color:#555}.w{color:#c0392b;font-weight:600}.hk{display:flex;gap:12px;flex-wrap:wrap}.hk div{width:200px}"
           ".hk img{max-width:200px;max-height:180px;display:block;margin-bottom:4px}")
    out.write_text(f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                   f"<title>광고 기획안</title><style>{css}</style>{''.join(parts)}", encoding="utf-8")


def cmd_plan(a):
    src = pathlib.Path(a.src)
    clips = sorted(f for f in (src.iterdir() if src.is_dir() else [src]) if f.suffix.lower() in VIDEO_EXT)
    if not clips:
        sys.exit(f"[막힘] 영상이 없음: {src}")
    brief = load_brief(a.brief)
    out = pathlib.Path(a.out).resolve()
    work = out / "_작업"
    work.mkdir(parents=True, exist_ok=True)
    shots = catalog(clips, work, a.transcripts)
    plan = llm_plan(shots, brief) or fallback_plan(shots, brief)
    plan = validate(plan, shots)
    if not plan["versions"]:
        plan = validate(fallback_plan(shots, brief), shots)
    plan.setdefault("made_by", "올라마")
    (work / "shots.json").write_text(json.dumps(shots, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "기획안.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=1), encoding="utf-8")
    render_html(plan, shots, brief, out / "기획안.html")
    off = [f"{v['length']}초→실제 {sum(r['dur'] for r in v['rows']):.1f}초" for v in plan["versions"]
           if abs(sum(r["dur"] for r in v["rows"]) - (v["length"] or 0)) > 1]
    msg = (f"[컨펌필요] 광고 기획안 · {brief.get('client') or src.name} · 촬영본 {len(clips)}개 → 장면 {len(shots)}개\n"
           + (f"- ⚠ 길이 안 맞음: {', '.join(off)} (revise 로 조정)\n" if off else "")
           + f"- 버전 {', '.join(str(v['length']) + '초' for v in plan['versions'])} · 후킹 {len(plan['hooks'])}종 · 쇼츠 {len(plan['shorts'])}개 · {plan['made_by']}\n"
           f"- 기획안: {out / '기획안.html'}\n- 다음: 대표님 확인 → 고객 공유(승인방) → 수정은 `ads.py revise` → 승인되면 `ads.py ads`")
    print(msg)
    if a.post:
        post_room(a.post, msg)
    return out


def cmd_revise(a):
    d = pathlib.Path(a.plan_dir).resolve()
    plan = json.loads((d / "기획안.json").read_text(encoding="utf-8"))
    shots = json.loads((d / "_작업" / "shots.json").read_text(encoding="utf-8"))
    brief = load_brief(d / "brief.json")
    new = llm_plan(shots, brief, request=a.request, current=plan)
    if not new:
        sys.exit("[막힘] 수정에는 올라마가 필요함. 급하면 기획안.json 의 caption·shot 을 직접 고치고 `revise --rerender`")
    new = validate(new, shots)
    n = len(list(d.glob("기획안_v*.json"))) + 1
    shutil.copy(d / "기획안.json", d / f"기획안_v{n}.json")
    new["made_by"] = plan.get("made_by", "올라마")
    new.setdefault("history", plan.get("history", [])).append({"at": str(dt.datetime.now())[:16], "request": a.request})
    (d / "기획안.json").write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    render_html(new, shots, brief, d / "기획안.html")
    print(f"고침 → {d / '기획안.html'} (이전 판: 기획안_v{n}.json)")


def cmd_rerender(a):
    d = pathlib.Path(a.plan_dir).resolve()
    shots = json.loads((d / "_작업" / "shots.json").read_text(encoding="utf-8"))
    plan = validate(json.loads((d / "기획안.json").read_text(encoding="utf-8")), shots)
    (d / "기획안.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    render_html(plan, shots, load_brief(d / "brief.json"), d / "기획안.html")
    print(f"다시 그림 → {d / '기획안.html'}")


# ---------------------------------------------------------------- 광고 편집
def ass_file(path, rows, W, H, ratio, font, hook_first):
    def c(x):
        cs = int(round(x * 100))
        return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"
    size, sf = int(H * 0.041 if ratio == "9x16" else H * 0.047), SAFE[ratio]
    st = lambda n, col, sc, al, mv: (f"Style: {n},{font},{int(size * sc)},{col},&H000000FF,&H00000000,&H64000000,-1,0,0,0,"  # noqa: E731
                                     f"100,100,0,0,1,{max(2, int(size * 0.08))},0,{al},{int(W * 0.08)},{int(W * 0.08)},{int(H * mv)},1")
    L = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0", "", "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
         "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
         st("Default", "&H00FFFFFF", 1.0, 2, sf["bottom"]), st("Hook", "&H004DE1FF", 1.35, 8, sf["top"]), "",
         "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    t = 0.0
    for i, r in enumerate(rows):
        txt = r["caption"].replace("{", "(").replace("}", ")")
        if txt:
            L.append(f"Dialogue: 0,{c(t)},{c(t + r['dur'])},{'Hook' if i == 0 and hook_first else 'Default'},,0,0,0,,{txt}")
        t += r["dur"]
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def render(rows, shots, ratio, out_file, brief, work, hook_first=True):
    by = {s["id"]: s for s in shots}
    W, H = RATIOS[ratio]
    inputs, fl, labels, k = [], [], [], 0
    for i, r in enumerate(rows):
        s = by[r["shot"]]
        inputs += ["-ss", f"{s['start'] + r['from']:.3f}", "-t", f"{r['dur']:.3f}", "-i", s["clip"]]
        vi = k
        k += 1
        src_ar = 9 / 16 if s["vertical"] else 16 / 9
        if src_ar > (W / H) * 1.15:  # 가로 영상을 세로 칸에: 흐린 배경 + 가운데 원본
            fl.append(f"[{vi}:v]fps=30,split[a{i}][b{i}];[a{i}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2[bg{i}];"
                      f"[b{i}]scale={W}:{H}:force_original_aspect_ratio=decrease[fg{i}];[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v{i}]")
        else:
            fl.append(f"[{vi}:v]fps=30,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuv420p[v{i}]")
        if s["audio"]:
            fl.append(f"[{vi}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=0:{r['dur']:.3f}[a{i}]")
        else:
            inputs += ["-f", "lavfi", "-t", f"{r['dur']:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            fl.append(f"[{k}:a]aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
            k += 1
        labels.append(f"[v{i}][a{i}]")
    ass_file(work / "subs.ass", rows, W, H, ratio, brief.get("font", "Pretendard"), hook_first)
    fl.append(f"{''.join(labels)}concat=n={len(rows)}:v=1:a=1[cv][ca]")
    fl.append("[cv]ass=subs.ass[vout]")
    fl.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[voice]")
    bgm = brief.get("bgm") and pathlib.Path(brief["bgm"]).expanduser()
    if bgm and bgm.exists():
        inputs += ["-stream_loop", "-1", "-i", str(bgm)]
        fl += ["[voice]asplit[va][vsc]", f"[{k}:a]aresample=48000,volume={brief.get('bgm_db', -18)}dB[bg]",
               "[bg][vsc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=300[bgd]",
               "[va][bgd]amix=inputs=2:duration=first:normalize=0[aout]"]
    else:
        fl.append("[voice]anull[aout]")
    (work / "filter.txt").write_text(";\n".join(fl), encoding="utf-8")
    import os
    vcodec = os.environ.get("AUTOEDIT_VCODEC", "libx264")
    vq = ["-preset", "veryfast", "-crf", "20"] if vcodec == "libx264" else ["-b:v", "10M"]
    run(["ffmpeg", "-y", "-hide_banner", *inputs, "-filter_complex_script", "filter.txt", "-map", "[vout]", "-map", "[aout]",
         "-c:v", vcodec, *vq, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out_file)], cwd=work)


def cmd_ads(a):
    d = pathlib.Path(a.plan_dir).resolve()
    plan = json.loads((d / "기획안.json").read_text(encoding="utf-8"))
    shots = json.loads((d / "_작업" / "shots.json").read_text(encoding="utf-8"))
    brief = load_brief(d / "brief.json")
    out = pathlib.Path(a.out).resolve() if a.out else d / "결과"
    work = d / "_작업" / "render"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for v in plan["versions"]:
        for hk in plan["hooks"] or [{"name": "기본"}]:
            rows = [dict(r) for r in v["rows"]]
            if "shot" in hk:  # 첫 줄을 후킹 안으로 바꿈 (길이는 원래 첫 줄 유지)
                rows[0].update(shot=hk["shot"], caption=hk["caption"],
                               **{"from": hk["from"], "dur": min(rows[0]["dur"], next(s for s in shots if s["id"] == hk["shot"])["dur"] - hk["from"])})
            for ratio in brief["ratios"]:
                f = out / f"광고_{v['length']}초_훅{hk['name']}_{ratio}.mp4"
                render(rows, shots, ratio, f, brief, work)
                made.append(f.name)
                print(f"만듦 {f.name}")
    for i, s in enumerate(plan["shorts"], 1):
        f = out / f"쇼츠{i}_9x16.mp4"
        render(s["rows"], shots, "9x16", f, brief, work, hook_first=False)
        made.append(f.name)
        print(f"만듦 {f.name}")
    (out / "기획안.html").write_bytes((d / "기획안.html").read_bytes())
    msg = (f"[완료] 광고 편집 · {brief.get('client') or d.name} · {len(made)}개\n- 위치: {out}\n"
           f"- 다음: 대표님 확인 → `autoedit.py deliver` 로 고객 03_완성")
    (out / "보고.md").write_text(msg + "\n" + "\n".join(f"- {m}" for m in made) + "\n", encoding="utf-8")
    print(msg)
    if a.post:
        post_room(a.post, msg)


# ---------------------------------------------------------------- 고객 폴더 · 감시
def cmd_client(a):
    c = pathlib.Path(a.root).expanduser() / a.name
    for sub in ("01_원본", "02_요청", "03_완성"):
        (c / sub).mkdir(parents=True, exist_ok=True)
    if a.type == "ads":
        b = dict(BRIEF_TEMPLATE, client=a.name)
        if not (c / "brief.json").exists():
            (c / "brief.json").write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        shutil.copy(HERE / "styles" / "기본_말하는영상.json", c / "style.json")
    print(f"만듦 {c}  ← 이 폴더만 고객과 공유. brief.json/style.json 을 채우세요")


def watch_ads_client(c, review, seen_size, once, post):
    """광고 고객: 01_원본 에 새 파일이 다 올라오면(크기 멈춤) 전체로 기획안을 만든다."""
    files = sorted(f for f in (c / "01_원본").iterdir() if f.suffix.lower() in VIDEO_EXT)
    done_f = c / ".autoedit_done.json"
    done = set(json.loads(done_f.read_text(encoding="utf-8"))) if done_f.exists() else set()
    new = [f for f in files if f.name not in done]
    if not new:
        return
    sizes = {f: f.stat().st_size for f in new}
    if not once and any(seen_size.get(f) != s for f, s in sizes.items()):
        seen_size.update(sizes)
        return
    out = review / c.name / f"기획안_{dt.date.today()}"
    ns = argparse.Namespace(src=str(c / "01_원본"), brief=str(c / "brief.json"), out=str(out), transcripts=None, post=post)
    print(f"기획 시작: {c.name} (새 파일 {len(new)}개, 전체 {len(files)}개로 기획)")
    cmd_plan(ns)
    done_f.write_text(json.dumps(sorted(done | {f.name for f in new}), ensure_ascii=False), encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description="올레마 인스타 광고 편집기")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("client", help="새 고객 폴더")
    c.add_argument("--root", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--type", choices=["ads", "youtube"], default="ads")
    c.set_defaults(fn=cmd_client)
    pl = sub.add_parser("plan", help="촬영본 → 기획안")
    pl.add_argument("src", help="촬영본 폴더 또는 파일")
    pl.add_argument("--brief")
    pl.add_argument("--out", required=True)
    pl.add_argument("--transcripts", help="(시험용) 파일이름.json 대본이 든 폴더")
    pl.add_argument("--post", metavar="ROOM")
    pl.set_defaults(fn=cmd_plan)
    r = sub.add_parser("revise", help="수정 요청 반영")
    r.add_argument("plan_dir")
    r.add_argument("request", nargs="?", default="")
    r.add_argument("--rerender", action="store_true", help="기획안.json 을 손으로 고친 뒤 HTML 만 다시")
    r.set_defaults(fn=lambda a: cmd_rerender(a) if a.rerender else cmd_revise(a))
    ad = sub.add_parser("ads", help="기획안 → 광고·쇼츠")
    ad.add_argument("plan_dir")
    ad.add_argument("--out")
    ad.add_argument("--post", metavar="ROOM")
    ad.set_defaults(fn=cmd_ads)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()

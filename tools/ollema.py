#!/usr/bin/env python3
"""올레마 생산기 — 로컬 올라마(gpt-oss:120b)로 돈 되는 결과물을 만든다.

  content : 고객 브리프(JSON) → 2주치 콘텐츠 묶음(블로그·인스타·쇼츠) 초안   [상품 ③]
  review  : 정부과제 서류(텍스트/마크다운) → 빠진 항목·숫자 불일치·증빙 누락 표 [상품 ①]

결과는 파일로 저장하고, 원하면(--post) 회의실 방에 [완료] 보고를 올려 대사헌 교차검수로 넘긴다.
고객 자료는 이 스크립트 안에서 로컬 올라마로만 보낸다. 외부 AI 로 보내지 않는다.

환경 변수
  OLLAMA_URL     기본 http://localhost:11434
  OLLAMA_MODEL   기본 gpt-oss:120b
  ROOM_URL       회의실 주소 (예: https://ai-team-room-xxx.pages.dev)  --post 쓸 때만
  ROOM_API_KEY   회의실 API_KEY                                        --post 쓸 때만
  ROOM_SENDER    보고자 이름, 기본 '올라마'

예
  python3 tools/ollema.py content --brief 수익화/고객/예시_빵집.json --out out/빵집/2026-12-01
  python3 tools/ollema.py review --file 결과보고서.md --kind 결과보고서 --out out/리뷰.md --post ops
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gpt-oss:120b")
UA = "ai-team-room-agent/1.0"  # 기본 python UA 는 Cloudflare 가 403 으로 막을 수 있음
MAX_DOC_CHARS = 60000

# 한 번 실행 = 2주치. 격주 월요일에 돌리면 상품 ③ 의 월 수량과 맞는다.
PLANS = {
    "light": {"blog": 1, "insta": 4, "shorts": 1},
    "standard": {"blog": 2, "insta": 6, "shorts": 2},
}

# 식품·건강 표시광고에서 문제 되기 쉬운 말. 나오면 지우지 않고 '확인 필요'로 표시만 한다.
RISKY = ["최고", "1등", "최저가", "100%", "완치", "치료", "예방", "살 안", "다이어트 효과",
         "면역력", "혈압", "혈당", "당뇨", "항암", "부작용 없"]

SYSTEM_WRITER = (
    "너는 한국 소상공인 마케팅 카피라이터다. 사실만 쓰고, 브리프에 없는 가격·수상·인증·효능은 지어내지 않는다. "
    "식품·건강 효능 표현, 최고·1등·최저가 같은 최상급 표현, 다른 가게 비교는 쓰지 않는다. "
    "브리프의 말투를 따른다. 결과는 마크다운으로만 낸다."
)

SYSTEM_REVIEWER = (
    "너는 한국 정부지원사업(중기부·TP·창업진흥원) 결과보고·정산 검토자다. 문서를 대신 써 주지 말고 점검만 한다. "
    "없는 사실·수치를 만들어 내지 않는다. 확인할 수 없는 것은 '확인 필요'라고 쓴다. 결과는 마크다운 표로 낸다."
)

REVIEW_CHECKS = {
    "결과보고서": "협약 목표 대비 달성 수치(정량/정성), 항목별 빈칸, 사업계획서와 다른 내용, 기간·금액·인원 숫자 불일치, "
                 "성과 근거자료(사진·인증·매출 증빙) 누락, 향후 계획 누락",
    "정산": "비목별 집행액 합계와 총액 일치, 계획 대비 비목 변경(승인 필요 여부), 증빙(세금계산서·이체확인·계약서·검수조서) 누락, "
           "집행 기간 밖 지출, 불인정 가능성이 큰 지출",
    "사업계획서": "평가 항목(문제인식·실현가능성·성장전략·팀구성)별 빠진 내용, 근거 없는 수치, 일정·예산 앞뒤 불일치, "
                "심사위원이 물어볼 질문 5개. 문장을 대신 써 주지 말고 무엇을 보완할지만 쓴다",
    "사업비변경": "변경 전후 비목·금액 표의 합계 일치, 변경 사유의 구체성, 협약 목표 영향, 첨부해야 할 증빙",
}


def ollama_chat(system, prompt, num_ctx=32768, timeout=1800):
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {"num_ctx": num_ctx, "temperature": 0.6},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.URLError as e:
        sys.exit(f"[막힘] 올라마 연결 실패 ({OLLAMA_URL}): {e}. 맥에서 `ollama serve` 가 켜져 있는지 확인.")
    return (data.get("message") or {}).get("content", "").strip()


def post_room(room, content):
    base, key = os.environ.get("ROOM_URL"), os.environ.get("ROOM_API_KEY")
    if not base or not key:
        print("(--post 건너뜀: ROOM_URL / ROOM_API_KEY 없음)", file=sys.stderr)
        return
    body = json.dumps({"sender": os.environ.get("ROOM_SENDER", "올라마"), "content": content[:4000]}).encode()
    req = urllib.request.Request(f"{base.rstrip('/')}/api/rooms/{room}/messages", data=body, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
        print(f"회의실 #{room} 에 보고함")
    except urllib.error.URLError as e:
        print(f"(회의실 보고 실패: {e})", file=sys.stderr)


def risky_hits(text):
    return sorted({w for w in RISKY if w in text})


def brief_text(b):
    lines = [f"- {k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in b.items() if k != "plan"]
    return "브리프\n" + "\n".join(lines)


def cmd_content(a):
    brief = json.loads(pathlib.Path(a.brief).read_text(encoding="utf-8"))
    plan = PLANS[a.plan or brief.get("plan", "standard")]
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    b = brief_text(brief)
    jobs = [
        ("blog", plan["blog"], "네이버 블로그 글 {i}/{n}을 써라. 제목 1개, 소제목 3개, 본문 1,500자 내외. "
         "키워드를 제목과 본문에 자연스럽게 2~3번 넣는다. 마지막에 위치·영업시간 안내 자리는 [영업정보] 로 비워 둔다. "
         "이전 글과 다른 각도로: {angle}"),
        ("insta", 1, "인스타그램 게시물 {count}개를 써라. 각 게시물: ①첫 줄 후킹 문장 ②본문 3~5줄 ③해시태그 10개 "
         "④어떤 사진을 올리면 좋은지 한 줄. 번호를 붙여 구분한다."),
        ("shorts", plan["shorts"], "15~30초 쇼츠/릴스 대본 {i}/{n}을 써라. 표로: 초 | 화면 | 자막 | 말. "
         "첫 2초에 멈추게 하는 장면. 휴대폰으로 사장님이 직접 찍을 수 있는 장면만. 다른 각도로: {angle}"),
    ]
    angles = ["이번 주 소식", "만드는 과정·사장님 이야기", "손님이 자주 묻는 것", "계절·동네 이야기"]
    made, flags = [], []
    for kind, n, tmpl in jobs:
        for i in range(1, n + 1):
            prompt = b + "\n\n" + tmpl.format(i=i, n=n, angle=angles[(i - 1) % len(angles)], count=plan["insta"])
            text = ollama_chat(SYSTEM_WRITER, prompt)
            path = out / (f"{kind}.md" if n == 1 else f"{kind}_{i}.md")
            path.write_text(text + "\n", encoding="utf-8")
            hits = risky_hits(text)
            if hits:
                flags.append(f"{path.name}: {', '.join(hits)}")
            made.append(path.name)
            print(f"만듦 {path}" + (f"  ⚠ 확인 필요: {', '.join(hits)}" if hits else ""))
    report = (f"[완료] 콘텐츠 초안 · {brief.get('client', '?')} · {dt.date.today()} · {OLLAMA_MODEL}\n"
              f"- 위치: {out}\n- 파일: {', '.join(made)}\n"
              + (f"- ⚠ 표현 확인 필요: {'; '.join(flags)}\n" if flags else "- 표현 점검: 걸린 말 없음\n")
              + "- 다음: @대사헌 교차검수(사실·과장 표현) → 왕 [승인] 뒤 고객 전달")
    (out / "보고.md").write_text(report + "\n", encoding="utf-8")
    if a.post:
        post_room(a.post, report)


def cmd_review(a):
    src = pathlib.Path(a.file).read_text(encoding="utf-8", errors="replace")
    cut = len(src) > MAX_DOC_CHARS
    doc = src[:MAX_DOC_CHARS]
    checks = REVIEW_CHECKS[a.kind]
    prompt = (f"아래는 '{a.kind}' 문서다. 다음을 점검하라: {checks}.\n\n"
              "출력 형식:\n## 한 줄 결론\n## 고칠 곳 (표: # | 위치(항목/쪽) | 문제 | 왜 문제인가 | 무엇을 준비할지 | 급함(상/중/하))\n"
              "## 고객에게 받아야 할 자료 목록\n\n"
              + ("(주의: 문서가 길어 앞부분만 보냈다. 결론에 '뒷부분 미검토'라고 적어라.)\n" if cut else "")
              + "----- 문서 시작 -----\n" + doc + "\n----- 문서 끝 -----")
    text = ollama_chat(SYSTEM_REVIEWER, prompt, num_ctx=65536)
    out = pathlib.Path(a.out or (pathlib.Path(a.file).with_suffix("").as_posix() + f"_검토_{dt.date.today()}.md"))
    out.parent.mkdir(parents=True, exist_ok=True)
    head = f"# {a.kind} 검토 — {pathlib.Path(a.file).name} ({dt.date.today()}, {OLLAMA_MODEL}, 로컬)\n\n"
    out.write_text(head + text + "\n", encoding="utf-8")
    print(f"만듦 {out}" + ("  (문서가 길어 앞부분만 검토)" if cut else ""))
    if a.post:
        first = next((l for l in text.splitlines() if l.strip() and not l.startswith("#")), "")
        post_room(a.post, f"[완료] {a.kind} 검토 · {pathlib.Path(a.file).name}\n- 결과: {out}\n- 결론: {first[:300]}\n"
                          "- 다음: @대사헌 교차검수 → 고객 전달은 왕 [승인] 뒤. 고객 원문은 회의실에 올리지 않음")


def main():
    p = argparse.ArgumentParser(description="올레마 생산기 (로컬 올라마)")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("content", help="고객 브리프 → 2주치 콘텐츠 초안")
    c.add_argument("--brief", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--plan", choices=PLANS)
    c.add_argument("--post", metavar="ROOM", help="보고할 방 slug (예: ops)")
    c.set_defaults(fn=cmd_content)
    r = sub.add_parser("review", help="정부과제 서류 점검표")
    r.add_argument("--file", required=True)
    r.add_argument("--kind", required=True, choices=REVIEW_CHECKS)
    r.add_argument("--out")
    r.add_argument("--post", metavar="ROOM")
    r.set_defaults(fn=cmd_review)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()

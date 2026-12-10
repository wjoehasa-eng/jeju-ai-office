"""
제주 AI 비서실 — 마음기록 시트 연동 + 프라이버시 잠금 검증 (Playwright + 모의 /exec)
================================================================================
로컬에 앱을 띄우고, 마음기록 시트(`…/exec`) 요청은 Playwright 라우팅으로 **모의 시트**가
대신 응답합니다. 모의 시트는 mind-log `apps-script/Code.gs` v3 의 응답 모양을 그대로 흉내 냅니다
(JSONP GET `load`/`ping`/`upsert`, text/plain POST, 17열 기록·`deleted` 행·`source` 보존).

확인 항목
  1) `#ms=<base64url /exec>` 로 열면 주소가 자동 저장되고 시트에 연결됨 + 주소창 해시가 사라짐
  2) 시트 `기록` 의 줄이 마음기록 장부로 흡수됨(category·mood·patterns·source 보존)
  3) `deleted` 행은 장부에 들어오지 않음
  4) 「지금 불러오기」를 여러 번 눌러도 같은 id 는 중복되지 않음
  5) 앱의 예시 안건은 시트로 올리지 않음
  6) 마음카드를 저장하면 17열 규격으로 시트에 upsert 됨(앱 → 시트)
  7) 시트의 줄을 고치고 「지금 불러오기」 → 앱 카드가 따라 갱신됨(시트 → 앱)
  8) `🔒 AI 분석 제외` 카드: 카드에 저장되고, 프롬프트(상담 브리프·장기기억)에서 빠짐
  9) 합동회의 통계 자료에서 AI 제외 기록이 빠짐
 10) PIN 잠금: SHA-256 해시로만 저장(평문 없음), 잠기면 장부·상담 요약·회의록이 가려지고
     틀린 PIN 은 거부, 맞는 PIN 이면 다시 보임
 11) 공용 PC 정리: 이 기기의 마음기록·시트 주소·PIN·API 키가 지워짐
 12) 모바일 390px: 설정·마음기록 장부가 넘침 없이 보임
 13) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=/workspace/.libs/root/usr/lib/x86_64-linux-gnu python3 test/mind.py
결과·스크린샷: verification/2026-12-10-mind/
"""
import base64
import json
import os
import pathlib
import threading
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_MIND_OUT") or (ROOT / "verification" / "2026-12-10-mind"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_MIND_PORT", "8797"))

EXEC = "https://script.google.com/macros/s/TEST_MIND_EXEC/exec"
BAD = "https://script.google.com/macros/s/TEST_MIND_BAD/exec"

# ---------------------------------------------------------------- 모의 마음기록 시트
SEED = [
    {
        "id": "rec_mock_kkum", "createdAt": "2026-12-05 04:30:00", "updatedAt": "2026-12-05 04:30:00",
        "date": "2026-12-05", "category": "가정·육아", "moodScore": 2, "moodLabel": "서운함",
        "title": "부부 대화가 어긋난 밤",
        "situation": "아이 재운 뒤에 말이 자꾸 엇나갔다.",
        "autoThought": "나는 늘 혼자 떠안는 것 같다.",
        "coping": "그날은 말을 줄이고 다음 날 다시 이야기했다.",
        "summary": "혼자 떠안는다는 생각이 반복됨",
        "userWords": "", "aiInsight": "혼자 감당하려는 습관을 알아차림",
        "patterns": "과도한 책임감,타인 기준", "source": "kkum", "deleted": False,
    },
    {
        "id": "rec_mock_heehi", "createdAt": "2026-12-05 15:50:00", "updatedAt": "2026-12-05 15:50:00",
        "date": "2026-12-05", "category": "교직·일", "moodScore": 3, "moodLabel": "답답함",
        "title": "수학 숙제로 아이와 부딪힘",
        "situation": "숙제를 미루는 아이에게 목소리가 커졌다.",
        "autoThought": "내가 못 가르치는 것 같다.",
        "coping": "", "summary": "가르침에 대한 부담",
        "userWords": "", "aiInsight": "자기 효능감과 연결된 부담",
        "patterns": "자기비난", "source": "heehi", "deleted": False,
    },
    {
        "id": "rec_mock_deleted", "createdAt": "2026-12-06 10:00:00", "updatedAt": "2026-12-06 10:05:00",
        "date": "2026-12-06", "category": "나·감정", "moodScore": 1, "moodLabel": "무기력",
        "title": "지운 기록", "situation": "지운 기록입니다.", "autoThought": "",
        "coping": "", "summary": "", "userWords": "", "aiInsight": "",
        "patterns": "", "source": "mobong", "deleted": True,
    },
]

STATE = {"rows": [dict(r) for r in SEED], "log": [], "bad": False}
FIELDS = ["id", "createdAt", "updatedAt", "date", "category", "moodScore", "moodLabel", "title",
          "situation", "autoThought", "coping", "summary", "userWords", "aiInsight", "patterns",
          "source", "deleted"]


def truthy(v):
    return v is True or str(v).lower() in ("true", "1", "y", "yes")


def mock(action, rows=None, merge=False):
    if action in ("ping", "load"):
        return {"ok": True, "app": "mind-log", "version": 3, "updatedAt": "2026-12-10 02:00:00",
                "sheet": "기록", "count": len(STATE["rows"]),
                "records": [dict(r) for r in STATE["rows"]], "summaries": []}
    if action in ("upsert", "merge"):
        appended = updated = skipped = 0
        for rec in rows or []:
            rid = str(rec.get("id") or "").strip()
            if not rid:
                skipped += 1
                continue
            row = {k: rec.get(k, "") for k in FIELDS}
            row["deleted"] = truthy(rec.get("deleted"))
            hit = next((i for i, r in enumerate(STATE["rows"]) if r["id"] == rid), None)
            if hit is None:
                STATE["rows"].append(row)
                appended += 1
            else:
                cur = STATE["rows"][hit]
                if merge and str(cur.get("updatedAt") or "") > str(row.get("updatedAt") or ""):
                    skipped += 1
                    continue
                # Code.gs keepFilled_ — 빈 값은 기존 값을 지우지 않는다
                for k in FIELDS:
                    if k in ("id", "deleted"):
                        continue
                    if str(row.get(k) if row.get(k) is not None else "").strip() == "" and str(cur.get(k) or "").strip():
                        row[k] = cur[k]
                STATE["rows"][hit] = row
                updated += 1
        return {"ok": True, "appended": appended, "updated": updated, "skipped": skipped,
                "count": len(STATE["rows"]), "savedAt": "2026-12-10 02:30:00"}
    return {"ok": False, "error": "알 수 없는 action: " + str(action)}


def route_exec(route):
    u = urllib.parse.urlparse(route.request.url)
    if "TEST_MIND_BAD" in u.path:
        route.fulfill(status=200, content_type="text/html; charset=utf-8",
                      body="<html><body>not a web app</body></html>")
        return
    q = urllib.parse.parse_qs(u.query)
    cb = q.get("callback", [""])[0]
    action = q.get("action", ["ping"])[0]
    rows, merge = None, False
    post = route.request.post_data
    if post:
        try:
            body = json.loads(post)
        except Exception:
            body = {}
        action = body.get("action") or action
        rows = body.get("rows")
        merge = truthy(body.get("merge"))
        cb = body.get("callback") or cb
    elif q.get("rows"):
        try:
            rows = json.loads(q["rows"][0])
        except Exception:
            rows = None
        merge = truthy(q.get("merge", [""])[0])
    STATE["log"].append({"action": action, "rows": rows, "merge": merge})
    text = json.dumps(mock(action, rows, merge), ensure_ascii=False)
    if cb:
        route.fulfill(status=200, content_type="application/javascript; charset=utf-8",
                      body="%s(%s);" % (cb, text))
    else:
        route.fulfill(status=200, content_type="application/json; charset=utf-8", body=text)


class Static(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", PORT), Static)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d/index.html" % PORT


def b64url(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


errors, failures, report = [], [], {}


def check(name, cond, detail=""):
    report[name] = "ok" if cond else "FAIL"
    if cond:
        print("  ✓ " + name, flush=True)
    else:
        failures.append("%s %s" % (name, detail))
        print("  ✗ " + name + " " + detail, flush=True)


def msheet(page):
    return page.evaluate("() => window.__jeju.mindSheet()")


def agendas(page):
    return page.evaluate("() => window.__jeju.agendas()")


def by_id(page, aid):
    return next((a for a in agendas(page) if a["id"] == aid), None)


def wait_pulled(page, timeout=25000):
    page.wait_for_function("() => window.__jeju.mindSheet().pulled === true", timeout=timeout)


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append("[%s.console] %s" % (tag, m.text))

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append("[%s.pageerror] %s" % (tag, e)))
    page.on("dialog", lambda d: d.accept())


def local(page, key):
    return page.evaluate("(k) => localStorage.getItem(k)", key)


def new_counsel(page, title, ctx):
    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(500)
    page.click("#btnMindNewSession")
    page.wait_for_timeout(500)
    page.fill("#inNewAgTitle", title)
    page.fill("#inNewAgCtx", ctx)
    page.click("#btnCreateAgenda")
    page.wait_for_timeout(900)
    page.wait_for_timeout(200)


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])

    # ============================================================ 데스크톱
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
    ctx.route("https://script.google.com/**", route_exec)
    page = ctx.new_page()
    wire(page, "pc")

    print("\n[1] #ms= 자동 연결 · 주소창 해시 제거", flush=True)
    page.goto(BASE + "#ms=" + b64url(EXEC), wait_until="load")
    page.wait_for_timeout(1200)
    wait_pulled(page)
    st = msheet(page)
    check("마음기록 시트 주소 자동 저장", st["url"] == EXEC, str(st["url"]))
    check("연결 상태 on", st["status"] == "on", st["status"] + " " + str(st["err"]))
    check("주소창 #ms= 즉시 제거", "#" not in page.evaluate("() => location.href").split("index.html")[-1],
          page.evaluate("() => location.hash"))
    check("로컬에 주소 저장", (local(page, "jeju.mindsheet.url.v1") or "") == EXEC)

    print("\n[2] 시트 → 장부 흡수 · deleted 제외", flush=True)
    k = by_id(page, "rec_mock_kkum")
    h = by_id(page, "rec_mock_heehi")
    check("꿈동감동 기록 흡수", bool(k), "없음")
    if k:
        check("영역·감정 보존", k["counsel"]["category"] == "가정·육아" and k["counsel"]["moodScore"] == 2,
              "%s/%s" % (k["counsel"]["category"], k["counsel"]["moodScore"]))
        check("생각 습관 태그 보존", k["counsel"]["patterns"] == ["과도한 책임감", "타인 기준"],
              str(k["counsel"]["patterns"]))
        check("source(kkum) 상담가 보존", k["counsel"]["counselor"] == "kkum", k["counsel"]["counselor"])
        check("장부 모드 counsel", k["mode"] == "counsel", k["mode"])
    check("희희파워 기록 흡수", bool(h) and h["counsel"]["counselor"] == "heeh",
          str(h and h["counsel"]["counselor"]))
    check("deleted 행은 들어오지 않음", by_id(page, "rec_mock_deleted") is None)

    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(600)
    body = page.inner_text("#mindModalBody")
    check("전체 기록에 시트 제목 표시", "부부 대화가 어긋난 밤" in body and "수학 숙제로 아이와 부딪힘" in body,
          body[:120])
    pushes = [x for x in STATE["log"] if x["action"] in ("upsert", "merge")]
    sample_pushed = [r for x in pushes for r in (x["rows"] or []) if r.get("id") in ("ag-weekend", "ag-garmin")]
    check("예시 안건은 시트로 올리지 않음", not sample_pushed, str([r.get("id") for r in sample_pushed]))
    page.screenshot(path=str(OUT / "pc-mind-ledger-sheet.png"))

    print("\n[3] 중복 방지(여러 번 불러오기)", flush=True)
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    before = len(agendas(page))
    for _ in range(2):
        page.evaluate("() => window.__jeju.openSettings()")
        page.wait_for_timeout(300)
        page.click("#msPull")
        page.wait_for_timeout(1800)
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
    check("장부 건수 그대로", before == len(agendas(page)), "%d → %d" % (before, len(agendas(page))))
    check("같은 제목 중복 없음",
          len([a for a in agendas(page) if a["title"] == "부부 대화가 어긋난 밤"]) == 1)

    print("\n[4] 시트 → 앱 (시트에서 고친 뒤 불러오기)", flush=True)
    for r in STATE["rows"]:
        if r["id"] == "rec_mock_kkum":
            r["title"] = "부부 대화가 어긋난 밤 — 시트에서 고침"
            r["coping"] = "다음 날 아침에 짧게 다시 이야기했다"
            r["updatedAt"] = "2026-12-10 04:00:00"
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(300)
    page.click("#msPull")
    page.wait_for_timeout(2200)
    k = by_id(page, "rec_mock_kkum")
    check("앱 카드 제목 갱신", bool(k) and k["title"].startswith("부부 대화가 어긋난 밤 — 시트에서 고침"),
          str(k and k["title"]))
    coping = page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2'));
        const a = s.agendas.find(x => x.id === 'rec_mock_kkum'); return a && a.counsel ? a.counsel.coping : ''; }""")
    check("앱 카드 대처 갱신", "다음 날 아침" in coping, str(coping))
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)

    print("\n[5] 새 상담 카드 저장 → 시트 upsert", flush=True)
    new_counsel(page, "학기말 업무가 겹친 하루", "학기말 자료와 학부모 상담이 같은 주에 몰렸다.")
    page.evaluate("() => window.__jeju.openMind('card')")
    page.wait_for_timeout(600)
    page.fill("#mcSituation", "학기말 자료 마감과 학부모 상담이 겹쳤다.")
    page.fill("#mcAutoThought", "내가 다 해야 끝난다는 생각이 들었다.")
    page.fill("#mcInsight", "해야 할 몫을 나눠 적어 보기로 했다.")
    n_before = len(STATE["log"])
    page.click("#btnMcSave")
    page.wait_for_timeout(3000)
    ups = [x for x in STATE["log"][n_before:] if x["action"] in ("upsert", "merge")]
    check("시트로 upsert 전송", bool(ups), str([x["action"] for x in STATE["log"][n_before:]]))
    rec = ups[-1]["rows"][0] if ups and ups[-1]["rows"] else {}
    check("보낸 줄이 17열 규격", sorted(rec.keys()) == sorted(FIELDS), str(sorted(rec.keys())))
    check("보낸 줄 제목", rec.get("title") == "학기말 업무가 겹친 하루", str(rec.get("title")))
    check("보낸 줄 상황", rec.get("situation", "").startswith("학기말 자료 마감"), str(rec.get("situation")))
    check("보낸 줄 source", rec.get("source") in ("gemini", "heehi", "kkum", "mobong", "app"), str(rec.get("source")))
    check("시트 행도 늘어남", any(r["title"] == "학기말 업무가 겹친 하루" for r in STATE["rows"]))
    check("merge 요청으로 빈 값 덮지 않음", bool(ups) and ups[-1]["merge"] is True, str(ups and ups[-1]["merge"]))

    print("\n[6] 🔒 AI 분석 제외 카드", flush=True)
    new_id = page.evaluate("() => window.__jeju.agendas().find(a => a.title === '학기말 업무가 겹친 하루').id")
    page.evaluate("() => window.__jeju.openMind('card')")
    page.wait_for_timeout(500)
    if not page.locator("#mcAiExclude").is_checked():
        page.check("#mcAiExclude")
    page.click("#btnMcSave")
    page.wait_for_timeout(1200)
    mine = by_id(page, new_id)
    check("카드에 AI 제외 표시", bool(mine) and mine["counsel"]["aiExcluded"] is True,
          str(mine and mine["counsel"]["aiExcluded"]))
    brief_mine = page.evaluate("(id) => window.__jeju.counselBrief(id, 'gemini')", new_id)
    check("제외 카드의 저장 내용은 프롬프트에서 빠짐",
          "학기말 자료 마감과 학부모 상담" not in brief_mine and "AI 전송 제외 카드" in brief_mine,
          brief_mine[:160])
    brief_other = page.evaluate("(id) => window.__jeju.counselBrief(id, 'gemini')", "rec_mock_kkum")
    check("다른 카드의 장기기억에서도 빠짐", "학기말 업무가 겹친 하루" not in brief_other, brief_other[:200])
    stats_ai = page.evaluate("() => window.__jeju.mindStatsForAi()")
    total_all = len([a for a in agendas(page) if a["mode"] == "counsel"])
    check("합동회의 통계에서 빠짐", stats_ai["total"] == total_all - 1, "%s / 전체 %s" % (stats_ai["total"], total_all))
    check("카드 화면에 체크 유지", page.locator("#mcAiExclude").is_checked())

    print("\n[7] PIN 잠금 (SHA-256 저장 · 가림 · 해제)", flush=True)
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    page.fill("#inPin1", "1234")
    page.fill("#inPin2", "1234")
    page.click("#btnPinSet")
    page.wait_for_timeout(900)
    priv = page.evaluate("() => window.__jeju.privacy()")
    check("PIN 켜짐", priv["pinOn"] is True, str(priv["pinOn"]))
    check("SHA-256 해시로만 저장", priv["stored"] and priv["stored"]["isSha256"] is True and priv["stored"]["plain"] is False,
          str(priv["stored"]))
    raw = local(page, "jeju.mind.pin.v1") or ""
    check("저장값에 평문 1234 없음", "1234" not in raw, raw[:80])
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.evaluate("() => window.__jeju.lockNow()")
    page.wait_for_timeout(500)
    check("잠금 상태", page.evaluate("() => window.__jeju.privacy().locked") is True)
    led = page.inner_text("#counselStripMount") if page.locator("#counselStripMount").count() else ""
    check("상담실 요약 가림", "잠김" in led and "학기말" not in led, led[:120])
    log = page.inner_text("#logStream")
    check("상담 회의록 가림", "잠겨 있습니다" in log and "학기말" not in log, log[:80])
    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(500)
    body = page.inner_text("#mindModalBody")
    check("장부도 잠금 화면", "마음기록이 잠겨 있습니다" in body and "부부 대화" not in body, body[:80])
    page.fill("#inMindUnlockPin", "9999")
    page.click("#btnMindUnlock")
    page.wait_for_timeout(700)
    check("틀린 PIN 거부", page.evaluate("() => window.__jeju.privacy().locked") is True)
    page.fill("#inMindUnlockPin", "1234")
    page.click("#btnMindUnlock")
    page.wait_for_timeout(900)
    check("맞는 PIN 으로 해제", page.evaluate("() => window.__jeju.privacy().locked") is False)
    body = page.inner_text("#mindModalBody")
    check("해제 뒤 장부 내용 보임", "부부 대화가 어긋난 밤" in body, body[:80])
    check("🔒 즉시 잠금 버튼 보임", page.locator("#btnMindLockNow").is_visible())
    page.screenshot(path=str(OUT / "pc-mind-locked.png"))
    print("\n[7-1] 현재 PIN 없이는 변경·해제가 안 됨", flush=True)
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    before_hash = page.evaluate("() => JSON.parse(localStorage.getItem('jeju.mind.pin.v1')).hash")
    page.fill("#inPinCur", "0000")
    page.fill("#inPin1", "5678")
    page.fill("#inPin2", "5678")
    page.click("#btnPinSet")
    page.wait_for_timeout(900)
    after_hash = page.evaluate("() => JSON.parse(localStorage.getItem('jeju.mind.pin.v1')).hash")
    check("틀린 현재 PIN으로 변경 거부", before_hash == after_hash, after_hash[:12])
    page.fill("#inPinCur", "0000")
    page.click("#btnPinClear")
    page.wait_for_timeout(800)
    check("틀린 현재 PIN으로 해제 거부", page.evaluate("() => window.__jeju.privacy().pinOn") is True)
    page.fill("#inPinCur", "1234")
    page.click("#btnPinClear")
    page.wait_for_timeout(900)
    check("맞는 현재 PIN으로 해제", page.evaluate("() => window.__jeju.privacy().pinOn") is False)
    page.fill("#inPin1", "1234")
    page.fill("#inPin2", "1234")
    page.click("#btnPinSet")
    page.wait_for_timeout(900)
    check("PIN 다시 설정", page.evaluate("() => window.__jeju.privacy().pinOn") is True)
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(500)
    page.evaluate("() => window.__jeju.lockNow()")
    page.wait_for_timeout(400)
    page.screenshot(path=str(OUT / "pc-mind-lock-screen.png"))
    print("\n[7-2] 다시 열어도 잠김 · 해시만 남음", flush=True)
    page.reload(wait_until="load")
    page.wait_for_timeout(1600)
    check("새로 열면 잠긴 상태", page.evaluate("() => window.__jeju.privacy().locked") is True)
    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(600)
    check("새로 열면 장부도 잠금 화면", "마음기록이 잠겨 있습니다" in page.inner_text("#mindModalBody"))
    page.evaluate("() => window.__jeju.unlock('1234')")
    page.wait_for_timeout(800)

    print("\n[8] 공용 PC 정리", flush=True)
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    page.click("#btnWipeLocal")
    page.wait_for_timeout(1200)
    check("마음기록 시트 주소 삭제", local(page, "jeju.mindsheet.url.v1") is None, str(local(page, "jeju.mindsheet.url.v1")))
    check("경우의 수 시트 주소 삭제", local(page, "jeju.sheet.url.v1") is None)
    check("PIN 삭제", local(page, "jeju.mind.pin.v1") is None)
    check("PIN 상태 꺼짐", page.evaluate("() => window.__jeju.privacy().pinOn") is False)
    check("마음기록 사본 삭제", len([a for a in agendas(page) if a["mode"] == "counsel"]) == 0,
          str(len([a for a in agendas(page) if a["mode"] == "counsel"])))
    check("다른 안건은 유지", len(agendas(page)) > 0)

    print("\n[9] 잘못된 주소여도 앱은 동작", flush=True)
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(300)
    page.fill("#msUrl", BAD)
    page.click("#msSave")
    page.wait_for_timeout(3000)
    st = msheet(page)
    check("오류 상태 표시", st["status"] == "error", st["status"] + " " + str(st["err"]))
    check("배지 오류", page.inner_text("#msBadge") == "오류", page.inner_text("#msBadge"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    page.evaluate("() => window.__jeju.openMind('ledger')")
    page.wait_for_timeout(500)
    check("장부는 그대로 열림", "마음기록" in page.inner_text("#mindModalBody"))
    check("PIN 없으면 'PIN 켜기' 단추", "PIN 켜기" in page.inner_text("#btnMindLockNow"), page.inner_text("#btnMindLockNow"))
    page.screenshot(path=str(OUT / "pc-settings-mind-error.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    ctx.close()

    print("\n[10] 모바일 390px", flush=True)
    mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                               is_mobile=True, has_touch=True, device_scale_factor=2)
    mctx.route("https://script.google.com/**", route_exec)
    mpage = mctx.new_page()
    wire(mpage, "m")
    mpage.goto(BASE + "#ms=" + b64url(EXEC), wait_until="load")
    mpage.wait_for_timeout(1200)
    wait_pulled(mpage)
    mpage.evaluate("() => window.__jeju.openSettings()")
    mpage.wait_for_timeout(700)
    mpage.locator("#mindSheetSection").scroll_into_view_if_needed()
    mpage.wait_for_timeout(300)
    check("마음기록 시트 섹션 보임", mpage.locator("#mindSheetSection").is_visible())
    mpage.locator("#mindPrivacySection").scroll_into_view_if_needed()
    mpage.wait_for_timeout(300)
    ov = mpage.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    check("설정 가로 넘침 없음", ov["sw"] <= ov["iw"] + 1, str(ov))
    mpage.screenshot(path=str(OUT / "mobile-390-settings-mind.png"))
    mpage.keyboard.press("Escape")
    mpage.wait_for_timeout(300)
    mpage.evaluate("() => window.__jeju.openMind('ledger')")
    mpage.wait_for_timeout(700)
    ov2 = mpage.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    check("장부 가로 넘침 없음", ov2["sw"] <= ov2["iw"] + 1, str(ov2))
    ov3 = mpage.evaluate("() => ({ sw: document.querySelector('.space-bar').scrollWidth, iw: document.querySelector('.space-bar').clientWidth })")
    check("6개 공간 탭 한 줄", ov3["sw"] <= ov3["iw"] + 1, str(ov3))
    mpage.screenshot(path=str(OUT / "mobile-390-mind-ledger.png"))
    mctx.close()

    print("\n[11] #s= 와 #ms= 를 함께 열어도 파라미터만 지움", flush=True)
    hctx = browser.new_context(viewport={"width": 1200, "height": 860}, locale="ko-KR")
    hctx.route("https://script.google.com/**", route_exec)
    hp = hctx.new_page()
    wire(hp, "hash")
    hp.goto(BASE + "#s=" + b64url(BAD) + "&ms=" + b64url(EXEC), wait_until="load")
    hp.wait_for_timeout(2200)
    hst = hp.evaluate("() => window.__jeju.mindSheet()")
    check("두 주소를 함께 읽음", hst["url"] == EXEC and hst["status"] == "on", hst["status"] + " " + str(hst["err"]))
    tail = hp.evaluate("() => location.href").split("index.html")[-1]
    check("주소창에서 두 해시 모두 제거", tail.strip() == "", tail)
    hctx.close()

    print("\n[12] 콘솔 오류", flush=True)
    noise = [e for e in errors if ("Unexpected token '<'" in e or "Script error." in e)]
    real = [e for e in errors if e not in noise]
    check("콘솔/페이지 오류 0건", len(real) == 0, " | ".join(real[:4]))
    browser.close()

srv.shutdown()

summary = {
    "checked": len(report),
    "ok": sum(1 for v in report.values() if v == "ok"),
    "fail": len(failures),
    "report": report,
    "failures": failures,
    "sheet_rows": len(STATE["rows"]),
    "requests": len(STATE["log"]),
}
(OUT / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n결과: %d/%d 통과 · %s" % (summary["ok"], summary["checked"], str(OUT / "report.json")), flush=True)
if failures:
    for f in failures:
        print("  FAIL " + f, flush=True)
    raise SystemExit(1)
print("전 항목 PASS", flush=True)

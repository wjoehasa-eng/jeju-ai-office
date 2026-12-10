"""
제주 AI 비서실 — 경우의 수 시트 연동 검증 (Playwright + 모의 /exec)
================================================================================
로컬에 앱을 띄우고, Apps Script 웹 앱(`…/exec`) 요청은 Playwright 라우팅으로
**모의 시트**가 대신 응답합니다. 모의 시트는 decision-log `Code.gs` 1.0.0 의 응답 모양을
그대로 흉내 냅니다(JSONP GET `load`/`ping`/`saveRecord`, text/plain POST, 제목 없는 기록 거부).

확인 항목
  1) `#s=<base64url /exec>` 로 열면 주소가 자동 저장되고 시트에 연결됨
  2) 시트 `고민기록` 의 줄이 결정 장부로 흡수됨(영역·단계·선택지·태그·최종 선택)
  3) 「지금 불러오기」를 여러 번 눌러도 같은 id 는 중복되지 않음
  4) 결정 카드를 저장하면 시트에 saveRecord 로 올라감(앱 → 시트)
  5) 시트의 줄을 고치고 「지금 불러오기」 → 앱 카드가 따라 갱신됨(시트 → 앱)
  6) 연결 주소가 잘못돼도 앱은 그대로 동작(오류 배지 + 안내, 장부 유지)
  7) 모바일 390px: 설정의 시트 연동 UI 가 넘침 없이 보임
  8) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=... python3 test/sheet.py
결과·스크린샷: verification/2026-12-10-sheet/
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
OUT = pathlib.Path(os.environ.get("JEJU_SHEET_OUT") or (ROOT / "verification" / "2026-12-10-sheet"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_SHEET_PORT", "8799"))

EXEC = "https://script.google.com/macros/s/TEST_MOCK_EXEC/exec"
BAD = "https://script.google.com/macros/s/TEST_BAD_EXEC/exec"

# ---------------------------------------------------------------- 모의 시트
SEED = [
    {
        "id": "dl_seed_1",
        "createdAt": "2026-12-05T00:00:00.000Z",
        "updatedAt": "2026-12-05T09:12:00.000Z",
        "category": "학교",
        "title": "학년부장 업무분장을 맡을지",
        "situation": "2027학년도 학년부장 제안을 받았다. 수업 준비와 겹치면 부담이 크다.",
        "options": [
            {"name": "A안 — 맡는다", "pros": "학교 흐름을 볼 수 있다", "cons": "야근이 늘 수 있다",
             "condition": "업무 경감이 확보될 때", "recommended": True},
            {"name": "B안 — 사양한다", "pros": "수업에 집중", "cons": "기회를 놓친다",
             "condition": "", "recommended": False},
        ],
        "chosenOption": "",
        "reason": "",
        "outcome": "",
        "outcomeDate": "",
        "tags": "학년부장, 업무분장",
        "status": "고민 중",
    },
    {
        "id": "dl_seed_2",
        "createdAt": "2026-11-28T00:00:00.000Z",
        "updatedAt": "2026-12-01T12:00:00.000Z",
        "category": "육아",
        "title": "둘째 어린이집 옮길까",
        "situation": "등원 시간이 길어 아침이 늘 급하다.",
        "options": [
            {"name": "A안 — 옮긴다", "pros": "통원이 짧다", "cons": "적응 기간이 필요하다",
             "condition": "자리가 날 때", "recommended": False},
        ],
        "chosenOption": "A안 — 옮긴다",
        "reason": "아침 시간이 20분 줄어든다",
        "outcome": "",
        "outcomeDate": "",
        "tags": "",
        "status": "결정 완료",
    },
    {
        "id": "dl_seed_3",
        "createdAt": "2026-12-08T00:00:00.000Z",
        "updatedAt": "2026-12-08T10:00:00.000Z",
        "category": "돈",
        "title": "중고 SUV 살까",
        "situation": "",
        "optionsJson": "[{\"name\":\"A안 — 산다\",\"pros\":\"\",\"cons\":\"\",\"condition\":\"\",\"recommended\":true}]",
        "chosenOption": "",
        "reason": "",
        "outcome": "",
        "outcomeDate": "",
        "tags": "차",
        "status": "고민 중",
    },
]

STATE = {"rows": [dict(r) for r in SEED], "log": [], "fail_load": False}


def mock_payload(action, req):
    """Code.gs 1.0.0 과 같은 모양의 응답."""
    STATE["log"].append({"action": action, "req": req})
    if action in ("ping", "status"):
        return {"ok": True, "version": "1.0.0", "now": "2026-12-10T02:00:00.000Z",
                "sheet": "[비공개] 경우의 수 (모의)", "timezone": "Asia/Seoul"}
    if action == "load":
        if STATE["fail_load"]:
            return {"ok": False, "error": "불러오지 못했습니다(모의 오류)."}
        return {"ok": True, "version": "1.0.0", "records": STATE["rows"]}
    if action in ("saveRecord", "addRecord"):
        rec = req.get("record") or req
        title = str(rec.get("title") or "").strip()
        if not title:
            return {"ok": False, "error": "제목(title)이 없습니다."}
        rid = str(rec.get("id") or "").strip() or "dl_mock_%d" % (len(STATE["rows"]) + 1)
        row = {
            "id": rid,
            "createdAt": rec.get("createdAt") or "2026-12-10T00:00:00.000Z",
            "updatedAt": "2026-12-10T02:30:00.000Z",
            "category": rec.get("category") or "기타",
            "title": title,
            "situation": rec.get("situation") or "",
            "options": rec.get("options") or [],
            "chosenOption": rec.get("chosenOption") or "",
            "reason": rec.get("reason") or "",
            "outcome": rec.get("outcome") or "",
            "outcomeDate": rec.get("outcomeDate") or "",
            "tags": rec.get("tags") or "",
            "status": rec.get("status") or "고민 중",
        }
        for i, old in enumerate(STATE["rows"]):
            if old["id"] == rid:
                STATE["rows"][i] = row
                return {"ok": True, "id": rid, "updated": True}
        STATE["rows"].append(row)
        return {"ok": True, "id": rid, "updated": False}
    return {"ok": False, "error": "알 수 없는 요청: " + action}


def route_exec(route):
    url = route.request.url
    u = urllib.parse.urlparse(url)
    if "TEST_BAD_EXEC" in u.path:
        route.fulfill(status=200, content_type="text/html; charset=utf-8",
                      body="<html><body>not a web app</body></html>")
        return
    q = urllib.parse.parse_qs(u.query)
    req, cb = {}, ""
    if "d" in q:
        try:
            req = json.loads(q["d"][0])
        except Exception:
            req = {}
    for k, v in q.items():
        if k not in ("d", "callback", "action") and k not in req:
            req[k] = v[0]
    cb = q.get("callback", [""])[0]
    post = route.request.post_data
    if post:
        try:
            body = json.loads(post)
        except Exception:
            body = {}
        req = body
        cb = body.get("callback", "")
    action = (req.get("action") if post else q.get("action", ["ping"])[0]) or "ping"
    payload = mock_payload(action, req)
    text = json.dumps(payload, ensure_ascii=False)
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


def sheet(page):
    return page.evaluate("() => window.__jeju.sheet()")


def agendas(page):
    return page.evaluate("() => window.__jeju.agendas()")


def by_id(page, aid):
    for a in agendas(page):
        if a["id"] == aid:
            return a
    return None


def wait_pulled(page, timeout=20000):
    page.wait_for_function("() => window.__jeju.sheet().pulled === true", timeout=timeout)


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append("[%s.console] %s" % (tag, m.text))

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append("[%s.pageerror] %s" % (tag, e)))


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])

    # ============================================================ 데스크톱
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
    ctx.route("https://script.google.com/**", route_exec)
    page = ctx.new_page()
    wire(page, "pc")

    print("\n[1] #s= 자동 연결", flush=True)
    page.goto(BASE + "#s=" + b64url(EXEC), wait_until="load")
    page.wait_for_timeout(1200)
    wait_pulled(page)
    st = sheet(page)
    check("시트 주소 자동 저장", st["url"] == EXEC, str(st["url"]))
    check("연결 상태 on", st["status"] == "on", st["status"] + " " + str(st["err"]))
    check("동기화 기준 저장", st["metaKeys"] >= len(SEED), str(st["metaKeys"]))

    print("\n[2] 시트 → 장부 흡수", flush=True)
    a1, a2 = by_id(page, "dl_seed_1"), by_id(page, "dl_seed_2")
    check("시드1이 장부에 있음", bool(a1), "없음")
    check("시드2가 장부에 있음", bool(a2), "없음")
    if a1:
        check("시드1 영역·단계", a1["category"] == "학교" and a1["stage"] == "thinking",
              "%s/%s" % (a1["category"], a1["stage"]))
        check("시드1 선택지 2개", a1["optionCount"] == 2, str(a1["optionCount"]))
        check("시드1 태그", a1["tags"] == "학년부장, 업무분장", a1["tags"])
        check("시드1 장부 모드", a1["mode"] == "decision", a1["mode"])
    if a2:
        check("시드2 단계 결정 완료", a2["stage"] == "decided", a2["stage"])
        check("시드2 최종 선택", a2["chosen"] == "A안 — 옮긴다", a2["chosen"])
    a3 = by_id(page, "dl_seed_3")
    check("optionsJson 만 있는 줄도 선택지로 풀림", bool(a3) and a3["optionCount"] == 1,
          str(a3 and a3["optionCount"]))

    page.evaluate("() => window.__jeju.openLedger('ledger')")
    page.wait_for_timeout(500)
    body = page.inner_text("#decModalBody")
    check("전체 장부에 시드 제목 표시",
          "학년부장 업무분장을 맡을지" in body and "둘째 어린이집 옮길까" in body, body[:120])
    pushes = [x for x in STATE["log"] if x["action"] == "saveRecord"]
    check("예시 카드는 시트로 올리지 않음", len(pushes) == 0, str([x["req"].get("record", {}).get("id") for x in pushes]))
    page.screenshot(path=str(OUT / "pc-ledger-with-sheet.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)

    print("\n[3] 중복 방지(여러 번 불러오기)", flush=True)
    before = len(agendas(page))
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    for _ in range(2):
        page.click("#sheetPull")
        page.wait_for_timeout(1600)
    after = len(agendas(page))
    check("장부 건수 그대로", before == after, "%d → %d" % (before, after))
    check("같은 제목 중복 없음", len([a for a in agendas(page) if a["title"] == "둘째 어린이집 옮길까"]) == 1)
    page.screenshot(path=str(OUT / "pc-settings-sheet.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)

    print("\n[4] 앱 → 시트 (카드 저장)", flush=True)
    n_before = len(STATE["log"])
    page.evaluate("() => window.__jeju.openLedger('ledger')")
    page.wait_for_timeout(400)
    page.click('[data-open-dec-ag="dl_seed_1"]')
    page.wait_for_timeout(600)
    page.click('#dcStageSeg [data-dc-stage="decided"]')
    page.wait_for_timeout(200)
    page.click("#btnDcSave")
    page.wait_for_timeout(2600)
    saves = [x for x in STATE["log"][n_before:]
             if x["action"] == "saveRecord" and (x["req"].get("record") or {}).get("id") == "dl_seed_1"]
    check("시트로 saveRecord 전송", bool(saves), str([x["action"] for x in STATE["log"][n_before:]]))
    if saves:
        rec = saves[-1]["req"]["record"]
        check("보낸 기록의 상태", rec.get("status") == "결정 완료", str(rec.get("status")))
        check("보낸 기록의 선택지", len(rec.get("options") or []) == 2, str(len(rec.get("options") or [])))
        check("보낸 기록 제목", rec.get("title") == "학년부장 업무분장을 맡을지", str(rec.get("title")))
        check("시트 행도 결정 완료",
              any(r["id"] == "dl_seed_1" and r["status"] == "결정 완료" for r in STATE["rows"]))

    print("\n[5] 시트 → 앱 (시트에서 고친 뒤 불러오기)", flush=True)
    for r in STATE["rows"]:
        if r["id"] == "dl_seed_1":
            r["title"] = "학년부장 업무분장 — 시트에서 고친 제목"
            r["reason"] = "시트에서 적은 이유"
            r["updatedAt"] = "2026-12-10T04:00:00.000Z"
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    page.click("#sheetPull")
    page.wait_for_timeout(2400)
    a1 = by_id(page, "dl_seed_1")
    check("앱 카드 제목 갱신", bool(a1) and a1["title"] == "학년부장 업무분장 — 시트에서 고친 제목",
          str(a1 and a1["title"]))
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    reason = page.evaluate("() => { const s = JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2'));"
                           " const a = s.agendas.find(x => x.id === 'dl_seed_1');"
                           " return a && a.decision ? a.decision.reason : ''; }")
    check("앱 카드 이유 갱신", reason == "시트에서 적은 이유", str(reason))

    print("\n[6] 잘못된 주소여도 앱은 동작", flush=True)
    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(400)
    page.fill("#sheetUrl", BAD)
    page.click("#sheetSave")
    page.wait_for_timeout(3000)
    st = sheet(page)
    check("오류 상태 표시", st["status"] == "error", st["status"] + " " + str(st["err"]))
    badge = page.inner_text("#sheetBadge")
    check("배지 오류", badge == "오류", badge)
    check("안내 문구 있음", len(page.inner_text("#sheetInfo")) > 10)
    page.screenshot(path=str(OUT / "pc-settings-sheet-error.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.evaluate("() => window.__jeju.openLedger('ledger')")
    page.wait_for_timeout(400)
    check("장부는 그대로 열림", "학년부장 업무분장" in page.inner_text("#decModalBody"))
    check("장부 기록 유지", len(agendas(page)) >= before)
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)

    page.evaluate("() => window.__jeju.openSettings()")
    page.wait_for_timeout(300)
    page.fill("#sheetUrl", EXEC)
    page.click("#sheetSave")
    page.wait_for_timeout(2400)
    st = sheet(page)
    check("정상 주소로 복구", st["status"] == "on", st["status"] + " " + str(st["err"]))
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    ctx.close()

    print("\n[7] 모바일 390px", flush=True)
    mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                               is_mobile=True, has_touch=True, device_scale_factor=2)
    mctx.route("https://script.google.com/**", route_exec)
    mpage = mctx.new_page()
    wire(mpage, "m")
    mpage.goto(BASE + "#s=" + b64url(EXEC), wait_until="load")
    mpage.wait_for_timeout(1200)
    wait_pulled(mpage)
    mpage.evaluate("() => window.__jeju.openSettings()")
    mpage.wait_for_timeout(700)
    mpage.locator("#sheetSection").scroll_into_view_if_needed()
    mpage.wait_for_timeout(300)
    check("시트 섹션 보임", mpage.locator("#sheetSection").is_visible())
    ov = mpage.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    check("가로 넘침 없음", ov["sw"] <= ov["iw"] + 1, str(ov))
    mpage.screenshot(path=str(OUT / "mobile-390-settings-sheet.png"))
    mpage.keyboard.press("Escape")
    mpage.wait_for_timeout(300)
    mpage.evaluate("() => window.__jeju.openLedger('ledger')")
    mpage.wait_for_timeout(600)
    ov2 = mpage.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    check("장부 모달 가로 넘침 없음", ov2["sw"] <= ov2["iw"] + 1, str(ov2))
    mpage.screenshot(path=str(OUT / "mobile-390-ledger-sheet.png"))
    mctx.close()

    print("\n[8] 콘솔 오류", flush=True)
    # 일부러 넣은 잘못된 주소(/broken)가 HTML 을 돌려줄 때 브라우저가 남기는 구문 오류는
    # 앱이 막을 수 없는 잡음이라 따로 세고, 나머지가 0건인지 봅니다.
    noise = [e for e in errors if ("Unexpected token '<'" in e or "Script error." in e)]
    real = [e for e in errors if e not in noise]
    check("콘솔/페이지 오류 0건", len(real) == 0, " | ".join(real[:4]))
    print("    (잘못된 주소 응답에 따른 브라우저 구문 오류 %d건은 제외)" % len(noise), flush=True)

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

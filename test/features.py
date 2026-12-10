"""
제주 AI 비서실 — 안건 조회 · 진행 배지 · 피클 시트 브릿지 검증 (Playwright)
================================================================================
로컬에서 앱을 띄우고, 구글 Apps Script 웹앱을 흉내내는 목 서버(/mock-sheet)와
함께 아래 흐름을 실제로 눌러 확인합니다.

  1) 안건 서랍 카드 클릭 → 처음 '새 안건 열기' 때 입력한 내용(제목·모드·참석자·역할·
     배경)이 모달에 그대로 뜨고, 수정 저장이 반영되는지
  2) '이 안건 회의실로 열기'로 안건 전환(헤더 제목·활성 안건 변경)
  3) 회의록이 비어 있고 안건 배경이 있을 때 [안건 배경 내용으로 바로 회의 시작] 원탭 버튼
  4) AI 답변 생성 중 진행 상태 배지(⏳ … (1/2)) 노출
  5) 피클 시트 브릿지
     · 설정에 웹앱 URL 저장 → 연결 테스트
     · 피클(모봉)에게 지시 → 복붙 창 대신 시트에 enqueue(pending) 전송
     · 진행 배지 '피클 응답 대기 중 (모봉)'
     · 시트에 답이 채워지면 '지금 새로고침'과 5초 자동 확인 양쪽으로 회의록에 합쳐지고
       시트 행은 ack(ingested)로 마감
  6) 모바일(390px) 가로 넘침 없음 · 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=... python3 test/features.py
결과:  verification/2026-12-10-bridge/report.json + 화면 캡처
"""
import json
import os
import pathlib
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_FEAT_OUT") or (ROOT / "verification" / "2026-12-10-bridge"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_FEAT_PORT", "8799"))
BASE = f"http://127.0.0.1:{PORT}/index.html"
MOCK = f"http://127.0.0.1:{PORT}/mock-sheet"

errors, failures, report = [], [], {}
SHEET = {"rows": []}
LOCK = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    """레포 루트를 정적으로 서빙 + /mock-sheet 는 Apps Script doGet/doPost 흉내."""

    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path.startswith("/mock-sheet"):
            q = parse_qs(u.query)
            with LOCK:
                rows = [dict(r) for r in SHEET["rows"]]
            if q.get("id"):
                rows = [r for r in rows if r["id"] == q["id"][0]]
            if q.get("agenda_id"):
                rows = [r for r in rows if r["agenda_id"] == q["agenda_id"][0]]
            if q.get("status"):
                rows = [r for r in rows if r["status"].lower() == q["status"][0].lower()]
            self._json({"ok": True, "count": len(rows), "rows": rows})
            return
        super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        if not u.path.startswith("/mock-sheet"):
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            self._json({"ok": False, "error": "bad json"})
            return
        action = str(body.get("action", "")).lower()
        with LOCK:
            if action == "enqueue":
                row = {
                    "id": body.get("id", ""), "created_at": body.get("created_at", ""),
                    "agenda_id": body.get("agenda_id", ""), "agenda_title": body.get("agenda_title", ""),
                    "mode": body.get("mode", "meeting"), "target_id": body.get("target_id", ""),
                    "target_name": body.get("target_name", ""), "directive": body.get("directive", ""),
                    "prompt": body.get("prompt", ""), "status": "pending", "reply": "", "replied_at": "",
                }
                SHEET["rows"] = [r for r in SHEET["rows"] if r["id"] != row["id"]] + [row]
                out = {"ok": True, "id": row["id"], "row": len(SHEET["rows"]) + 1}
            elif action in ("reply", "answer"):
                found = None
                for r in SHEET["rows"]:
                    if r["id"] == body.get("id"):
                        r["reply"] = body.get("reply", "")
                        r["status"] = body.get("status", "done")
                        r["replied_at"] = body.get("replied_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        found = r
                out = {"ok": True, "row": found} if found else {"ok": False, "error": "row not found"}
            elif action in ("ack", "ingest"):
                found = None
                for r in SHEET["rows"]:
                    if r["id"] == body.get("id"):
                        r["status"] = body.get("status", "ingested")
                        found = r
                out = {"ok": True, "row": found} if found else {"ok": False, "error": "row not found"}
            else:
                out = {"ok": True, "now": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self._json(out)


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=str(ROOT)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        # 같은 폴더의 bg-day/sunset/night.(png|jpg) 자동 탐색 404 는 기존 동작
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(f"[{tag}.console] {txt}")

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))
    page.on("crash", lambda: errors.append(f"[{tag}.crash]"))


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": extra}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


def snap(page):
    return page.evaluate("window.__jeju.snapshot()")


def main():
    srv = start_server()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")
        page.goto(BASE)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
        page.wait_for_timeout(400)

        # ---------------------------------------------------------------- 1) 안건 조회
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open .ag-item")
        drawer_shot = OUT / "drawer-cards.png"
        page.screenshot(path=str(drawer_shot))
        header_before = page.inner_text("#hdrTitle")
        page.click("#agStatusTabs [data-st='archived']")
        page.wait_for_timeout(200)
        page.click("#drawerAgenda .ag-item:has-text('가민 워치')")
        page.wait_for_selector("#modalAgendaView.open")
        page.wait_for_timeout(250)
        title_val = page.input_value("#inAgViewTitle")
        ctx_val = page.input_value("#inAgViewCtx")
        checked = page.eval_on_selector_all("#agViewMemGrid input:checked", "els => els.map(e => e.value)")
        mission_vals = page.eval_on_selector_all("[data-agv-mis]", "els => els.map(e => e.value)")
        check("agenda_view.opens_with_saved_content",
              title_val == "가민 워치 운동 루틴 정리" and "주 3회" in ctx_val and checked == ["kkum", "gpt"],
              f"title={title_val!r} attendees={checked}")
        check("agenda_view.missions_restored", any("부담 없는 아침" in v for v in mission_vals), f"{mission_vals}")
        check("agenda_view.card_switches_current",
              page.inner_text("#hdrTitle") == "가민 워치 운동 루틴 정리", page.inner_text("#hdrTitle"))
        page.screenshot(path=str(OUT / "agenda-view-modal.png"))

        # 수정 저장 (모달만 닫히고, 방금 고른 안건이 계속 지금 안건)
        page.fill("#inAgViewCtx", "주 3회 30분 유산소 + 주 2회 근력 — 아침 7시로 확정.")
        page.click("#btnSaveAgendaView")
        page.wait_for_timeout(300)
        saved_ctx = page.evaluate(
            "JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2')).agendas.find(a => a.id === 'ag-garmin').context")
        check("agenda_view.save_persists", "아침 7시로 확정" in saved_ctx, saved_ctx)
        check("agenda_view.save_keeps_active", page.inner_text("#hdrTitle") == "가민 워치 운동 루틴 정리",
              page.inner_text("#hdrTitle"))

        # 다시 열어 '이 안건 회의실로 열기' → 안건 전환
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open .ag-item")
        page.click("#agStatusTabs [data-st='archived']")
        page.wait_for_timeout(200)
        page.click("#drawerAgenda .ag-item:has-text('가민 워치')")
        page.wait_for_selector("#modalAgendaView.open")
        page.click("#btnOpenAgendaRoom")
        page.wait_for_timeout(500)
        check("agenda_view.open_room_switches",
              page.inner_text("#hdrTitle") == "가민 워치 운동 루틴 정리", page.inner_text("#hdrTitle"))
        check("agenda_view.open_room_restores_messages",
              page.locator("#logStream .msg-item").count() >= 1,
              str(page.locator("#logStream .msg-item").count()))

        # ------------------------------------------------- 2) 배경만 있고 회의록 없음
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open")
        page.click("#btnOpenNewAgenda")
        page.wait_for_selector("#modalNewAgenda.open")
        page.fill("#inNewAgTitle", "겨울 방학 제주 실내 코스")
        page.fill("#inNewAgCtx", "비 오는 날 아이 둘과 반나절 보낼 실내 코스. 점심 포함.")
        page.click("[data-quick-pick='external']")
        page.click("#btnCreateAgenda")
        page.wait_for_timeout(400)
        check("context_button.visible",
              page.locator("[data-start-ctx]").count() == 1)
        page.screenshot(path=str(OUT / "empty-log-context-button.png"))

        page.click("[data-start-ctx]")
        page.wait_for_timeout(700)
        mid = snap(page)
        check("progress.badge_during_api", "답변 생성 중" in (mid.get("progress") or ""), str(mid.get("progress")))
        page.wait_for_function("window.__jeju.snapshot().busy === false", timeout=30000)
        page.wait_for_timeout(300)
        msgs = page.eval_on_selector_all("#logStream .msg-item .msg-name", "els => els.map(e => e.textContent)")
        check("context_button.starts_meeting", len(msgs) >= 3, f"messages={msgs}")
        check("progress.clears_after_done", (snap(page).get("progress") or "") == "", str(snap(page)))

        # ------------------------------------------------------- 3) 피클 시트 브릿지
        # 현재 안건(외부 AI만 소집)에 피클 모봉을 참석자로 추가
        page.click("#btnOpenMembers")
        page.wait_for_selector("#drawerMembers.open")
        page.click("#drawerMembers [data-tog-att='mobong']")
        page.wait_for_timeout(200)
        page.click("#drawerMembers .sheet-head [data-close]")
        page.wait_for_timeout(250)

        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        check("settings.sheet_section_visible", page.locator("#pickleSheetSection").is_visible())
        page.fill("#inSheetUrl", MOCK)
        page.click("#btnSaveSheet")
        page.wait_for_timeout(200)
        check("settings.sheet_badge_connected", page.inner_text("#pickleSheetBadge") == "연결됨",
              page.inner_text("#pickleSheetBadge"))
        page.click("#btnSheetTest")
        page.wait_for_function("document.getElementById('pickleSheetInfo').textContent.includes('연결 성공')", timeout=5000)
        page.screenshot(path=str(OUT / "settings-sheet-bridge.png"))
        page.click("#modalSettings [data-close]")
        page.wait_for_timeout(250)

        # 타깃을 피클(모봉)로 바꾸고 지시
        page.click("#btnTargetPill")
        page.click("#popTarget [data-set-t='mobong']")
        page.fill("#cmdInput", "겨울 방학 실내 코스 후보 2개만 추려줘")
        page.click("#btnSend")
        page.wait_for_timeout(700)
        with LOCK:
            rows = [dict(r) for r in SHEET["rows"]]
        check("bridge.enqueued_to_sheet", len(rows) == 1 and rows[0]["target_name"] == "모봉"
              and rows[0]["status"] == "pending", json.dumps(rows, ensure_ascii=False)[:220])
        check("bridge.prompt_has_agenda", bool(rows) and "겨울 방학 제주 실내 코스" in rows[0]["prompt"],
              (rows[0]["prompt"][:60] if rows else ""))
        check("bridge.no_paste_modal", not page.locator("#modalBridge.open").count())
        p2 = snap(page)
        badge_txt = page.inner_text("#progressMount")
        check("progress.pickle_waiting",
              "피클 응답 대기 중" in badge_txt and "모봉" in badge_txt and p2.get("pending") == 1,
              f"badge={badge_txt!r} pending={p2.get('pending')}")
        page.screenshot(path=str(OUT / "progress-pickle-waiting.png"))

        # 피클이 시트에 답을 씀 → [지금 새로고침]
        with LOCK:
            SHEET["rows"][0]["reply"] = "**실내 후보 2개** — ① 아르떼뮤지엄(2시간) ② 국립제주박물관(1시간 30분)."
            SHEET["rows"][0]["status"] = "done"
        page.click("#btnPollNow")
        page.wait_for_function("window.__jeju.snapshot().pending === 0", timeout=8000)
        page.wait_for_timeout(500)
        body = page.inner_text("#logStream")
        check("bridge.reply_merged_into_log", "아르떼뮤지엄" in body)
        check("bridge.reply_caption", "피클 시트 · 0원" in body)
        with LOCK:
            status_after = SHEET["rows"][0]["status"]
        check("bridge.ack_ingested", status_after == "ingested", status_after)
        page.screenshot(path=str(OUT / "bridge-reply-merged.png"))

        # 자동 5초 확인(버튼 없이) — 두 번째 요청
        page.click("#btnSend")
        page.wait_for_timeout(600)
        with LOCK:
            pending_rows = [r for r in SHEET["rows"] if r["status"] == "pending"]
        check("bridge.second_enqueue", len(pending_rows) == 1, str(len(pending_rows)))
        if pending_rows:
            with LOCK:
                pending_rows[0]["reply"] = "자동 확인으로 들어온 답변입니다."
                pending_rows[0]["status"] = "done"
        page.wait_for_function("window.__jeju.snapshot().pending === 0", timeout=12000)
        page.wait_for_timeout(400)
        check("bridge.autopoll_merges", "자동 확인으로 들어온 답변입니다." in page.inner_text("#logStream"))
        check("bridge.queue_empty_after_poll", snap(page).get("pending") == 0)

        # 시트 URL을 지우면 예전 복붙 창으로 폴백
        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inSheetUrl", "")
        page.click("#btnSaveSheet")
        page.wait_for_timeout(200)
        check("settings.sheet_off_badge", page.inner_text("#pickleSheetBadge") == "미연결", page.inner_text("#pickleSheetBadge"))
        page.click("#modalSettings [data-close]")
        page.wait_for_timeout(200)
        page.fill("#cmdInput", "복붙 창 확인")
        page.click("#btnSend")
        page.wait_for_selector("#modalBridge.open", timeout=5000)
        check("bridge.fallback_paste_modal", page.locator("#modalBridge.open").count() == 1)
        page.click("#modalBridge [data-close]")

        # ------------------------------------------------------------- 4) 모바일
        mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                                   service_workers="block", is_mobile=True, has_touch=True)
        mpage = mctx.new_page()
        wire(mpage, "mobile")
        mpage.goto(BASE)
        mpage.wait_for_timeout(700)
        overflow = mpage.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("mobile.no_horizontal_overflow", overflow <= 1, f"overflow={overflow}px")
        mpage.click("#btnOpenAgenda")
        mpage.wait_for_selector("#drawerAgenda.open .ag-item")
        mpage.click("#drawerAgenda .ag-item")
        mpage.wait_for_selector("#modalAgendaView.open")
        mpage.wait_for_timeout(250)
        mpage.screenshot(path=str(OUT / "mobile-agenda-view.png"))
        box = mpage.locator("#modalAgendaView .sheet-body").bounding_box()
        check("mobile.agenda_modal_fits", bool(box) and box["width"] <= 390, str(box and box["width"]))
        mctx.close()

        check("console.no_errors", not errors, " | ".join(errors[:4]))

        browser.close()
    srv.shutdown()

    report["_summary"] = {
        "checks": len([k for k in report if not k.startswith("_")]),
        "failed": len(failures),
        "failures": failures,
        "errors": errors,
        "out": str(OUT),
    }
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report["_summary"], ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

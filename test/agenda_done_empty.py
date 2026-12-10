"""
제주 AI 비서실 — 안건 완료(done) 뒤 첫 화면 비우기 검증 (Playwright)
================================================================================
사용자 증상: "내가 ai비서실 안건 완료로 보냈는데 여전히 이전 대화가 첫 화면으로 뜨네.
              안건 끝나고 완료라고 했으면 비어야 하는거 아냐?"

확인 항목
  1) 완료 버튼 클릭 직후 — 헤더 '안건 없음', 회의록 비움(빈 대기 화면), activeAgendaId ""
  2) 완료 직후 콜드 리로드 — 완료 안건이 첫 화면에 다시 뜨지 않고 빈 화면 유지
  3) 서랍 '완료' 탭에서 그 안건을 직접 누르면 열람되고, 새로고침하면 다시 빈 화면
  4) 빈 화면에서 '+ 새 안건 열기' 로 새 안건 생성·대화(지시 전송) 정상
  5) 진행 중 안건이 남아 있어도 완료한 안건 자리에 다른 안건을 자동으로 열지 않음
  6) 열람한 완료 안건을 [진행 재개] 로 되돌리면 다시 '지금 안건'으로 유지(새로고침 포함)
  7) 모바일 390px — 빈 첫 화면·서랍·버튼이 넘치지 않고 탭 영역 충분
  8) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=/workspace/.browserlibs/root/usr/lib/x86_64-linux-gnu python3 test/agenda_done_empty.py
결과:  verification/2026-12-10-agenda-done/report.json + 화면 캡처
"""
import json
import os
import pathlib
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_DONE_OUT") or (ROOT / "verification" / "2026-12-10-agenda-done"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_DONE_PORT", "8799"))
BASE = f"http://127.0.0.1:{PORT}/index.html"

srv = ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()

errors, failures, report = [], [], {}


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        # 오프라인 테스트라 폰트·CDN 404 는 앱 오류가 아닙니다.
        if "Failed to load resource: the server responded with a status of 404" in txt:
            return
        if "net::ERR_" in txt:
            return
        errors.append(f"[{tag}.console] {txt}")

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))
    page.on("crash", lambda: errors.append(f"[{tag}.crash]"))


def check(page, name, fn):
    try:
        fn()
        report[name] = "ok"
        print(f"  ok   {name}", flush=True)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{name}: {type(exc).__name__}: {str(exc)[:1200]}")
        report[name] = "FAIL"
        try:
            page.screenshot(path=str(OUT / f"fail-{name}.png"))
            report[f"fail_state_{name}"] = {
                "header": page.inner_text("#hdrTitle"),
                "log": page.inner_text("#logStream")[:400],
                "active": snap(page)["activeAgendaId"],
                "drawer": is_open(page, "#drawerAgenda"),
            }
        except Exception:
            pass
        print(f"  FAIL {name}: {type(exc).__name__}: {str(exc)[:400]}", flush=True)


def snap(page):
    return page.evaluate("() => window.__jeju.snapshot()")


def agendas(page):
    return page.evaluate("() => window.__jeju.agendas()")


def titles(page):
    return [a["title"] for a in agendas(page)]


def by_title(page, title):
    hit = [a for a in agendas(page) if a["title"] == title]
    return hit[0] if hit else None


def is_open(page, sel):
    return page.locator(sel).evaluate("el => el.classList.contains('open')")


def wait_open(page, sel, want=True, ms=2500):
    step = 50
    for _ in range(max(1, ms // step)):
        if is_open(page, sel) == want:
            page.wait_for_timeout(420)
            return True
        page.wait_for_timeout(step)
    raise AssertionError(f"{sel} open={is_open(page, sel)} (기대 {want})")


def open_drawer(page, tab=None):
    if not is_open(page, "#drawerAgenda"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.click("#btnOpenAgenda")
    wait_open(page, "#drawerAgenda")
    if tab:
        page.click(f'#agStatusTabs [data-st="{tab}"]')
        page.wait_for_timeout(250)


def close_overlays(page):
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)


def is_empty_desk(page):
    return page.locator("#logStream .empty-desk").count() == 1


def msg_count(page):
    return page.locator("#logStream .msg-item").count()


def new_agenda(page, title):
    close_overlays(page)
    if is_empty_desk(page):
        page.click("#logStream [data-empty-new]")
    else:
        open_drawer(page, "active")
        page.click("#btnOpenNewAgenda")
    wait_open(page, "#modalNewAgenda")
    page.fill("#inNewAgTitle", title)
    page.fill("#inNewAgCtx", "검증용 안건")
    page.click("#btnCreateAgenda")
    page.wait_for_timeout(900)
    close_overlays(page)
    assert title in titles(page), titles(page)


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="ko-KR", service_workers="block")
    page = ctx.new_page()
    wire(page, "pc")
    page.goto(BASE, wait_until="load")
    page.wait_for_timeout(1600)

    START_TITLE = page.inner_text("#hdrTitle").strip()
    report["start_header"] = START_TITLE
    report["start_agendas"] = titles(page)
    report["start_active"] = snap(page)["activeAgendaId"]

    def initial_has_agenda():
        assert START_TITLE and START_TITLE != "안건 없음", START_TITLE
        assert not is_empty_desk(page), "처음부터 빈 화면입니다"
        assert msg_count(page) > 0, "첫 안건에 회의록이 없습니다"
        page.screenshot(path=str(OUT / "00-before-agenda-open.png"))

    check(page, "initial_agenda_open", initial_has_agenda)

    def complete_clears_now():
        open_drawer(page, "active")
        assert START_TITLE in page.inner_text("#agFootMount"), page.inner_text("#agFootMount")
        page.screenshot(path=str(OUT / "01-before-complete-drawer.png"))
        page.click('#agFootMount [data-ag-st="archived"]')
        page.wait_for_timeout(700)
        s = snap(page)
        report["after_complete"] = {
            "header": page.inner_text("#hdrTitle"),
            "active": s["activeAgendaId"],
            "empty_desk": is_empty_desk(page),
            "msgs": msg_count(page),
        }
        assert s["activeAgendaId"] == "", s
        assert page.inner_text("#hdrTitle").strip() == "안건 없음", page.inner_text("#hdrTitle")
        assert is_empty_desk(page), page.inner_text("#logStream")[:200]
        assert msg_count(page) == 0, "완료했는데 이전 대화가 남아 있습니다"
        assert page.inner_text("#logStream").find(START_TITLE) < 0, "완료한 안건 제목이 첫 화면에 남아 있습니다"
        close_overlays(page)
        page.wait_for_timeout(200)
        page.screenshot(path=str(OUT / "02-after-complete-empty-desk.png"))

    check(page, "complete_clears_first_screen", complete_clears_now)

    def composer_locked():
        assert page.locator("#cmdInput").is_disabled(), "빈 화면인데 입력창이 살아 있습니다"
        assert page.locator("#btnSend").is_disabled(), "빈 화면인데 전송 버튼이 살아 있습니다"
        assert "안건을 열면" in page.get_attribute("#cmdInput", "placeholder"), page.get_attribute("#cmdInput", "placeholder")

    check(page, "empty_screen_locks_composer", composer_locked)

    def reload_stays_empty():
        page.reload(wait_until="load")
        page.wait_for_timeout(1800)
        s = snap(page)
        report["after_reload"] = {
            "header": page.inner_text("#hdrTitle"),
            "active": s["activeAgendaId"],
            "empty_desk": is_empty_desk(page),
            "msgs": msg_count(page),
        }
        assert s["activeAgendaId"] == "", s
        assert page.inner_text("#hdrTitle").strip() == "안건 없음", page.inner_text("#hdrTitle")
        assert is_empty_desk(page), page.inner_text("#logStream")[:200]
        assert msg_count(page) == 0, "새로고침 후 완료 안건의 이전 대화가 되살아났습니다"
        page.screenshot(path=str(OUT / "03-after-reload-empty.png"))

    check(page, "reload_keeps_empty_first_screen", reload_stays_empty)

    def archived_opens_from_drawer():
        open_drawer(page, "archived")
        rows = page.evaluate("""() => [...document.querySelectorAll('#agListMount .ag-row')].map(r => {
            const t = r.querySelector('.ag-item-t');
            return t ? t.textContent.trim() : '';
        })""")
        report["archived_rows"] = rows
        assert any(START_TITLE in r for r in rows), (rows, START_TITLE)
        page.locator("#agListMount .ag-row", has_text=START_TITLE).locator(".ag-item").click()
        page.wait_for_timeout(600)
        s = snap(page)
        done = by_title(page, START_TITLE)
        report["archived_open"] = {"header": page.inner_text("#hdrTitle"), "active": s["activeAgendaId"], "msgs": msg_count(page)}
        assert s["activeAgendaId"] == (done or {}).get("id"), s
        assert page.inner_text("#hdrTitle").strip() == START_TITLE, page.inner_text("#hdrTitle")
        assert msg_count(page) > 0, "완료 안건의 회의록이 보이지 않습니다"
        assert "진행 재개" in page.inner_text("#agFootMount"), page.inner_text("#agFootMount")
        close_overlays(page)
        page.wait_for_timeout(200)
        page.screenshot(path=str(OUT / "04-archived-opened-from-drawer.png"))

    check(page, "archived_opens_when_clicked", archived_opens_from_drawer)

    def reload_after_viewing_archived():
        page.reload(wait_until="load")
        page.wait_for_timeout(1800)
        s = snap(page)
        report["after_view_reload"] = {"header": page.inner_text("#hdrTitle"), "active": s["activeAgendaId"]}
        assert s["activeAgendaId"] == "", s
        assert is_empty_desk(page), page.inner_text("#logStream")[:200]
        page.screenshot(path=str(OUT / "05-reload-after-view-empty.png"))

    check(page, "reload_after_viewing_archived_is_empty", reload_after_viewing_archived)

    def new_agenda_and_chat():
        new_agenda(page, "완료 뒤 새 안건")
        assert page.inner_text("#hdrTitle").strip() == "완료 뒤 새 안건", page.inner_text("#hdrTitle")
        assert not page.locator("#cmdInput").is_disabled(), "새 안건인데 입력창이 잠겨 있습니다"
        assert page.locator("#logStream").inner_text().find("아직 회의록이 없습니다") >= 0
        page.fill("#cmdInput", "완료 뒤에도 회의가 되는지 확인")
        page.click("#btnSend")
        page.wait_for_timeout(2500)
        close_overlays(page)
        msgs = page.evaluate("""() => [...document.querySelectorAll('#logStream .msg-item')].map(x => x.className)""")
        report["new_agenda_msgs"] = msgs[:6]
        assert any("director" in c for c in msgs), "지시가 회의록에 남지 않았습니다"
        page.screenshot(path=str(OUT / "06-new-agenda-chat.png"))

    check(page, "new_agenda_and_chat_work", new_agenda_and_chat)

    def complete_with_other_live_left():
        # 진행 중 안건을 하나 더 남겨 두고, 지금 안건을 완료 → 다른 안건이 자동으로 열리지 않아야 합니다.
        new_agenda(page, "남겨 둘 진행 안건")
        open_drawer(page, "active")
        page.locator("#agListMount .ag-row", has_text="완료 뒤 새 안건").locator(".ag-item").click()
        page.wait_for_timeout(500)
        close_overlays(page)
        open_drawer(page, "active")
        page.click('#agFootMount [data-ag-st="archived"]')
        page.wait_for_timeout(700)
        s = snap(page)
        report["complete_with_other_live"] = {
            "header": page.inner_text("#hdrTitle"), "active": s["activeAgendaId"],
            "titles": titles(page),
        }
        assert s["activeAgendaId"] == "", s
        assert page.inner_text("#hdrTitle").strip() == "안건 없음", page.inner_text("#hdrTitle")
        close_overlays(page)
        page.wait_for_timeout(200)
        page.screenshot(path=str(OUT / "07-complete-with-other-live-empty.png"))

    check(page, "complete_does_not_auto_open_other", complete_with_other_live_left)

    def resume_archived_restores():
        open_drawer(page, "archived")
        page.locator("#agListMount .ag-row", has_text="완료 뒤 새 안건").locator(".ag-item").click()
        page.wait_for_timeout(550)
        assert page.inner_text("#hdrTitle").strip() == "완료 뒤 새 안건", page.inner_text("#hdrTitle")
        close_overlays(page)                     # 카드 클릭 → 조회 모달이 함께 뜨므로 닫고
        open_drawer(page, "archived")            # 다시 서랍을 열어 하단 상태 버튼을 누릅니다
        assert "진행 재개" in page.inner_text("#agFootMount"), page.inner_text("#agFootMount")
        page.click('#agFootMount [data-ag-st="active"]')
        page.wait_for_timeout(650)
        s = snap(page)
        assert s["activeAgendaId"], s
        assert page.inner_text("#hdrTitle").strip() == "완료 뒤 새 안건", page.inner_text("#hdrTitle")
        close_overlays(page)
        page.reload(wait_until="load")
        page.wait_for_timeout(1800)
        report["after_resume_reload_header"] = page.inner_text("#hdrTitle")
        assert page.inner_text("#hdrTitle").strip() == "완료 뒤 새 안건", page.inner_text("#hdrTitle")
        assert msg_count(page) > 0, "진행 재개한 안건의 대화가 새로고침 뒤 사라졌습니다"
        page.screenshot(path=str(OUT / "08-resumed-agenda-after-reload.png"))

    check(page, "resume_archived_keeps_open", resume_archived_restores)

    def empty_state_buttons_work():
        # 진행 재개한 '완료 뒤 새 안건'을 다시 완료해 빈 화면을 만듭니다.
        open_drawer(page, "active")
        if page.locator("#agListMount .ag-row", has_text="완료 뒤 새 안건").count():
            page.locator("#agListMount .ag-row", has_text="완료 뒤 새 안건").locator(".ag-item").click()
            page.wait_for_timeout(500)
            close_overlays(page)
            open_drawer(page, "active")
            page.click('#agFootMount [data-ag-st="archived"]')
            page.wait_for_timeout(650)
        close_overlays(page)
        page.wait_for_timeout(200)
        assert is_empty_desk(page)
        page.click("#logStream [data-empty-drawer]")
        wait_open(page, "#drawerAgenda")
        assert is_open(page, "#drawerAgenda")
        close_overlays(page)
        page.click("#logStream [data-empty-new]")
        wait_open(page, "#modalNewAgenda")
        assert is_open(page, "#modalNewAgenda"), "빈 화면의 새 안건 버튼이 동작하지 않습니다"
        close_overlays(page)
        page.screenshot(path=str(OUT / "09-empty-state-buttons.png"))

    check(page, "empty_state_buttons_work", empty_state_buttons_work)

    # ------------------------------------------------------------- 모바일 390px
    mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                               service_workers="block", is_mobile=True, has_touch=True)
    mp = mctx.new_page()
    wire(mp, "mobile")
    mp.goto(BASE, wait_until="load")
    mp.wait_for_timeout(1600)

    def mobile_flow():
        title = mp.inner_text("#hdrTitle").strip()
        assert title and title != "안건 없음", title
        open_drawer(mp, "active")
        mp.click('#agFootMount [data-ag-st="archived"]')
        mp.wait_for_timeout(700)
        close_overlays(mp)
        mp.wait_for_timeout(200)
        assert is_empty_desk(mp), mp.inner_text("#logStream")[:200]
        box = mp.evaluate("""() => {
          const acts = [...document.querySelectorAll('#logStream .ed-acts .btn')].map(b => {
            const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)];
          });
          return { overflow: document.documentElement.scrollWidth > window.innerWidth + 1, acts };
        }""")
        report["mobile_empty"] = box
        assert box["overflow"] is False, box
        assert box["acts"] and all(h >= 30 for w, h in box["acts"]), box
        mp.screenshot(path=str(OUT / "10-mobile-empty.png"))
        mp.reload(wait_until="load")
        mp.wait_for_timeout(1700)
        assert is_empty_desk(mp), "모바일 새로고침 뒤 완료 안건이 되살아났습니다"
        mp.screenshot(path=str(OUT / "11-mobile-after-reload.png"))

    check(mp, "mobile_empty_state", mobile_flow)

    browser.close()

report["errors"] = errors
report["failures"] = failures
print(json.dumps(report, ensure_ascii=False, indent=2))
with open(OUT / "report.json", "w") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
if failures or errors:
    raise SystemExit(1)

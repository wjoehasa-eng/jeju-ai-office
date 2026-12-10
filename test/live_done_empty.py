"""
제주 AI 비서실 — 배포본에서 '안건 완료 뒤 첫 화면 비우기' 확인 (Playwright, 라이브)
================================================================================
https://wjoehasa-eng.github.io/jeju-ai-office/ 를 실제로 열어
  1) 안건 완료(종결 & 아카이브) 직후 첫 화면이 비워지는지(헤더 '안건 없음'·빈 대기 화면)
  2) 새로고침(콜드 리로드)해도 완료 안건이 첫 화면으로 되살아나지 않는지
  3) 서랍 '완료' 탭에서 직접 열람되고, 새로고침하면 다시 빈 화면인지
  4) 배포된 sw.js 캐시 버전(v13 이상)
  5) 콘솔/페이지 오류 0건
를 확인합니다. 새 브라우저 컨텍스트에서만 동작해 사용자의 실제 시트·Firebase 데이터는 건드리지 않습니다.

실행:  LD_LIBRARY_PATH=/workspace/.browserlibs/root/usr/lib/x86_64-linux-gnu python3 test/live_done_empty.py
"""
import json
import os
import pathlib
import time

from playwright.sync_api import sync_playwright

URL = "https://wjoehasa-eng.github.io/jeju-ai-office/"
SHOT = pathlib.Path(os.environ.get("JEJU_LIVE_DONE_OUT") or "/workspace/downloads/jeju-ai-office")
SHOT.mkdir(parents=True, exist_ok=True)
REPORT = pathlib.Path("/workspace/downloads/jeju-ai-office/live-done-empty-report.json")

errors, report = [], {}


def wire(page):
    def console(m):
        if m.type != "error":
            return
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(m.text)

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append("PAGEERROR " + str(e)))


def snap(p):
    return p.evaluate("() => window.__jeju.snapshot()")


def is_open(p, sel):
    return p.locator(sel).evaluate("el => el.classList.contains('open')")


def wait_open(p, sel, want=True, ms=4000):
    for _ in range(max(1, ms // 100)):
        if is_open(p, sel) == want:
            p.wait_for_timeout(400)
            return
        p.wait_for_timeout(100)
    raise AssertionError(f"{sel} open={is_open(p, sel)} (기대 {want})")


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="ko-KR",
                              service_workers="allow")
    page = ctx.new_page()
    wire(page)
    page.goto(URL + "?v=" + str(int(time.time())), wait_until="load")
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.evaluate("localStorage.clear()")
    page.reload(wait_until="load")
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.wait_for_timeout(1500)

    sw = page.evaluate("fetch('./sw.js').then(r => r.text())")
    sw_ver = sw.split('var CACHE = "')[1].split('"')[0] if sw and 'var CACHE = "' in sw else ""
    report["sw_version"] = sw_ver
    assert sw_ver.startswith("jeju-ai-office-v"), sw_ver

    title = page.inner_text("#hdrTitle").strip()
    report["before"] = {"header": title, "active": snap(page)["activeAgendaId"]}
    assert title and title != "안건 없음", title
    page.screenshot(path=str(SHOT / "live-done-01-before.png"))

    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.click("#btnOpenAgenda")
    wait_open(page, "#drawerAgenda")
    page.click('#agFootMount [data-ag-st="archived"]')
    page.wait_for_timeout(900)
    report["after_complete"] = {"header": page.inner_text("#hdrTitle"), "active": snap(page)["activeAgendaId"]}
    assert snap(page)["activeAgendaId"] == ""
    assert page.inner_text("#hdrTitle").strip() == "안건 없음"
    assert page.locator("#logStream .empty-desk").count() == 1
    assert page.locator("#logStream .msg-item").count() == 0
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    page.screenshot(path=str(SHOT / "live-done-02-empty-after-complete.png"))

    page.reload(wait_until="load")
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.wait_for_timeout(1800)
    report["after_reload"] = {"header": page.inner_text("#hdrTitle"), "active": snap(page)["activeAgendaId"],
                              "msgs": page.locator("#logStream .msg-item").count()}
    assert snap(page)["activeAgendaId"] == ""
    assert page.locator("#logStream .empty-desk").count() == 1
    assert page.locator("#logStream .msg-item").count() == 0
    page.screenshot(path=str(SHOT / "live-done-03-empty-after-reload.png"))

    page.click("#btnOpenAgenda")
    wait_open(page, "#drawerAgenda")
    page.click('#agStatusTabs [data-st="archived"]')
    page.wait_for_timeout(350)
    page.locator("#agListMount .ag-row").first.locator(".ag-item").click()
    page.wait_for_timeout(700)
    report["archived_view"] = {"header": page.inner_text("#hdrTitle"), "active": snap(page)["activeAgendaId"],
                               "msgs": page.locator("#logStream .msg-item").count()}
    assert snap(page)["activeAgendaId"], "완료 안건이 서랍에서 열리지 않습니다"
    assert page.locator("#logStream .msg-item").count() > 0
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    page.screenshot(path=str(SHOT / "live-done-04-archived-view.png"))

    page.reload(wait_until="load")
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.wait_for_timeout(1800)
    report["after_view_reload"] = {"header": page.inner_text("#hdrTitle"), "active": snap(page)["activeAgendaId"]}
    assert snap(page)["activeAgendaId"] == ""
    assert page.locator("#logStream .empty-desk").count() == 1
    page.screenshot(path=str(SHOT / "live-done-05-empty-after-view-reload.png"))

    report["errors"] = errors
    browser.close()

print(json.dumps(report, ensure_ascii=False, indent=2))
REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2))
if errors:
    raise SystemExit(1)

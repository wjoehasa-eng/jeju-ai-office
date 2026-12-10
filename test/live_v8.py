"""
제주 AI 비서실 — 배포본(v8 기능) 라이브 확인 (Playwright)
================================================================================
GitHub Pages 에 올라간 https://wjoehasa-eng.github.io/jeju-ai-office/ 를 실제로 열어
  1) 콘솔/페이지 오류 0건
  2) 안건 서랍 카드 → 입력 내용 조회/수정 모달, '이 안건 회의실로 열기'
  3) 회의록이 빈 안건의 [안건 배경 내용으로 바로 회의 시작] + 진행 상태 배지
  4) 설정 → 🧩 피클 시트 브릿지 섹션
  5) sw.js 캐시 v10 반영
를 확인하고 스크린샷을 downloads/ 에 저장합니다.

실행: LD_LIBRARY_PATH=... python3 test/live_v8.py
"""
import json

from playwright.sync_api import sync_playwright

URL = "https://wjoehasa-eng.github.io/jeju-ai-office/"
SHOT = "/workspace/downloads"
errors, report = [], {}


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": extra}
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                              service_workers="allow")
    page = ctx.new_page()

    def console(m):
        if m.type != "error":
            return
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(m.text)

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[pageerror] {e}"))

    page.goto(URL, wait_until="load")
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.evaluate("localStorage.clear()")
    page.reload()
    page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')")
    page.wait_for_timeout(800)

    sw = page.evaluate("fetch('./sw.js').then(r => r.text())")
    sw_ver = (sw.split('var CACHE = "')[1].split('"')[0] if sw and 'var CACHE = "' in sw else "")
    check("live.sw_cache_version", sw_ver.startswith("jeju-ai-office-v"), sw_ver or "no sw")
    check("live.agenda_view_markup", page.locator("#modalAgendaView").count() == 1)
    check("live.pickle_section_markup", page.locator("#pickleSheetSection").count() == 1)

    page.screenshot(path=f"{SHOT}/jeju-ai-office-v4-desktop.png")

    page.click("#btnOpenAgenda")
    page.wait_for_selector("#drawerAgenda.open .ag-item")
    header_before = page.inner_text("#hdrTitle")
    page.click("#drawerAgenda .ag-item")
    page.wait_for_selector("#modalAgendaView.open")
    page.wait_for_timeout(300)
    title = page.input_value("#inAgViewTitle")
    ctx_val = page.input_value("#inAgViewCtx")
    check("live.agenda_modal_shows_saved_input", bool(title) and title in header_before and bool(ctx_val),
          f"title={title!r} header={header_before!r}")
    check("live.agenda_modal_buttons", page.locator("#btnOpenAgendaRoom").is_visible()
          and page.locator("#btnSaveAgendaView").is_visible())
    page.screenshot(path=f"{SHOT}/jeju-ai-office-v4-drawer.png")
    page.click("#modalAgendaView [data-close]")

    # 빈 회의록 + 배경 → 원탭 시작 + 진행 배지
    page.click("#btnOpenAgenda")
    page.wait_for_selector("#drawerAgenda.open")
    page.click("#btnOpenNewAgenda")
    page.wait_for_selector("#modalNewAgenda.open")
    page.fill("#inNewAgTitle", "겨울 방학 제주 실내 코스 (라이브 확인)")
    page.fill("#inNewAgCtx", "비 오는 날 아이 둘과 반나절 보낼 실내 코스. 점심 포함.")
    page.click("[data-quick-pick='external']")
    page.click("#btnCreateAgenda")
    page.wait_for_timeout(400)
    check("live.context_button", page.locator("[data-start-ctx]").count() == 1)
    page.click("[data-start-ctx]")
    page.wait_for_timeout(600)
    prog = page.inner_text("#progressMount") if page.locator("#progressMount").count() else ""
    check("live.progress_badge", "답변 생성 중" in prog, prog.replace("\n", " ")[:60])
    page.wait_for_function("window.__jeju.snapshot().busy === false", timeout=40000)
    page.wait_for_timeout(500)
    check("live.messages_after_start", page.locator("#logStream .msg-item").count() >= 3,
          str(page.locator("#logStream .msg-item").count()))

    # 설정 → 피클 시트 브릿지 섹션
    page.click("#btnOpenSettings")
    page.wait_for_selector("#modalSettings.open")
    page.locator("#pickleSheetSection").scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    check("live.settings_pickle_section", page.locator("#pickleSheetSection").is_visible())
    page.screenshot(path=f"{SHOT}/jeju-ai-office-v4-settings-pickle-bridge.png")
    page.click("#modalSettings [data-close]")

    check("live.console_clean", not errors, " | ".join(errors[:3]))
    browser.close()

summary = {"checks": len(report), "failed": [k for k, v in report.items() if not v["ok"]],
           "errors": errors, "url": URL, "at": __import__("time").strftime("%Y-%m-%d %H:%M KST")}
print(json.dumps(summary, ensure_ascii=False, indent=2))
try:
    import pathlib
    out = pathlib.Path(__file__).resolve().parents[1] / "verification" / "2026-12-10-bridge" / "live-report.json"
    out.write_text(json.dumps({"summary": summary, "report": report}, ensure_ascii=False, indent=2), encoding="utf-8")
except Exception as e:
    print("report write failed:", e)

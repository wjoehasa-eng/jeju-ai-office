"""
제주 AI 비서실 — 라이브 페이지 확인 (Playwright)
================================================================
배포된 https://wjoehasa-eng.github.io/jeju-ai-office/ 를 실제로 열어
· 콘솔/페이지 오류(앱 코드) 0건인지
· 설정 모달의 Firebase 섹션이 보이는지(스크린샷: downloads/)
· 무대 접기/펼치기·안건 서랍이 정상인지
· 내 캘린더와 같은 형식의 #fb= 링크로 열면 설정이 자동 저장되고 로그인 잠금이 뜨는지
를 확인합니다.

실행: LD_LIBRARY_PATH=... python3 test/live_check.py
"""
import base64
import json
import time

from playwright.sync_api import sync_playwright

URL = "https://wjoehasa-eng.github.io/jeju-ai-office/"
SHOT = "/workspace/downloads/jeju-ai-office-firebase-2026-12-09.png"
CFG = {"apiKey": "LIVE-TEST-KEY", "authDomain": "mock-project.firebaseapp.com",
       "projectId": "mock-project", "appId": "1:1:web:abc"}
ENC = base64.urlsafe_b64encode(json.dumps(CFG).encode()).decode().rstrip("=")

errors, bg404 = [], []
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR",
                              service_workers="allow")
    page = ctx.new_page()

    def console(m):
        if m.type != "error":
            return
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            bg404.append(m.text)
            return
        errors.append(m.text)

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append("PAGEERROR " + str(e)))
    page.goto(URL + "?v=" + str(int(time.time())), wait_until="load")
    page.wait_for_timeout(2500)
    print("title:", page.title())
    print("gate hidden:", page.locator("#fbGate").is_hidden())
    page.click("#btnOpenSettings")
    page.wait_for_timeout(600)
    print("fb section visible:", page.locator("#fbSection").is_visible())
    print("badge:", page.inner_text("#fbBadge"))
    print("info:", page.inner_text("#fbInfo"))
    page.screenshot(path=SHOT)
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    page.click("#btnToggleStage")
    page.wait_for_timeout(600)
    print("stage toggle:", page.inner_text("#btnToggleStage"))
    page.click("#btnToggleStage")
    page.wait_for_timeout(600)
    page.click("#btnOpenAgenda")
    page.wait_for_timeout(400)
    print("agenda drawer:", page.locator("#drawerAgenda").is_visible(),
          page.locator("#agListMount .ag-item").count())
    page.keyboard.press("Escape")

    p2 = ctx.new_page()
    p2.goto(URL + "#fb=" + ENC, wait_until="load")
    p2.wait_for_timeout(1200)
    print("hash gate:", p2.locator("#fbGate").is_visible())
    print("hash cfg:", p2.evaluate("localStorage.getItem('jeju.fb.v1')"))
    browser.close()

print("JS_ERRORS:", json.dumps(errors, ensure_ascii=False))
print("optional bg probe 404:", len(bg404))
if errors:
    raise SystemExit(1)

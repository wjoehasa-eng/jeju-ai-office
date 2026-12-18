"""
제주 AI 비서실 — v18 라이브 확인 (Playwright)
================================================================
배포된 https://wjoehasa-eng.github.io/jeju-ai-office/ 를 실제로 열어
· sw.js 캐시가 v18 인지
· 답변 준비 중 말풍선(경과 초)·하단 상태줄이 실제로 뜨는지 (모의 응답을 늦게 보냄)
· 잠긴 상담 안건에서 인라인 PIN 칸이 뜨고, 4자리로 장부 모달 없이 풀리는지
· 콘솔/페이지 오류 0건
을 확인합니다. 스크린샷: downloads/

실행: LD_LIBRARY_PATH=/workspace/.libs/root/usr/lib/x86_64-linux-gnu python3 test/live_v18.py
"""
import asyncio
import json
import time

from playwright.async_api import async_playwright

URL = "https://wjoehasa-eng.github.io/jeju-ai-office/"
SW = "https://wjoehasa-eng.github.io/jeju-ai-office/sw.js"
OUT = "/workspace/downloads"
errors, failures, report = [], [], {}


def check(name, cond, detail=""):
    report[name] = "ok" if cond else "FAIL"
    print(("  ✓ " if cond else "  ✗ ") + name + ("" if cond else " " + str(detail)), flush=True)
    if not cond:
        failures.append("%s %s" % (name, detail))


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox"])
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR",
                                        service_workers="allow")

        async def handle_or(route):
            await asyncio.sleep(2.6)
            try:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "choices": [{"message": {"content": "**라이브 확인용 답변** — 말풍선이 정상입니다."},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 700, "completion_tokens": 80}}))
            except Exception:
                pass

        await ctx.route("https://openrouter.ai/**", handle_or)
        page = await ctx.new_page()
        page.on("console", lambda m: errors.append(m.text) if m.type == "error"
                and not m.text.startswith("Failed to load resource") else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        r = await ctx.request.get(SW + "?t=%d" % int(time.time()))
        body = await r.text()
        check("라이브 sw 캐시 v18", "jeju-ai-office-v18" in body, body[:60])

        await page.goto(URL, wait_until="load")
        await page.evaluate("() => localStorage.clear()")
        await page.reload(wait_until="load")
        await page.wait_for_timeout(1500)
        check("라이브 앱 로드", await page.locator("#cmdInput").count() == 1)

        print("\n[1] 상담 안건 · 답변 준비 중 말풍선", flush=True)
        await page.evaluate("() => window.__jeju.openMind('ledger')")
        await page.wait_for_timeout(600)
        await page.click("#btnMindNewSession")
        await page.wait_for_timeout(500)
        await page.fill("#inNewAgTitle", "라이브 확인용 상담")
        await page.fill("#inNewAgCtx", "라이브에서 말풍선·PIN 확인.")
        await page.click("#btnCreateAgenda")
        await page.wait_for_timeout(1000)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)
        await page.click("#btnOpenSettings")
        await page.wait_for_timeout(400)
        await page.fill("#inApiKey", "sk-or-v1-test-only")
        await page.click("#btnSaveApi")
        await page.wait_for_timeout(300)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)
        await page.click("#btnTargetPill")
        await page.wait_for_timeout(250)
        await page.click("#popTarget [data-set-t='gemini']")
        await page.wait_for_timeout(200)
        await page.fill("#cmdInput", "라이브 말풍선 확인")
        await page.click("#btnSend")
        await asyncio.sleep(1.5)
        check("라이브 말풍선 표시", await page.locator("#liveBubble").count() == 1)
        sec = await page.inner_text("#liveBubbleElapsed")
        check("라이브 경과 초 갱신", "경과" in sec and int("".join(c for c in sec if c.isdigit()) or 0) >= 1, sec)
        check("라이브 하단 상태줄", await page.locator("#dockStatus").is_visible())
        await page.screenshot(path=OUT + "/jeju-v18-live-bubble.png")
        await page.wait_for_function("window.__jeju.snapshot().busy === false", timeout=30000)
        await page.wait_for_timeout(500)
        check("라이브 응답 뒤 말풍선 제거", await page.locator("#liveBubble").count() == 0)
        check("라이브 답변 기록", "라이브 확인용 답변" in (await page.inner_text("#logStream")))

        print("\n[2] 잠금 → 인라인 PIN", flush=True)
        await page.evaluate("() => window.__jeju.setPin('1234')")
        await page.wait_for_timeout(700)
        await page.evaluate("() => window.__jeju.lockNow()")
        await page.wait_for_timeout(600)
        check("라이브 인라인 PIN 칸", await page.locator("#inCslPin").count() == 1)
        check("라이브 잠금 시 장부 모달 없음", await page.locator("#modalMindLedger.open").count() == 0)
        await page.screenshot(path=OUT + "/jeju-v18-live-pin-lock.png")
        await page.fill("#inCslPin", "1234")
        await page.wait_for_timeout(1000)
        check("라이브 4자리로 해제", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is False)
        check("라이브 해제 뒤 장부 모달 없음", await page.locator("#modalMindLedger.open").count() == 0)
        check("라이브 해제 뒤 대화 보임", "라이브 확인용 답변" in (await page.inner_text("#logStream")))
        await page.screenshot(path=OUT + "/jeju-v18-live-pin-unlocked.png")

        check("라이브 콘솔 오류 0건", len(errors) == 0, " | ".join(errors[:3]))
        await browser.close()

    print(json.dumps({"report": report, "failures": failures, "errors": errors}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if failures else 0)


asyncio.run(main())

"""
제주 AI 비서실 — 진행 중 말풍선 + 인라인 PIN 잠금 풀이 검증 (Playwright, 비동기)
================================================================================
로컬에 앱을 띄우고 OpenRouter 요청은 가짜 응답으로 대신합니다(응답을 일부러 늦게
보내 '답변 준비 중' 말풍선이 실제로 1초마다 갱신되는지 봅니다).

확인 항목
  1) 메시지를 보내면 회의록 맨 아래(#logStream)에 '경과 N초' 말풍선이 뜨고, 하단
     입력창 위 상태줄(#dockStatus)과 보내기 단추(busy)도 진행 중으로 바뀐다
  2) 응답이 오면 말풍선이 사라지고 답변이 회의록에 붙는다
  3) 오류 응답이면 말풍선이 사라지고 회의록 오류 카드(실제 메시지)+토스트로 알린다
  4) orPost 타임아웃(AbortController)이 45초 문구로 끊긴다
  5) 상담 안건이 잠겼을 때 인라인 PIN 칸이 보이고, 4자리를 채우면 장부 모달 없이
     바로 회의록이 열린다(틀린 PIN 은 거부)
  6) 🔒 즉시 잠금은 유지 시간을 지우고 바로 잠근다
  7) '30분간 해제 유지'(기본)면 새로고침해도 풀린 채, '열 때마다 잠금'이면 잠긴다
  8) 모바일 412px 에서도 잠금 화면·말풍선이 넘침 없이 보인다
  9) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=/workspace/.libs/root/usr/lib/x86_64-linux-gnu python3 test/progress_pin.py
결과·스크린샷: verification/2026-12-18-progress-pin/
"""
import asyncio
import json
import os
import pathlib
import threading
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_PP_OUT") or (ROOT / "verification" / "2026-12-18-progress-pin"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_PP_PORT", "8818"))
BASE = "http://127.0.0.1:%d/index.html" % PORT

ANSWER = "**말풍선 확인용 답변** — 오늘 저녁 10분 실험부터 시작해 보세요."
OR = {"delay": 2.6, "status": 200, "payload": None}


def ok_payload():
    return {
        "id": "gen-test",
        "model": "google/gemini-2.5-flash",
        "choices": [{"message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 800, "completion_tokens": 120},
    }


class Static(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", PORT), Static)
threading.Thread(target=srv.serve_forever, daemon=True).start()

errors, failures, report = [], [], {}


def check(name, cond, detail=""):
    report[name] = "ok" if cond else "FAIL"
    if cond:
        print("  ✓ " + name, flush=True)
    else:
        failures.append("%s %s" % (name, detail))
        print("  ✗ " + name + " " + detail, flush=True)


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox"])

        async def handle_or(route):
            await asyncio.sleep(OR["delay"])
            payload = OR["payload"] or ok_payload()
            try:
                await route.fulfill(status=OR["status"], content_type="application/json",
                                    body=json.dumps(payload, ensure_ascii=False))
            except Exception:
                pass   # 클라이언트가 먼저 끊은 경우(타임아웃 검증)

        def wire(page, tag):
            def console(m):
                if m.type != "error":
                    return
                # 브라우저가 남기는 네트워크 로그(404·의도한 500 모의 응답)는 앱 오류가 아닙니다.
                if m.text.startswith("Failed to load resource"):
                    return
                errors.append("[%s.console] %s" % (tag, m.text))

            page.on("console", console)
            page.on("pageerror", lambda e: errors.append("[%s.pageerror] %s" % (tag, e)))
            page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))

        # ============================================================ 데스크톱
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR")
        await ctx.route("https://openrouter.ai/**", handle_or)
        page = await ctx.new_page()
        wire(page, "pc")

        await page.goto(BASE, wait_until="load")
        await page.evaluate("() => localStorage.clear()")
        await page.reload(wait_until="load")
        await page.wait_for_timeout(900)

        print("\n[0] 상담 안건 준비 · API 키 설정", flush=True)
        await page.evaluate("() => window.__jeju.openMind('ledger')")
        await page.wait_for_timeout(500)
        await page.click("#btnMindNewSession")
        await page.wait_for_timeout(500)
        await page.fill("#inNewAgTitle", "말풍선·PIN 확인용 상담")
        await page.fill("#inNewAgCtx", "오늘 저녁 아이 숙제로 목소리가 커진 일.")
        await page.click("#btnCreateAgenda")
        await page.wait_for_timeout(900)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)
        counsel = [a for a in await page.evaluate("() => window.__jeju.agendas()") if a["mode"] == "counsel"]
        check("상담 안건 생성", len(counsel) == 1, str(counsel))
        snap = await page.evaluate("() => window.__jeju.snapshot()")
        check("상담 안건이 열려 있음", bool(snap["activeAgendaId"]), json.dumps(snap["activeAgendaId"]))

        await page.click("#btnOpenSettings")
        await page.wait_for_timeout(400)
        await page.fill("#inApiKey", "sk-or-v1-test-only")
        await page.click("#btnSaveApi")
        await page.wait_for_timeout(300)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)

        print("\n[1] 답변 준비 중 말풍선 (느린 응답 2.6초)", flush=True)
        await page.click("#btnTargetPill")
        await page.wait_for_timeout(250)
        await page.click("#popTarget [data-set-t='gemini']")
        await page.wait_for_timeout(200)
        await page.fill("#cmdInput", "숙제로 목소리가 커진 일, 지금 내 마음을 한 줄로 짚어줘")
        await page.click("#btnSend")
        await asyncio.sleep(0.35)
        check("보내자마자 말풍선 등장", await page.locator("#logStream #liveBubble").count() == 1,
              str(await page.locator("#logStream #liveBubble").count()))
        check("보내기 단추 진행 표시(busy)", await page.locator("#btnSend.busy").count() == 1)
        dock = await page.inner_text("#dockStatus")
        check("하단 상태줄에 진행 표시", "경과" in dock and "gemini" in dock.lower() or "제미나이" in dock, dock)
        await asyncio.sleep(1.6)
        bubble = await page.inner_text("#liveBubble")
        secs = await page.inner_text("#liveBubbleElapsed")
        check("말풍선에 단계 문구", "생각 정리 중" in bubble or "물어보는 중" in bubble, bubble.replace("\n", " / "))
        check("말풍선에 경과 초 갱신(1초 이상)", "경과" in secs and int("".join(ch for ch in secs if ch.isdigit()) or 0) >= 1, secs)
        dock2 = await page.inner_text("#dockStatus")
        check("하단 상태줄도 경과 초 표시", "경과" in dock2, dock2)
        await page.screenshot(path=str(OUT / "pc-live-bubble.png"))
        await page.locator("#logStream").scroll_into_view_if_needed()
        await page.wait_for_timeout(200)
        await page.screenshot(path=str(OUT / "pc-live-bubble-log.png"))

        await page.wait_for_function("window.__jeju.snapshot().busy === false", timeout=30000)
        await page.wait_for_timeout(400)
        check("응답 뒤 말풍선 사라짐", await page.locator("#liveBubble").count() == 0)
        check("응답 뒤 보내기 단추 원복", await page.locator("#btnSend.busy").count() == 0)
        check("응답 뒤 상태줄 숨김", await page.locator("#dockStatus").is_hidden())
        body = await page.inner_text("#logStream")
        check("답변이 회의록에 붙음", "말풍선 확인용 답변" in body, body[-160:])
        await page.screenshot(path=str(OUT / "pc-live-bubble-done.png"))

        print("\n[2] 오류 응답 → 오류 카드 + 토스트", flush=True)
        OR["delay"], OR["status"] = 0.4, 500
        OR["payload"] = {"error": {"message": "test provider failure 503"}}
        await page.fill("#cmdInput", "오류 확인용 지시")
        await page.click("#btnSend")
        await page.wait_for_function("window.__jeju.snapshot().busy === false", timeout=20000)
        await page.wait_for_timeout(400)
        check("오류 뒤 말풍선 사라짐", await page.locator("#liveBubble").count() == 0)
        err_txt = await page.inner_text("#logStream .msg-err")
        check("오류 카드에 실제 오류 메시지", "test provider failure 503" in err_txt, err_txt[:120])
        toast = await page.inner_text("#toast")
        check("오류 토스트 표시", ("test provider failure" in toast) and ("show" in (await page.get_attribute("#toast", "class") or "")),
              "%s / %s" % (toast, await page.get_attribute("#toast", "class")))
        await page.screenshot(path=str(OUT / "pc-send-error.png"))
        OR["delay"], OR["status"], OR["payload"] = 2.6, 200, None

        print("\n[3] 요청 타임아웃(AbortController)", flush=True)
        wanted = await page.evaluate("() => window.__jeju.timeoutMsg()")
        check("타임아웃 기본 문구(45초)",
              wanted == "요청 시간이 초과되었습니다(45초) — 잠시 뒤 다시 시도하거나 다른 비서(모델)를 선택해 주세요.", wanted)
        OR["delay"] = 5.0
        probe = await page.evaluate("() => window.__jeju.probeTimeout(500)")
        check("타임아웃이 실제로 끊김", probe.get("ok") is False and probe.get("timeout") is True, str(probe))
        check("타임아웃 문구가 한국어 안내", "요청 시간이 초과되었습니다(1초)" in (probe.get("message") or ""), str(probe.get("message")))
        OR["delay"] = 2.6

        print("\n[4] 상담 잠금 → 인라인 PIN", flush=True)
        pin_before = await page.evaluate("() => window.__jeju.privacy()")
        await page.evaluate("() => window.__jeju.setPin('1234')")
        await page.wait_for_timeout(700)
        priv = await page.evaluate("() => window.__jeju.privacy()")
        check("PIN 설정", priv["pinOn"] is True, std(priv))
        check("기본 유지 시간 30분", priv["keep"] == 30, std(priv))
        await page.evaluate("() => window.__jeju.lockNow()")
        await page.wait_for_timeout(500)
        check("즉시 잠금", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is True)
        log = await page.inner_text("#logStream")
        check("회의록 가림(인라인 안내)", "잠겨 있습니다" in log and "말풍선 확인용 답변" not in log, log[:120])
        check("인라인 PIN 칸 표시", await page.locator("#inCslPin").count() == 1)
        check("장부 모달이 열리지 않음", await page.locator("#modalMindLedger.open").count() == 0)
        await page.screenshot(path=str(OUT / "pc-inline-pin-lock.png"))

        await page.click("#btnCslUnlock")
        await page.wait_for_timeout(700)
        check("잠금 해제 단추 → 인라인 칸으로 포커스",
              await page.evaluate("() => (document.activeElement || {}).id") == "inCslPin",
              await page.evaluate("() => (document.activeElement || {}).id"))
        check("잠금 해제 단추도 장부 모달을 열지 않음", await page.locator("#modalMindLedger.open").count() == 0)

        await page.fill("#inCslPin", "9999")
        await page.wait_for_timeout(800)
        check("틀린 PIN 거부", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is True)
        msg = await page.inner_text("#cslLockMsg")
        check("틀린 PIN 안내 문구", "맞지 않습니다" in msg, msg)
        await page.screenshot(path=str(OUT / "pc-inline-pin-wrong.png"))

        await page.fill("#inCslPin", "1234")
        await page.wait_for_timeout(900)
        check("4자리 입력 → 자동 해제", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is False)
        check("해제 뒤 장부 모달 없음", await page.locator("#modalMindLedger.open").count() == 0)
        log = await page.inner_text("#logStream")
        check("해제 즉시 대화 펼쳐짐", "말풍선 확인용 답변" in log and "잠겨 있습니다" not in log, log[:120])
        until = (await page.evaluate("() => window.__jeju.privacy()"))["unlockedUntil"]
        check("유지 시간 저장(약 30분)", until and abs(until - await now_ms(page) - 30 * 60000) < 60000, str(until))
        await page.screenshot(path=str(OUT / "pc-inline-pin-unlocked.png"))

        print("\n[5] 다시 열어도 유지 · 즉시 잠금", flush=True)
        await page.reload(wait_until="load")
        await page.wait_for_timeout(1500)
        p2 = await page.evaluate("() => window.__jeju.privacy()")
        check("새로 열어도 풀린 채(30분 유지)", p2["pinOn"] is True and p2["locked"] is False, std(p2))
        check("새로 열어도 대화 보임", "말풍선 확인용 답변" in (await page.inner_text("#logStream")))
        await page.evaluate("() => window.__jeju.lockNow()")
        await page.wait_for_timeout(400)
        left = await page.evaluate("() => localStorage.getItem('jeju.mind.unlock.v1')")
        check("즉시 잠금이 유지 시간을 지움", left is None and (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is True,
              str(left))
        await page.reload(wait_until="load")
        await page.wait_for_timeout(1500)
        check("즉시 잠금 뒤 새로 열면 잠김", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is True)

        print("\n[6] 설정: '열 때마다 잠금' / '30분간 해제 유지'", flush=True)
        await page.evaluate("() => window.__jeju.openSettings()")
        await page.wait_for_timeout(400)
        await page.locator("#mindKeepSeg [data-mind-keep='0']").scroll_into_view_if_needed()
        await page.click("#mindKeepSeg [data-mind-keep='0']")
        await page.wait_for_timeout(400)
        check("설정값 저장(열 때마다)", (await page.evaluate("() => window.__jeju.privacy()"))["keep"] == 0)
        check("선택 칸 active 표시",
              await page.locator("#mindKeepSeg [data-mind-keep='0'].active").count() == 1)
        seg = await page.inner_text("#mindKeepInfo")
        check("설정 안내 문구 갱신", "열 때마다" in seg, seg)
        await page.screenshot(path=str(OUT / "pc-settings-keep.png"))
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)
        await page.fill("#inCslPin", "1234")
        await page.wait_for_timeout(800)
        check("열 때마다 설정에서도 해제는 됨", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is False)
        await page.reload(wait_until="load")
        await page.wait_for_timeout(1500)
        check("열 때마다 설정이면 새로 열 때 잠김", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is True)
        await page.evaluate("() => window.__jeju.openSettings()")
        await page.wait_for_timeout(400)
        await page.locator("#mindKeepSeg [data-mind-keep='30']").scroll_into_view_if_needed()
        await page.click("#mindKeepSeg [data-mind-keep='30']")
        await page.wait_for_timeout(300)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(250)
        await page.fill("#inCslPin", "1234")
        await page.wait_for_timeout(800)
        await page.reload(wait_until="load")
        await page.wait_for_timeout(1500)
        check("30분 유지로 되돌리면 다시 풀린 채", (await page.evaluate("() => window.__jeju.privacy()"))["locked"] is False)

        # ============================================================ 모바일 412
        print("\n[7] 모바일 412px", flush=True)
        mctx = await browser.new_context(viewport={"width": 412, "height": 915}, locale="ko-KR",
                                         is_mobile=True, has_touch=True,
                                         user_agent="Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                                                    "(KHTML, like Gecko) Chrome/120 Mobile Safari/537.36")
        await mctx.route("https://openrouter.ai/**", handle_or)
        mp = await mctx.new_page()
        wire(mp, "mob")
        await mp.goto(BASE, wait_until="load")
        await mp.evaluate("() => localStorage.clear()")
        await mp.reload(wait_until="load")
        await mp.wait_for_timeout(1000)
        await mp.evaluate("() => window.__jeju.openMind('ledger')")
        await mp.wait_for_timeout(500)
        await mp.click("#btnMindNewSession")
        await mp.wait_for_timeout(500)
        await mp.fill("#inNewAgTitle", "모바일 상담 안건")
        await mp.fill("#inNewAgCtx", "모바일에서 잠금·말풍선 확인.")
        await mp.click("#btnCreateAgenda")
        await mp.wait_for_timeout(900)
        await mp.keyboard.press("Escape")
        await mp.wait_for_timeout(300)
        await mp.evaluate("() => window.__jeju.setPin('1234')")
        await mp.wait_for_timeout(600)
        await mp.evaluate("() => window.__jeju.lockNow()")
        await mp.wait_for_timeout(500)
        check("모바일: 인라인 PIN 칸 보임", await mp.locator("#inCslPin").is_visible())
        box = await mp.locator("#cslLockBox").bounding_box()
        check("모바일: 잠금 상자가 화면 폭 안", bool(box) and box["x"] >= 0 and box["x"] + box["width"] <= 412,
              str(box))
        await mp.screenshot(path=str(OUT / "mobile-412-inline-pin.png"))
        await mp.fill("#inCslPin", "1234")
        await mp.wait_for_timeout(900)
        check("모바일: 4자리로 해제", (await mp.evaluate("() => window.__jeju.privacy()"))["locked"] is False)
        check("모바일: 장부 모달 없음", await mp.locator("#modalMindLedger.open").count() == 0)

        await mp.click("#btnOpenSettings")
        await mp.wait_for_timeout(400)
        await mp.fill("#inApiKey", "sk-or-v1-test-only")
        await mp.click("#btnSaveApi")
        await mp.wait_for_timeout(250)
        await mp.keyboard.press("Escape")
        await mp.wait_for_timeout(300)
        await mp.click("#btnTargetPill")
        await mp.wait_for_timeout(250)
        await mp.click("#popTarget [data-set-t='gemini']")
        await mp.wait_for_timeout(200)
        await mp.fill("#cmdInput", "모바일에서 말풍선 확인")
        await mp.click("#btnSend")
        await asyncio.sleep(1.4)
        check("모바일: 말풍선 표시", await mp.locator("#liveBubble").count() == 1)
        check("모바일: 하단 상태줄 표시", await mp.locator("#dockStatus").is_visible())
        bb = await mp.locator("#liveBubble").bounding_box()
        check("모바일: 말풍선이 화면 폭 안", bool(bb) and bb["x"] >= 0 and bb["x"] + bb["width"] <= 412, str(bb))
        await mp.screenshot(path=str(OUT / "mobile-412-live-bubble.png"))
        await mp.wait_for_function("window.__jeju.snapshot().busy === false", timeout=30000)
        await mp.wait_for_timeout(400)
        check("모바일: 응답 뒤 말풍선 사라짐", await mp.locator("#liveBubble").count() == 0)
        await mp.screenshot(path=str(OUT / "mobile-412-live-done.png"))

        await browser.close()

    print("\n[8] 오류 점검", flush=True)
    check("콘솔/페이지 오류 0건", len(errors) == 0, " | ".join(errors[:4]))
    (OUT / "report.json").write_text(json.dumps({"report": report, "failures": failures, "errors": errors},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + ("전체 통과 (%d개)" % len(report) if not failures else "실패 %d건" % len(failures)), flush=True)
    for f in failures:
        print(" - " + f, flush=True)
    raise SystemExit(1 if failures else 0)


def std(o):
    return json.dumps(o, ensure_ascii=False)[:160]


async def now_ms(page):
    return await page.evaluate("() => Date.now()")


if __name__ == "__main__":
    asyncio.run(main())

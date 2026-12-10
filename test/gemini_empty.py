"""
제주 AI 비서실 — 제미나이 빈 응답 수정 검증 (Playwright)
================================================================================
사진 2장을 첨부해 제미나이(google/gemini-*)를 부르면 "빈 응답이 반환되었습니다."가
나오던 문제의 수정 내용을 확인합니다. OpenRouter 응답은 route 목으로 가로챕니다.

  1) 요청 payload
     · google/gemini-*  → max_tokens 4096 + reasoning {effort:"low"}
     · 그 밖의 모델      → max_tokens만 (reasoning 없음 — 추론 미지원 모델 보호)
  2) 응답 파싱
     · message.content 가 [{type:"text", text:"…"}] 배열이어도 텍스트를 뽑아 회의록에 남김
     · content 가 비고 finish_reason=length 면 한 번 더(재시도) — 두 번째는
       max_tokens 8192 · reasoning.effort "minimal" 로 예산을 늘리고 추론을 줄임
     · 재시도에도 비면 오류 말풍선에 finish_reason·출력/추론 토큰·"추론 내용만 반환" 표시
     · reasoning 파라미터를 모르는 모델(400)이면 reasoning을 빼고 한 번 더
  3) 콘솔/페이지 오류 0건

실행: LD_LIBRARY_PATH=... python3 test/gemini_empty.py
결과: verification/2026-12-10-gemini-empty/report.json + 화면 캡처
"""
import functools
import json
import os
import pathlib
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_GEM_OUT") or (ROOT / "verification" / "2026-12-10-gemini-empty"))
FIX = OUT / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)
FIX.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_GEM_PORT", "8821"))
BASE = f"http://127.0.0.1:{PORT}/index.html"
STORAGE_KEY = "jeju-ai-office/hanji-toss-v2"

errors, failures, report = [], [], {}
payloads = []                      # OpenRouter로 나간 요청 body
LOCK = threading.Lock()
mode = {"gem": "array_text"}       # 제미나이 목 응답 시나리오
counter = {"n": 0}                 # 한 번의 전송 안에서 몇 번째 제미나이 호출인지


def fixtures():
    for name, color in (("photo-1.png", (24, 60, 90)), ("photo-2.png", (90, 60, 24))):
        p = FIX / name
        if not p.exists():
            im = Image.new("RGB", (1400, 1000), color)
            for x in range(0, 1400, 50):
                for y in range(0, 1000, 50):
                    im.putpixel((x, y), ((x * 3) % 256, (y * 7) % 256, 160))
            im.save(p)
    return FIX / "photo-1.png", FIX / "photo-2.png"


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(Handler, directory=str(ROOT)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        if txt.startswith("Failed to load resource: the server responded with a status of 400"):
            return          # reasoning 거부 재현용 400
        errors.append(f"[{tag}.console] {txt}")
    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": str(extra)}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


def gemini_calls():
    with LOCK:
        return [p for p in payloads if str(p.get("model", "")).startswith("google/gemini")]


def other_calls():
    with LOCK:
        return [p for p in payloads if not str(p.get("model", "")).startswith("google/gemini")]


def wait_calls(count, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        if len(payloads) >= count:
            return True
        time.sleep(0.1)
    return False


def clear_overlays(page):
    """전송 뒤 피클 수동 브리지 창·스크림이 떠 있으면 닫습니다."""
    page.wait_for_timeout(600)
    for _ in range(6):
        if page.is_visible("#scrim.open") or page.is_visible("#attViewer.open"):
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            if page.is_visible("#scrim.open"):
                page.evaluate("document.getElementById('scrim').click()")
                page.wait_for_timeout(250)
        else:
            break


def send(page, text="", files=None):
    """입력창에 글(과 파일)을 넣고 전송한 뒤 응답이 끝날 때까지 기다립니다."""
    before = len(payloads)
    counter["n"] = 0
    if files:
        page.set_input_files("#attInput", [str(f) for f in files])
        page.wait_for_function(
            f"document.querySelectorAll('#cmdAttStrip .att-pill').length === {len(files)}", timeout=20000)
    page.fill("#cmdInput", text or "확인해 주세요")
    page.click("#btnSend")
    wait_calls(before + 1)
    page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=60000)
    page.wait_for_timeout(1900)     # 참석자 사이 1.5초 간격
    clear_overlays(page)
    return before


def last_msgs(page, n=2):
    return page.eval_on_selector_all(
        ".msg-item",
        "els => els.slice(-%d).map(e => ({cls: e.className, body: (e.querySelector('.msg-body')||{}).innerText||'', err: (e.querySelector('.msg-err')||{}).innerText||''}))" % n)


def main():
    img1, img2 = fixtures()
    start_server()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")

        def route_openrouter(r):
            body = json.loads(r.request.post_data or "{}")
            with LOCK:
                payloads.append(body)
            model = str(body.get("model", ""))
            is_gem = model.startswith("google/gemini")
            if is_gem:
                with LOCK:
                    counter["n"] += 1
                nth = counter["n"]
            else:
                nth = 0
            if is_gem and mode["gem"] == "reject_reasoning" and "reasoning" in body:
                r.fulfill(status=400, content_type="application/json", body=json.dumps({
                    "error": {"message": "reasoning is not supported for this model"}}))
                return
            if is_gem and mode["gem"] == "length_then_ok" and nth == 1:
                r.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "choices": [{"message": {"content": "", "reasoning": "사진 속 풍경을 먼저 살펴보자…"},
                                 "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1400, "completion_tokens": 4096,
                              "completion_tokens_details": {"reasoning_tokens": 4096}}}))
                return
            if is_gem and mode["gem"] == "always_empty":
                r.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "choices": [{"message": {"content": "", "reasoning": "계속 생각 중…"},
                                 "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1400, "completion_tokens": 4096,
                              "completion_tokens_details": {"reasoning_tokens": 4096}}}))
                return
            if is_gem and mode["gem"] == "array_text":
                r.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "choices": [{"message": {"content": [
                        {"type": "text", "text": "사진 두 장을 보니 바다와 오름이 함께 있습니다."}]},
                        "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1500, "completion_tokens": 210}}))
                return
            r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "choices": [{"message": {"content": "좋습니다. 사진을 보니 이동 동선부터 정리하는 게 좋겠습니다."},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 120}}))

        page.route("https://openrouter.ai/**", route_openrouter)

        page.goto(BASE)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')", timeout=15000)
        page.wait_for_timeout(400)

        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inApiKey", "test-key")
        page.click("#btnSaveApi")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check("setup.api_key", page.evaluate("(k) => JSON.parse(localStorage.getItem(k) || '{}').apiKey", STORAGE_KEY) == "test-key")

        # ------------------------------------------------------------ 1) 사진 2장 · 배열 content
        mode["gem"] = "array_text"
        g0 = len(gemini_calls())
        before = send(page, "사진 두 장 보고 의견 주세요", [img1, img2])
        page.screenshot(path=str(OUT / "01-two-photos-array-content.png"))
        gems = gemini_calls()
        check("payload.gemini_called", len(gems) == g0 + 1, len(gems))
        g = gems[-1]
        check("payload.max_tokens_present", g.get("max_tokens") == 4096, g.get("max_tokens"))
        check("payload.gemini_reasoning_low", g.get("reasoning") == {"effort": "low"}, g.get("reasoning"))
        parts = (((g.get("messages") or [{}, {}])[1] or {}).get("content") or [])
        kinds = [p.get("type") for p in parts] if isinstance(parts, list) else []
        check("payload.two_images_multimodal", kinds.count("image_url") == 2, kinds)
        oth = other_calls()
        check("payload.other_model_has_max_tokens", bool(oth) and oth[-1].get("max_tokens") == 4096, oth[-1].get("max_tokens") if oth else None)
        check("payload.other_model_no_reasoning", bool(oth) and "reasoning" not in oth[-1], list(oth[-1].keys()) if oth else None)
        msgs = last_msgs(page, 3)
        bodies = " / ".join(m["body"] for m in msgs)
        check("parse.array_content_used", "사진 두 장을 보니 바다와 오름" in bodies, bodies[:90])
        check("parse.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 2) finish_reason=length → 재시도
        mode["gem"] = "length_then_ok"
        g0 = len(gemini_calls())
        send(page, "빈 응답 재시도 확인")
        gems = gemini_calls()
        check("retry.called_twice", len(gems) == g0 + 2, len(gems) - g0)
        first, second = gems[-2], gems[-1]
        check("retry.first_attempt_budget", first.get("max_tokens") == 4096 and first.get("reasoning") == {"effort": "low"},
              (first.get("max_tokens"), first.get("reasoning")))
        check("retry.second_attempt_raised_budget", second.get("max_tokens") == 8192, second.get("max_tokens"))
        check("retry.second_attempt_minimal_effort", second.get("reasoning") == {"effort": "minimal"}, second.get("reasoning"))
        msgs = last_msgs(page, 3)
        check("retry.answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:30] for m in msgs])
        check("retry.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 3) 계속 비면 사유를 남김
        mode["gem"] = "always_empty"
        g0 = len(gemini_calls())
        send(page, "계속 비는 경우")
        gems = gemini_calls()
        check("empty.called_twice", len(gems) == g0 + 2, len(gems) - g0)
        errs = [m["err"] for m in last_msgs(page, 3) if m["err"]]
        err_text = " / ".join(errs)
        check("empty.error_message_shown", bool(errs), err_text[:120])
        check("empty.reason_in_message", "빈 응답이 반환되었습니다" in err_text and "finish_reason=length" in err_text, err_text[:160])
        check("empty.reasoning_only_hint", "추론 내용만 반환" in err_text, err_text[:160])
        check("empty.app_not_stuck_busy", page.evaluate("!window.__jeju.snapshot().busy"))
        page.screenshot(path=str(OUT / "02-empty-reason.png"))

        # ------------------------------------------------------------ 4) reasoning 거부 모델 → 빼고 재시도
        mode["gem"] = "reject_reasoning"
        g0 = len(gemini_calls())
        send(page, "reasoning 파라미터 거부 확인")
        gems = gemini_calls()
        check("param.retried_without_reasoning", len(gems) == g0 + 2, len(gems) - g0)
        check("param.first_had_reasoning", "reasoning" in gems[-2], list(gems[-2].keys()))
        check("param.second_without_reasoning", "reasoning" not in gems[-1], list(gems[-1].keys()))
        msgs = last_msgs(page, 3)
        check("param.answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])
        check("param.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 5) 모바일 390px
        mob = ctx.new_page()
        wire(mob, "mobile")
        mob.set_viewport_size({"width": 390, "height": 844})
        mob.goto(BASE)
        mob.wait_for_function("window.__jeju", timeout=15000)
        mob.wait_for_timeout(500)
        overflow = mob.evaluate("() => ({doc: document.documentElement.scrollWidth, win: window.innerWidth})")
        check("mobile.390_no_horizontal_overflow", overflow["doc"] <= overflow["win"] + 1, overflow)
        mob.screenshot(path=str(OUT / "03-mobile.png"))

        time.sleep(0.4)
        browser.close()

    check("console.no_errors", not errors, errors[:3])
    report["errors"] = errors[:10]
    report["payload_models"] = [p.get("model") for p in payloads]
    (OUT / "report.json").write_text(json.dumps(
        {"report": report, "failures": failures, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + ("ALL PASS" if not failures else "FAILURES: " + " | ".join(failures)))
    print("결과:", OUT / "report.json")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

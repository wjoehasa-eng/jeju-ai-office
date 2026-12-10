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
     · thinking·reasoning·thought 타입 파트는 본문에서 빼고, 본문 텍스트만 사용
  3) 빈 응답 재시도
     · 안전 필터 차단이 아닌 빈 응답이면 finish_reason과 무관하게
       max_tokens 8192 · reasoning.effort "minimal" 로 1회 재시도
     · reasoning 파라미터를 모르는 모델(400)이면 minimal → low → reasoning 제거 순으로
       한 단계씩 낮춰 다시 시도 (PDF 폴백보다 먼저)
  4) 진단 문구 — finish_reason · native=… · provider_error · refusal · 출력/추론 토큰 ·
     "추론 내용만 반환" · "choices 비어 있음"
  5) 안전 필터(content_filter/SAFETY)로 끊긴 빈 응답은 재시도하지 않고 바로 사유 표시
  6) 첨부를 드라이브에서 받지 못하면 회의록 캡션에 "첨부 N개 미전달" 표시
  7) 콘솔/페이지 오류 0건 · 390px 가로 넘침 없음

실행: LD_LIBRARY_PATH=/workspace/.local/libs/usr/lib/x86_64-linux-gnu:\
/workspace/.local/deps/usr/lib/x86_64-linux-gnu python3 test/gemini_empty.py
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
DRIVE_URL = "https://script.google.com/macros/s/TEST-GEM-DRIVE/exec"

errors, failures, report = [], [], {}
payloads = []                      # OpenRouter로 나간 요청 body
drive_gets = []                    # 드라이브 GET 요청
LOCK = threading.Lock()
mode = {"gem": "array_text"}       # 제미나이 목 응답 시나리오
counter = {"n": 0}                 # 한 번의 전송 안에서 몇 번째 제미나이 호출인지

OK_TEXT = "좋습니다. 사진을 보니 이동 동선부터 정리하는 게 좋겠습니다."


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


def last_msgs(page, n=3):
    return page.eval_on_selector_all(
        ".msg-item",
        "els => els.slice(-%d).map(e => ({cls: e.className,"
        " body: (e.querySelector('.msg-body')||{}).innerText||'',"
        " meta: (e.querySelector('.msg-meta')||{}).innerText||'',"
        " err: (e.querySelector('.msg-err')||{}).innerText||''}))" % n)


def err_text(msgs):
    return " / ".join(m["err"] for m in msgs if m["err"])


# ---------------------------------------------------------------- 목 응답 조립
def body_ok(content):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 120}}


def body_empty(finish="stop", native=None, reasoning=None, refusal=None, provider_error=None):
    msg = {"content": ""}
    if reasoning:
        msg["reasoning"] = reasoning
    if refusal:
        msg["refusal"] = refusal
    ch = {"message": msg, "finish_reason": finish}
    if native:
        ch["native_finish_reason"] = native
    if provider_error:
        ch["provider_error"] = provider_error
    return {"choices": [ch],
            "usage": {"prompt_tokens": 1400, "completion_tokens": 4096,
                      "completion_tokens_details": {"reasoning_tokens": 4096}}}


def main():
    img1, img2 = fixtures()
    start_server()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")

        def bad_request(message):
            return {"status": 400, "body": {"error": {"message": message}}}

        def route_openrouter(r):
            body = json.loads(r.request.post_data or "{}")
            with LOCK:
                payloads.append(body)
            model = str(body.get("model", ""))
            is_gem = model.startswith("google/gemini")
            nth = 0
            if is_gem:
                with LOCK:
                    counter["n"] += 1
                    nth = counter["n"]
            scen = mode["gem"]
            effort = (body.get("reasoning") or {}).get("effort")

            if is_gem and scen == "reject_reasoning" and "reasoning" in body:
                r.fulfill(status=400, content_type="application/json", body=json.dumps(bad_request(
                    "reasoning is not supported for this model")["body"]))
                return
            if is_gem and scen == "reject_minimal" and effort == "minimal":
                r.fulfill(status=400, content_type="application/json", body=json.dumps(bad_request(
                    "reasoning.effort minimal is not supported for this model")["body"]))
                return
            if is_gem and scen == "reject_minimal_and_low" and nth >= 2 and "reasoning" in body:
                r.fulfill(status=400, content_type="application/json", body=json.dumps(bad_request(
                    "reasoning.effort is invalid for this model")["body"]))
                return

            out = body_ok("좋습니다. 사진을 보니 이동 동선부터 정리하는 게 좋겠습니다.")
            if is_gem:
                if scen == "array_text":
                    out = {"choices": [{"message": {"content": [
                        {"type": "text", "text": "사진 두 장을 보니 바다와 오름이 함께 있습니다."}]},
                        "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1500, "completion_tokens": 210}}
                elif scen == "thinking_then_text":
                    out = {"choices": [{"message": {"content": [
                        {"type": "thinking", "text": "속마음: 사진 색감부터 보자. "},
                        {"type": "text", "text": "본문은 사진 두 장의 바다와 오름을 근거로 정리했습니다."}]},
                        "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1500, "completion_tokens": 210}}
                elif scen == "length_then_ok":
                    out = body_empty("length", native="MAX_TOKENS", reasoning="사진 속 풍경을 먼저 살펴보자…") if nth == 1 else out
                elif scen == "stop_empty_then_ok":
                    out = body_empty("stop") if nth == 1 else out
                elif scen == "always_empty":
                    out = body_empty("length", native="MAX_TOKENS", reasoning="계속 생각 중…")
                elif scen == "empty_no_choices":
                    out = {"choices": [], "usage": {"prompt_tokens": 1400, "completion_tokens": 0}}
                elif scen == "refusal":
                    out = body_empty("stop", refusal="I can't assist with that request.")
                elif scen == "provider_error_diag":
                    out = body_empty("stop", provider_error={"message": "upstream_timeout"})
                elif scen == "http_error":
                    out = {"error": {"code": 502, "message": "Provider returned error"}}
                elif scen == "safety":
                    out = body_empty("content_filter", native="SAFETY")
                elif scen in ("reject_minimal", "reject_minimal_and_low"):
                    out = body_empty("length", reasoning="생각만 하다 끝남…") if nth == 1 else out
            r.fulfill(status=200, content_type="application/json", body=json.dumps(out))

        def route_drive(r):
            with LOCK:
                drive_gets.append(r.request.url)
            r.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": False, "error": "드라이브에서 파일을 찾을 수 없습니다"}))

        page.route("https://openrouter.ai/**", route_openrouter)
        page.route("https://script.google.com/**", route_drive)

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
        send(page, "사진 두 장 보고 의견 주세요", [img1, img2])
        page.screenshot(path=str(OUT / "01-two-photos-array-content.png"))
        gems = gemini_calls()
        check("payload.gemini_called", len(gems) == g0 + 1, len(gems) - g0)
        g = gems[-1]
        check("payload.max_tokens_present", g.get("max_tokens") == 4096, g.get("max_tokens"))
        check("payload.gemini_reasoning_low", g.get("reasoning") == {"effort": "low"}, g.get("reasoning"))
        parts = (((g.get("messages") or [{}, {}])[1] or {}).get("content") or [])
        kinds = [p.get("type") for p in parts] if isinstance(parts, list) else []
        check("payload.two_images_multimodal", kinds.count("image_url") == 2, kinds)
        oth = other_calls()
        check("payload.other_model_has_max_tokens", bool(oth) and oth[-1].get("max_tokens") == 4096,
              oth[-1].get("max_tokens") if oth else None)
        check("payload.other_model_no_reasoning", bool(oth) and "reasoning" not in oth[-1],
              list(oth[-1].keys()) if oth else None)
        msgs = last_msgs(page)
        bodies = " / ".join(m["body"] for m in msgs)
        check("parse.array_content_used", "사진 두 장을 보니 바다와 오름" in bodies, bodies[:90])
        check("parse.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 2) thinking 파트는 본문에서 제외
        mode["gem"] = "thinking_then_text"
        g0 = len(gemini_calls())
        send(page, "추론 파트 제외 확인")
        gems = gemini_calls()
        msgs = last_msgs(page)
        bodies = " / ".join(m["body"] for m in msgs)
        check("thinking.single_call", len(gems) == g0 + 1, len(gems) - g0)
        check("thinking.body_used", "본문은 사진 두 장의 바다와 오름" in bodies, bodies[:90])
        check("thinking.excluded_from_body", "속마음" not in bodies, bodies[:90])
        check("thinking.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 3) finish_reason=length → 예산 확대 재시도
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
        msgs = last_msgs(page)
        check("retry.answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:30] for m in msgs])
        check("retry.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 4) 안전 필터가 아닌 빈 응답은 finish_reason과 무관하게 재시도
        mode["gem"] = "stop_empty_then_ok"
        g0 = len(gemini_calls())
        send(page, "stop 빈 응답 재시도 확인")
        gems = gemini_calls()
        check("retry.stop_also_retried", len(gems) == g0 + 2, len(gems) - g0)
        check("retry.stop_second_budget", gems[-1].get("max_tokens") == 8192, gems[-1].get("max_tokens"))
        check("retry.stop_second_minimal", gems[-1].get("reasoning") == {"effort": "minimal"}, gems[-1].get("reasoning"))
        msgs = last_msgs(page)
        check("retry.stop_answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])

        # ------------------------------------------------------------ 5) 계속 비면 사유를 남김 (finish_reason·native·토큰·추론만)
        mode["gem"] = "always_empty"
        g0 = len(gemini_calls())
        send(page, "계속 비는 경우")
        gems = gemini_calls()
        check("empty.called_twice", len(gems) == g0 + 2, len(gems) - g0)
        errs = err_text(last_msgs(page))
        check("empty.error_message_shown", bool(errs), errs[:120])
        check("empty.reason_in_message", "빈 응답이 반환되었습니다" in errs and "finish_reason=length" in errs, errs[:180])
        check("empty.native_finish_reason", "native=MAX_TOKENS" in errs, errs[:180])
        check("empty.tokens_reported", "출력 토큰" in errs and "추론" in errs, errs[:180])
        check("empty.reasoning_only_hint", "추론 내용만 반환" in errs, errs[:180])
        check("empty.app_not_stuck_busy", page.evaluate("!window.__jeju.snapshot().busy"))
        page.screenshot(path=str(OUT / "02-empty-reason.png"))

        # ------------------------------------------------------------ 6) choices 비어 있음
        mode["gem"] = "empty_no_choices"
        send(page, "choices 가 빈 경우")
        errs = err_text(last_msgs(page))
        check("diag.no_choices", "choices 비어 있음" in errs, errs[:180])

        # ------------------------------------------------------------ 7) refusal 진단
        mode["gem"] = "refusal"
        g0 = len(gemini_calls())
        send(page, "거절 응답 진단")
        gems = gemini_calls()
        errs = err_text(last_msgs(page))
        check("diag.refusal_retried_once", len(gems) == g0 + 2, len(gems) - g0)
        check("diag.refusal_shown", "refusal:" in errs and "assist" in errs, errs[:180])

        # ------------------------------------------------------------ 8) provider_error 진단
        mode["gem"] = "provider_error_diag"
        send(page, "프로바이더 오류 진단")
        errs = err_text(last_msgs(page))
        check("diag.provider_error", "provider_error:" in errs and "upstream_timeout" in errs, errs[:180])

        # ------------------------------------------------------------ 9) HTTP 502 오류 문구
        mode["gem"] = "http_error"
        send(page, "프로바이더 502")
        errs = err_text(last_msgs(page))
        check("diag.http_error_message", "Provider returned error" in errs, errs[:180])

        # ------------------------------------------------------------ 10) 안전 필터 차단 → 재시도 없음
        mode["gem"] = "safety"
        g0 = len(gemini_calls())
        send(page, "안전 필터 확인")
        gems = gemini_calls()
        errs = err_text(last_msgs(page))
        check("safety.no_retry", len(gems) == g0 + 1, len(gems) - g0)
        check("safety.reason_shown", "finish_reason=content_filter" in errs and "native=SAFETY" in errs, errs[:180])
        page.screenshot(path=str(OUT / "03-safety-stop.png"))

        # ------------------------------------------------------------ 11) reasoning 거부 → 빼고 재시도
        mode["gem"] = "reject_reasoning"
        g0 = len(gemini_calls())
        send(page, "reasoning 파라미터 거부 확인")
        gems = gemini_calls()
        check("param.retried_without_reasoning", len(gems) == g0 + 2, len(gems) - g0)
        check("param.first_had_reasoning", "reasoning" in gems[-2], list(gems[-2].keys()))
        check("param.second_without_reasoning", "reasoning" not in gems[-1], list(gems[-1].keys()))
        msgs = last_msgs(page)
        check("param.answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])
        check("param.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 12) minimal 거부 → low 로 하향
        mode["gem"] = "reject_minimal"
        g0 = len(gemini_calls())
        send(page, "minimal 거부 → low")
        gems = gemini_calls()[g0:]
        check("ladder.minimal_to_low_calls", len(gems) == 3, len(gems))
        check("ladder.second_minimal", gems[1].get("reasoning") == {"effort": "minimal"} and gems[1].get("max_tokens") == 8192,
              (gems[1].get("reasoning"), gems[1].get("max_tokens")))
        check("ladder.third_low", gems[2].get("reasoning") == {"effort": "low"}, gems[2].get("reasoning"))
        msgs = last_msgs(page)
        check("ladder.answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])
        check("ladder.no_error_bubble", all(not m["err"] for m in msgs), [m["err"] for m in msgs])

        # ------------------------------------------------------------ 13) minimal·low 모두 거부 → reasoning 제거
        mode["gem"] = "reject_minimal_and_low"
        g0 = len(gemini_calls())
        send(page, "minimal·low 거부 → 제거")
        gems = gemini_calls()[g0:]
        check("ladder.removed_calls", len(gems) == 4, len(gems))
        check("ladder.last_without_reasoning", "reasoning" not in gems[-1], list(gems[-1].keys()))
        msgs = last_msgs(page)
        check("ladder.removed_answer_recorded", any("좋습니다" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])

        # ------------------------------------------------------------ 14) 드라이브에서 못 받은 첨부 → 캡션에 표시
        mode["gem"] = "array_text"
        seeded = page.evaluate("""(args) => {
            const [key, driveUrl] = args;
            const s = JSON.parse(localStorage.getItem(key) || "{}");
            s.driveUrl = driveUrl;
            const ag = (s.agendas || []).find(a => a.id === s.activeAgendaId) || (s.agendas || [])[0];
            ag.files = ag.files || [];
            ag.files.push({ id: "skip-file-1", name: "사라진사진.png", kind: "image", bytes: 2048,
                            mime: "image/png", driveFileId: "SKIP-GONE", w: 1280, h: 900 });
            localStorage.setItem(key, JSON.stringify(s));
            return { agenda: ag.title, files: ag.files.length };
        }""", [STORAGE_KEY, DRIVE_URL])
        check("skip.seeded_attachment", seeded["files"] == 1, seeded)
        page.reload()
        page.wait_for_function("window.__jeju", timeout=15000)
        page.wait_for_timeout(600)
        d0 = len(drive_gets)
        send(page, "사라진 사진이 있는 안건")
        msgs = last_msgs(page)
        metas = " / ".join(m["meta"] for m in msgs)
        check("skip.drive_get_attempted", len(drive_gets) > d0, len(drive_gets) - d0)
        check("skip.caption_flag", "첨부 1개 미전달" in metas, metas[:160])
        check("skip.answer_recorded", any("바다와 오름" in m["body"] for m in msgs), [m["body"][:24] for m in msgs])
        page.screenshot(path=str(OUT / "04-skipped-attachment-caption.png"))

        # ------------------------------------------------------------ 15) 모바일 390px
        mob = ctx.new_page()
        wire(mob, "mobile")
        mob.set_viewport_size({"width": 390, "height": 844})
        mob.goto(BASE)
        mob.wait_for_function("window.__jeju", timeout=15000)
        mob.wait_for_timeout(500)
        overflow = mob.evaluate("() => ({doc: document.documentElement.scrollWidth, win: window.innerWidth})")
        check("mobile.390_no_horizontal_overflow", overflow["doc"] <= overflow["win"] + 1, overflow)
        mob.screenshot(path=str(OUT / "05-mobile.png"))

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

"""
제주 AI 비서실 — 📎 파일 첨부 기능 검증 (Playwright)
================================================================================
로컬 서버로 앱을 띄우고 OpenRouter 호출은 route 목으로 가로채, 실제 요청 payload까지 확인합니다.

  1) 채팅 입력창 📎 버튼 — 사진(PNG) · 텍스트(txt) · PDF 다중 첨부
     · 칩 미리보기(썸네일/아이콘·파일명·용량), × 삭제
     · 사진 자동 축소(긴 변 1280px 이하 · JPEG) 확인
  2) 클립보드 이미지 붙여넣기(paste) · 드래그&드롭(drop)
  3) 텍스트 없이 첨부만 전송 → 기본 안내 지시문으로 전송, 말풍선에 첨부 렌더
  4) OpenRouter 요청 payload
     · user content = [{type:text}, {type:image_url}, {type:file}]
     · 텍스트 파일 내용이 [첨부 파일: …] 형태로 포함
     · 이미지/PDF가 없는 일반 메시지는 기존 문자열 포맷 유지
  5) 새 안건 모달 📎 참고 파일 첨부 → 안건에 저장 · 첫 화면 표시 · 첫 회의 payload 포함
  6) 용량 가드 — 단일/메시지/안건 합계 초과 시 토스트로 거절
  7) 모바일 390px 가로 넘침 없음 · 콘솔/페이지 오류 0건

실행: LD_LIBRARY_PATH=/workspace/.local/libs/usr/lib/x86_64-linux-gnu:\
/workspace/.local/deps/usr/lib/x86_64-linux-gnu python3 test/attachments.py
결과: verification/2026-12-10-attachments/report.json + 화면 캡처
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
OUT = pathlib.Path(os.environ.get("JEJU_ATT_OUT") or (ROOT / "verification" / "2026-12-10-attachments"))
FIX = OUT / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)
FIX.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_ATT_PORT", "8813"))
BASE = f"http://127.0.0.1:{PORT}/index.html"
STORAGE_KEY = "jeju-ai-office/hanji-toss-v2"

errors, failures, report = [], [], {}
payloads = []          # OpenRouter로 나간 요청 body
LOCK = threading.Lock()


def make_fixtures():
    """사진(큰 PNG) · 텍스트 · PDF(작은 것/큰 것) 테스트 파일을 만듭니다."""
    big = FIX / "jeju-hallasan.png"
    img = Image.new("RGB", (2600, 1600), (32, 64, 96))
    for x in range(0, 2600, 40):
        for y in range(0, 1600, 40):
            img.putpixel((x, y), ((x * 7) % 256, (y * 5) % 256, 180))
    img.save(big)

    (FIX / "meeting-notes.txt").write_text(
        "제주 비서실 회의 메모\n"
        "- 이번 주 안건: 희윤이 겨울 방학 계획\n"
        "- 예산: 30만원 이내\n"
        "- 후보: 스케이트장, 제주 항공우주박물관, 집 근처 과학관\n"
        "- 결정 기준: 이동 30분 이내 · 아이가 스스로 고를 수 있는 선택지 2개\n",
        encoding="utf-8",
    )

    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
        b"4 0 obj<</Length 74>>stream\nBT /F1 14 Tf 24 120 Td (Jeju AI Office - PDF attachment test) Tj ET\nendstream endobj\n"
        b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
        b"trailer<</Root 1 0 R/Size 6>>\n%%EOF\n"
    )
    (FIX / "reference.pdf").write_bytes(pdf)
    # 용량 가드용 큰 PDF (약 700KB)
    (FIX / "big-700k.pdf").write_bytes(pdf + b"%" * (700 * 1024))
    (FIX / "half-300k.pdf").write_bytes(pdf + b"%" * (300 * 1024))


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split("?")[0].startswith("/__payloads"):
            body = json.dumps(payloads, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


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
        # 같은 폴더의 bg-day/sunset/night.(png|jpg) 자동 탐색 404 는 기존 동작
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        # PDF 미지원 폴백 테스트가 의도적으로 돌린 400 응답
        if txt.startswith("Failed to load resource: the server responded with a status of 400"):
            return
        errors.append(f"[{tag}.console] {txt}")

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": str(extra)}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


def att(page):
    return page.evaluate("window.__jeju.attachments()")


def clear_overlays(page):
    """전송 뒤 피클 수동 브릿지 창·스크림이 떠 있어도 다음 조작이 막히지 않게 닫습니다."""
    page.wait_for_timeout(700)
    for _ in range(6):
        if page.is_visible("#scrim.open") or page.is_visible("#attViewer.open"):
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            if page.is_visible("#scrim.open"):
                page.evaluate("document.getElementById('scrim').click()")
                page.wait_for_timeout(250)
        else:
            break


def chips(page, which="cmd"):
    sel = "#cmdAttStrip .att-pill" if which == "cmd" else "#newAgAttStrip .att-pill"
    return page.eval_on_selector_all(sel, "els => els.map(e => e.innerText)")


def wait_chips(page, n, which="cmd"):
    sel = "#cmdAttStrip .att-pill" if which == "cmd" else "#newAgAttStrip .att-pill"
    page.wait_for_function(
        f"document.querySelectorAll('{sel}').length === {n}", timeout=8000
    ) if n else page.wait_for_timeout(200)


def main():
    make_fixtures()
    start_server()
    fail_files = {"on": False}      # 모델이 PDF 파일 파트를 거절하는 상황 재연
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")

        # ------------------------------------------------------------ OpenRouter 목
        def route_openrouter(r):
            body = json.loads(r.request.post_data or "{}")
            with LOCK:
                payloads.append(body)
            try:
                user = (body.get("messages") or [{}, {}])[1]
                parts = user.get("content") if isinstance(user.get("content"), list) else []
            except Exception:
                parts = []
            if fail_files["on"] and any(p.get("type") == "file" for p in parts):
                r.fulfill(status=400, content_type="application/json", body=json.dumps({
                    "error": {"message": "No endpoints found that support the provided file input"}
                }))
                return
            r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "choices": [{"message": {"content": "첨부 자료를 확인했습니다. 회의 메모 기준으로 정리하면 좋겠습니다."}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 120}
            }))

        page.route("https://openrouter.ai/**", route_openrouter)

        page.goto(BASE)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')", timeout=10000)
        page.wait_for_timeout(400)

        # 테스트용 OpenRouter 키 주입 (설정 화면에서 실제로 저장)
        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inApiKey", "test-key")
        page.click("#btnSaveApi")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        saved = page.evaluate("(k) => JSON.parse(localStorage.getItem(k) || '{}').apiKey", STORAGE_KEY)
        check("setup.api_key_saved", saved == "test-key", str(saved))

        check("composer.attach_button_visible",
              page.is_visible("#btnAttach") and page.inner_text("#btnAttach").strip() == "📎")
        check("composer.agenda_open", page.evaluate("!!window.__jeju.snapshot().activeAgendaId"),
              page.evaluate("window.__jeju.snapshot().activeAgendaId"))

        # ---------------------------------------------------------------- 0) 첨부 없는 일반 메시지는 기존 문자열 포맷
        page.fill("#cmdInput", "첨부 없이 간단히 의견만 주세요")
        page.click("#btnSend")
        page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=20000)
        page.wait_for_timeout(1200)
        plain_content = ((payloads[0].get("messages") or [{}, {}])[1] or {}).get("content") if payloads else None
        check("payload.plain_message_stays_string", isinstance(plain_content, str) and "첨부 없이" in plain_content,
              str(type(plain_content)))
        clear_overlays(page)

        # ---------------------------------------------------------------- 1) 다중 첨부
        page.set_input_files("#attInput", [str(FIX / "jeju-hallasan.png"), str(FIX / "meeting-notes.txt"), str(FIX / "reference.pdf")])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 3", timeout=15000)
        a1 = att(page)
        kinds = sorted(f["kind"] for f in a1["pending"])
        check("attach.three_files", len(a1["pending"]) == 3, json.dumps(a1["pending"], ensure_ascii=False))
        check("attach.kinds", kinds == ["image", "pdf", "text"], kinds)

        chip_text = " | ".join(chips(page))
        check("attach.chips_show_name_size", all(x in chip_text for x in ["jeju-hallasan.png", "meeting-notes.txt", "reference.pdf"]) and "KB" in chip_text, chip_text)

        thumb = page.eval_on_selector("#cmdAttStrip .att-pill img",
                                      "e => ({w: e.naturalWidth, h: e.naturalHeight, src: e.src.slice(0, 22)})")
        check("attach.image_resized_1280", max(thumb["w"], thumb["h"]) <= 1280 and min(thumb["w"], thumb["h"]) > 0,
              f"{thumb['w']}x{thumb['h']}")
        check("attach.image_jpeg_dataurl", thumb["src"].startswith("data:image/jpeg"), thumb["src"])
        page.screenshot(path=str(OUT / "01-composer-chips.png"))

        # 이미지 확대 보기 (칩 클릭)
        page.click("#cmdAttStrip .att-pill:nth-child(1)")
        page.wait_for_selector("#attViewer.open")
        check("attach.chip_opens_viewer", page.is_visible("#attViewerBody img"))
        page.screenshot(path=str(OUT / "02-viewer-image.png"))
        page.click("#btnAttViewerClose")
        page.wait_for_timeout(150)
        page.click("#cmdAttStrip .att-pill:nth-child(3)")
        page.wait_for_selector("#attViewer.open")
        check("attach.pdf_viewer_opens", page.is_visible("#attViewerBody iframe"))
        page.screenshot(path=str(OUT / "02b-viewer-pdf.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # × 삭제 후 다시 붙이기
        page.click("#cmdAttStrip .att-pill:nth-child(2) .att-x")
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 2", timeout=5000)
        check("attach.remove_chip", len(att(page)["pending"]) == 2)
        page.set_input_files("#attInput", [str(FIX / "meeting-notes.txt")])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 3", timeout=10000)

        # ---------------------------------------------------------------- 2) 붙여넣기
        page.evaluate("""async () => {
          const cv = document.createElement('canvas'); cv.width = 640; cv.height = 420;
          const x = cv.getContext('2d'); x.fillStyle = '#e5ac53'; x.fillRect(0, 0, 640, 420);
          x.fillStyle = '#0f141b'; x.font = '48px sans-serif'; x.fillText('paste', 40, 240);
          const blob = await new Promise(r => cv.toBlob(r, 'image/png'));
          const file = new File([blob], 'image.png', { type: 'image/png' });
          const dt = new DataTransfer(); dt.items.add(file);
          document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
        }""")
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 4", timeout=10000)
        pasted = [f["name"] for f in att(page)["pending"] if f["name"].startswith("붙여넣기")]
        check("attach.paste_image", len(pasted) == 1, pasted)
        page.click("#cmdAttStrip .att-pill:nth-child(4) .att-x")
        page.wait_for_timeout(200)

        # ---------------------------------------------------------------- 3) 드래그&드롭
        page.evaluate("""(name) => {
          const dt = new DataTransfer();
          dt.items.add(new File(['드롭한 메모\\n두 번째 줄'], name, { type: 'text/plain' }));
          const bar = document.querySelector('.cmd-bar');
          bar.dispatchEvent(new DragEvent('dragenter', { dataTransfer: dt, bubbles: true, cancelable: true }));
          bar.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
        }""", "drop-note.txt")
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 4", timeout=10000)
        dropped = [f for f in att(page)["pending"] if f["name"] == "drop-note.txt"]
        check("attach.drag_drop", len(dropped) == 1, json.dumps(dropped, ensure_ascii=False))
        page.click("#cmdAttStrip .att-pill:nth-child(4) .att-x")
        page.wait_for_timeout(200)

        check("attach.drop_visual_reset", page.eval_on_selector(".cmd-bar", "e => !e.classList.contains('dragover')"))

        # ---------------------------------------------------------------- 4) 첨부만 전송
        before = len(payloads)
        page.click("#btnSend")
        page.wait_for_function(f"window.__jeju && document.querySelectorAll('.msg-item.director .msg-atts').length >= 1", timeout=20000)
        page.wait_for_timeout(2500)
        director = page.eval_on_selector_all(".msg-item.director", "els => { const e = els[els.length - 1]; return {body: e.querySelector('.msg-body').innerText, atts: e.querySelectorAll('.msg-atts > *').length, img: !!e.querySelector('.msg-atts img'), file: e.querySelectorAll('.msg-att-file').length, txt: e.querySelectorAll('.msg-att-txt').length}; }")
        check("send.default_directive_when_attachment_only", "첨부한 자료 3개" in director["body"] and "의견을 주세요" in director["body"], director["body"][:80])
        check("send.bubble_renders_attachments", director["img"] and director["file"] >= 1 and director["txt"] >= 1,
              json.dumps(director, ensure_ascii=False))
        check("send.pending_cleared", len(att(page)["pending"]) == 0)
        check("send.message_files_saved",
              any(len(m["files"]) == 3 for m in att(page)["messageFiles"] if m["sender"] == "director"),
              json.dumps(att(page)["messageFiles"], ensure_ascii=False)[:160])
        page.screenshot(path=str(OUT / "03-sent-bubble.png"))
        clear_overlays(page)

        with LOCK:
            sent = payloads[before:]
        check("payload.called", len(sent) >= 1, f"{len(sent)} calls")
        body = sent[0] if sent else {}
        user = (body.get("messages") or [{}, {}])[1] if body.get("messages") else {}
        content = user.get("content")
        parts = content if isinstance(content, list) else []
        types = [p.get("type") for p in parts]
        text_part = next((p["text"] for p in parts if p.get("type") == "text"), "")
        check("payload.multimodal_array", isinstance(content, list), str(type(content)))
        check("payload.parts_types", types[:1] == ["text"] and "image_url" in types and "file" in types, types)
        check("payload.text_file_inlined", "[첨부 파일: meeting-notes.txt]" in text_part and "희윤이 겨울 방학 계획" in text_part,
              text_part[text_part.find("[첨부 파일"):][:90])
        img_part = next((p for p in parts if p.get("type") == "image_url"), {})
        check("payload.image_dataurl", str(img_part.get("image_url", {}).get("url", "")).startswith("data:image/jpeg;base64,"))
        file_part = next((p for p in parts if p.get("type") == "file"), {})
        check("payload.pdf_file_part",
              file_part.get("file", {}).get("filename") == "reference.pdf"
              and str(file_part.get("file", {}).get("file_data", "")).startswith("data:application/pdf;base64,"),
              json.dumps({k: (v[:40] if isinstance(v, str) else v) for k, v in (file_part.get("file") or {}).items()}, ensure_ascii=False))

        # ---------------------------------------------------------------- 7) 새 안건 모달 첨부
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open")
        page.click("#btnOpenNewAgenda")
        page.wait_for_selector("#modalNewAgenda.open")
        page.fill("#inNewAgTitle", "겨울 방학 아이 일정 정리")
        page.fill("#inNewAgCtx", "첨부한 메모와 참고 PDF를 기준으로 정리해 주세요.")
        page.click("#modalNewAgenda [data-quick-pick='external']")
        page.wait_for_timeout(200)
        page.set_input_files("#newAgAttInput", [str(FIX / "meeting-notes.txt"), str(FIX / "reference.pdf"), str(FIX / "jeju-hallasan.png")])
        page.wait_for_function("document.querySelectorAll('#newAgAttStrip .att-pill').length === 3", timeout=15000)
        check("newagenda.chips", len(att(page)["newAgenda"]) == 3, json.dumps(att(page)["newAgenda"], ensure_ascii=False))
        page.screenshot(path=str(OUT / "04-new-agenda-attach.png"))
        page.click("#btnCreateAgenda")
        page.wait_for_timeout(700)
        a2 = att(page)
        check("newagenda.saved_to_agenda", len(a2["agendaFiles"]) == 3, json.dumps(a2["agendaFiles"], ensure_ascii=False))
        check("newagenda.cleared_pending", len(a2["newAgenda"]) == 0)
        check("newagenda.files_row_visible", page.is_visible("#agFilesMount .ag-files"),
              page.inner_text("#agFilesMount")[:80])
        page.screenshot(path=str(OUT / "05-agenda-files-row.png"))

        # 첫 회의(첨부 없는 지시)에도 안건 참고 파일이 payload에 실리는지
        before3 = len(payloads)
        page.fill("#cmdInput", "안건 자료를 보고 첫 의견을 주세요")
        page.click("#btnSend")
        page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=25000)
        page.wait_for_timeout(1200)
        clear_overlays(page)
        with LOCK:
            first_meeting = payloads[before3:]
        fm_content = ((first_meeting[0].get("messages") or [{}, {}])[1] or {}).get("content") if first_meeting else None
        fm_parts = fm_content if isinstance(fm_content, list) else []
        fm_types = [p.get("type") for p in fm_parts]
        fm_text = next((p["text"] for p in fm_parts if p.get("type") == "text"), "")
        check("newagenda.first_meeting_multimodal", "image_url" in fm_types and "file" in fm_types, fm_types)
        check("newagenda.first_meeting_prompt", "# 안건 참고 파일" in fm_text and "[첨부 파일: meeting-notes.txt]" in fm_text,
              fm_text[fm_text.find("# 안건 참고 파일"):][:80])

        # 안건 자료 빼기 — 두 번 눌러 확인
        page.click("#agFilesMount [data-agfdel='1']")
        page.wait_for_timeout(300)
        check("newagenda.delete_needs_second_click", len(att(page)["agendaFiles"]) == 3)
        page.click("#agFilesMount [data-agfdel='1']")
        page.wait_for_timeout(400)
        check("newagenda.delete_agenda_file", len(att(page)["agendaFiles"]) == 2,
              json.dumps(att(page)["agendaFiles"], ensure_ascii=False))
        page.screenshot(path=str(OUT / "05b-agenda-file-deleted.png"))

        # ---------------------------------------------------------------- 6) 용량 가드
        n0 = len(att(page)["pending"])
        page.set_input_files("#attInput", [str(FIX / "big-700k.pdf")])
        page.wait_for_timeout(1500)
        check("guard.rejects_oversized_single", len(att(page)["pending"]) == n0, f"{len(att(page)['pending'])} vs {n0}")
        check("guard.toast_shown", page.is_visible("#toast.show"), page.inner_text("#toast"))

        page.set_input_files("#attInput", [str(FIX / "half-300k.pdf")])
        page.wait_for_timeout(1200)
        n1 = len(att(page)["pending"])
        check("guard.accepts_300k", n1 == n0 + 1, f"{n1} vs {n0 + 1}")
        page.set_input_files("#attInput", [str(FIX / "half-300k.pdf")])
        page.wait_for_timeout(1500)
        check("guard.rejects_message_total_over_450k", len(att(page)["pending"]) == n1, f"{len(att(page)['pending'])} vs {n1}")
        page.eval_on_selector_all("#cmdAttStrip .att-x", "els => els.forEach(e => e.click())")
        page.wait_for_timeout(300)

        # ---------------------------------------------------------------- 8) PDF 미지원 모델 폴백
        fail_files["on"] = True
        before_pdf = len(payloads)
        page.set_input_files("#attInput", [str(FIX / "reference.pdf")])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 1", timeout=15000)
        page.click("#btnSend")
        page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=25000)
        page.wait_for_timeout(1200)
        clear_overlays(page)
        with LOCK:
            pdf_calls = payloads[before_pdf:]
        fail_files["on"] = False
        first_parts = (((pdf_calls[0].get("messages") or [{}, {}])[1] or {}).get("content") or []) if pdf_calls else []
        second_parts = (((pdf_calls[1].get("messages") or [{}, {}])[1] or {}).get("content") or []) if len(pdf_calls) > 1 else []
        second_text = next((p["text"] for p in second_parts if p.get("type") == "text"), "") if isinstance(second_parts, list) else ""
        check("fallback.first_try_has_pdf", isinstance(first_parts, list) and any(p.get("type") == "file" for p in first_parts),
              len(pdf_calls))
        check("fallback.retry_without_pdf", isinstance(second_parts, list) and second_parts
              and not any(p.get("type") == "file" for p in second_parts) and "PDF 파일을 직접 읽지 못해" in second_text,
              [p.get("type") for p in second_parts] if isinstance(second_parts, list) else second_parts)
        check("fallback.answer_recorded", page.evaluate("document.querySelectorAll('.msg-item .msg-body').length") > 0)
        page.eval_on_selector_all("#cmdAttStrip .att-x", "els => els.forEach(e => e.click())")
        page.wait_for_timeout(300)

        # ---------------------------------------------------------------- 9) 기존 기능 회귀(핵심)        check("regression.empty_composer_when_disabled", page.eval_on_selector("#cmdInput", "e => !e.disabled"))
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open .ag-item")
        check("regression.agenda_drawer", page.eval_on_selector_all("#drawerAgenda .ag-item", "els => els.length") >= 2)
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.screenshot(path=str(OUT / "06-desktop-done.png"))

        # ---------------------------------------------------------------- 8) 모바일 390px
        mob = ctx.new_page()
        wire(mob, "mobile")
        mob.set_viewport_size({"width": 390, "height": 844})
        mob.goto(BASE)
        mob.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')", timeout=10000)
        mob.wait_for_timeout(400)
        mob.set_input_files("#attInput", [str(FIX / "jeju-hallasan.png"), str(FIX / "meeting-notes.txt"), str(FIX / "reference.pdf")])
        mob.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 3", timeout=15000)
        mob.wait_for_timeout(300)
        overflow = mob.evaluate("() => ({doc: document.documentElement.scrollWidth, win: window.innerWidth, bar: document.querySelector('.cmd-bar').scrollWidth, barW: document.querySelector('.cmd-bar').clientWidth})")
        check("mobile.390_no_horizontal_overflow", overflow["doc"] <= overflow["win"] + 1 and overflow["bar"] <= overflow["barW"] + 1,
              json.dumps(overflow))
        mob.screenshot(path=str(OUT / "07-mobile-390.png"))
        mob.click("#cmdAttStrip .att-pill:nth-child(3)")
        mob.wait_for_selector("#attViewer.open")
        mob.wait_for_timeout(300)
        check("mobile.viewer_fits", mob.evaluate("document.getElementById('attViewerBody').getBoundingClientRect().width <= window.innerWidth"))
        check("mobile.pdf_viewer_blob_link", mob.evaluate("(() => { const f = document.querySelector('#attViewerBody iframe'); const a = document.getElementById('attViewerOpen'); return !!f && f.getAttribute('src').startsWith('blob:') && !a.hidden && a.href.startsWith('blob:'); })()"))
        mob.screenshot(path=str(OUT / "08-mobile-viewer.png"))

        check("console.no_errors", not errors, " | ".join(errors[:3]))
        browser.close()

    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + ("ALL PASS" if not failures else f"FAILURES ({len(failures)}): " + " ; ".join(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

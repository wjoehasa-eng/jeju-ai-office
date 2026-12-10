"""
제주 AI 비서실 — ☁️ 구글 드라이브 대용량 첨부 검증 (Playwright)
================================================================================
Apps Script 웹앱(DriveBridge.gs)은 route 목으로, OpenRouter도 route 목으로 가로채
드라이브 저장소 연결부터 업로드·AI 멀티모달 전달·미리보기·삭제·폴백까지 확인합니다.

  1) 설정 → ☁️ 드라이브 첨부 저장소: URL 저장 · 연결 테스트(ping)
  2) 드라이브 연결 시 620KB를 넘는 PDF(약 900KB) 첨부가 허용됨
  3) 전송 시 upload 액션으로 base64 업로드 → 안건 문서에는 driveFileId·viewUrl·thumb만
     (localStorage/Firestore로 가는 문서에 본문 base64가 남지 않음)
  4) AI 호출 때 doGet?id= 로 받아 image_url·file 파트로 전달
  5) 미리보기(사진·PDF)가 드라이브에서 불러와짐 · 안건 자료 빼기 → delete 액션
  6) 드라이브 연결 해제 시 기존 620KB 방식으로 폴백
  7) 콘솔/페이지 오류 0건 · 390px 가로 넘침 없음

실행: LD_LIBRARY_PATH=... python3 test/drive_attachments.py
결과: verification/2026-12-10-drive/report.json + 화면 캡처
"""
import functools
import json
import os
import pathlib
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_DRV_OUT") or (ROOT / "verification" / "2026-12-10-drive"))
FIX = OUT / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)
FIX.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_DRV_PORT", "8831"))
BASE = f"http://127.0.0.1:{PORT}/index.html"
STORAGE_KEY = "jeju-ai-office/hanji-toss-v2"
FAKE_EXEC = "https://script.google.com/macros/s/TEST-DRIVE-BRIDGE/exec"

errors, failures, report = [], [], {}
drv = {"files": {}, "uploads": [], "deletes": [], "gets": [], "pings": 0}
ai_payloads = []
LOCK = threading.Lock()


def fixtures():
    img = FIX / "drive-photo.png"
    if not img.exists():
        im = Image.new("RGB", (1600, 1200), (26, 62, 96))
        for x in range(0, 1600, 40):
            for y in range(0, 1200, 40):
                im.putpixel((x, y), ((x * 5) % 256, (y * 3) % 256, 170))
        im.save(img)
    pdf = FIX / "drive-big-guide.pdf"
    if not pdf.exists():
        head = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]>>endobj>\n"
                b"trailer<</Root 1 0 R/Size 4>>\n%%EOF\n")
        pdf.write_bytes(head + b"%" * (900 * 1024))
    memo = FIX / "drive-memo.txt"
    if not memo.exists():
        memo.write_text("드라이브 첨부 확인용 메모\n두 번째 줄입니다.\n", encoding="utf-8")
    return img, pdf, memo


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
        if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(f"[{tag}.console] {m.text}")
    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": str(extra)}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


def clear_overlays(page):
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


def att(page):
    return page.evaluate("window.__jeju.attachments()")


def wait_until(fn, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def main():
    img, pdf, memo = fixtures()
    start_server()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")

        # ------------------------------------------------------------ Apps Script 목 (DriveBridge.gs)
        def route_drive(r):
            url = urlparse(r.request.url)
            q = parse_qs(url.query)
            if r.request.method == "POST":
                body = json.loads(r.request.post_data or "{}")
                action = body.get("action")
                if action == "upload":
                    b64 = str(body.get("base64") or "")
                    if b64.startswith("data:") and "," in b64:
                        b64 = b64.split(",", 1)[1]
                    fid = "drv-%d" % (len(drv["files"]) + 1)
                    mime = body.get("mimeType") or "application/octet-stream"
                    with LOCK:
                        drv["uploads"].append({"name": body.get("name"), "mime": mime,
                                               "bytes": int(len(b64) * 0.75),
                                               "agendaId": body.get("agendaId", "")})
                        drv["files"][fid] = {"base64": b64, "mime": mime, "name": body.get("name")}
                    r.fulfill(status=200, content_type="application/json", body=json.dumps({
                        "ok": True, "fileId": fid, "name": body.get("name"), "mimeType": mime,
                        "size": int(len(b64) * 0.75),
                        "viewUrl": "https://drive.google.com/file/d/%s/view" % fid}))
                    return
                if action == "delete":
                    with LOCK:
                        drv["deletes"].append(body.get("fileId"))
                        drv["files"].pop(body.get("fileId"), None)
                    r.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "fileId": body.get("fileId"), "trashed": True}))
                    return
                if action == "ping":
                    with LOCK:
                        drv["pings"] += 1
                    r.fulfill(status=200, content_type="application/json", body=json.dumps({
                        "ok": True, "version": 1, "folder": "제주AI비서실_첨부파일",
                        "count": len(drv["files"]), "maxMb": 20}))
                    return
                r.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "알 수 없는 action"}))
                return
            # GET: ?action=ping / ?id=
            if q.get("action", [""])[0] == "ping":
                with LOCK:
                    drv["pings"] += 1
                r.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "ok": True, "version": 1, "folder": "제주AI비서실_첨부파일",
                    "count": len(drv["files"]), "maxMb": 20}))
                return
            fid = q.get("id", [""])[0]
            with LOCK:
                drv["gets"].append(fid)
                f = drv["files"].get(fid)
            if not f:
                r.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "그 파일을 찾지 못했습니다"}))
                return
            r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "ok": True, "fileId": fid, "name": f["name"], "mimeType": f["mime"],
                "size": int(len(f["base64"]) * 0.75), "base64": f["base64"]}))

        def route_openrouter(r):
            body = json.loads(r.request.post_data or "{}")
            with LOCK:
                ai_payloads.append(body)
            r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "choices": [{"message": {"content": "첨부 자료를 드라이브에서 받아 확인했습니다."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1200, "completion_tokens": 140}}))

        page.route("https://script.google.com/**", route_drive)
        page.route("https://openrouter.ai/**", route_openrouter)

        page.goto(BASE)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("window.__jeju && document.getElementById('hdrCount').textContent.includes('참석')", timeout=15000)
        page.wait_for_timeout(400)

        # ------------------------------------------------------------ 1) 설정: API 키 + 드라이브 URL
        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inApiKey", "test-key")
        page.click("#btnSaveApi")
        page.fill("#inDriveUrl", FAKE_EXEC)
        page.click("#btnSaveDrive")
        page.wait_for_timeout(300)
        check("settings.drive_ready", page.evaluate("window.__jeju.drive().ready"))
        check("settings.drive_badge", "연결됨" in page.inner_text("#driveBadge"), page.inner_text("#driveBadge"))
        page.screenshot(path=str(OUT / "01-settings-drive.png"))

        page.click("#btnDriveTest")
        wait_until(lambda: "연결 성공" in page.inner_text("#driveMsg"), 15)
        check("settings.ping_ok", "연결 성공" in page.inner_text("#driveMsg"), page.inner_text("#driveMsg"))
        check("settings.ping_called", drv["pings"] >= 1, drv["pings"])
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)

        # ------------------------------------------------------------ 2) 900KB PDF 첨부 허용
        page.set_input_files("#attInput", [str(pdf), str(img)])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 2", timeout=30000)
        pend = att(page)["pending"]
        check("attach.big_pdf_allowed", len(pend) == 2, json.dumps(pend, ensure_ascii=False))
        check("attach.no_upload_before_send", not drv["uploads"], len(drv["uploads"]))
        page.screenshot(path=str(OUT / "02-big-pdf-chip.png"))

        # ------------------------------------------------------------ 3) 전송 → 드라이브 업로드
        page.fill("#cmdInput", "이 자료들 보고 정리해 주세요")
        page.click("#btnSend")
        wait_until(lambda: len(ai_payloads) >= 2 and len(drv["uploads"]) >= 2, 60)
        page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=60000)
        page.wait_for_timeout(1900)
        clear_overlays(page)
        page.screenshot(path=str(OUT / "03-after-send.png"))

        check("upload.two_files", len(drv["uploads"]) == 2, [u["name"] for u in drv["uploads"]])
        pdf_up = next((u for u in drv["uploads"] if u["mime"] == "application/pdf"), None)
        check("upload.pdf_is_big", pdf_up is not None and pdf_up["bytes"] > 900 * 1024, pdf_up and pdf_up["bytes"])
        check("upload.agenda_id_included", bool(pdf_up and pdf_up["agendaId"]), pdf_up and pdf_up["agendaId"])

        files = att(page)["messageFiles"]
        recs = files[0]["files"] if files else []
        check("save.message_has_two", len(recs) == 2, recs)
        check("save.drive_ids_saved", all(r["driveFileId"] for r in recs), [r.get("driveFileId") for r in recs])
        check("save.no_inline_data", all(not r["hasData"] for r in recs), recs)
        check("save.image_thumb_saved", any(r["kind"] == "image" and r["hasThumb"] for r in recs), recs)

        stored = page.evaluate("(k) => localStorage.getItem(k)", STORAGE_KEY)
        check("save.state_doc_small", len(stored) < 320 * 1024, f"{round(len(stored)/1024)}KB")
        rec_state = page.evaluate("""(k) => {
          const s = JSON.parse(localStorage.getItem(k));
          const ag = s.agendas.find(a => a.id === s.activeAgendaId) || s.agendas[0];
          const m = (ag.messages || []).filter(x => (x.files || []).length).pop();
          return (m.files || []).map(f => ({name: f.name, kind: f.kind, driveFileId: !!f.driveFileId,
            hasData: !!f.data, thumbLen: (f.thumb || '').length, bytes: f.bytes}));
        }""", STORAGE_KEY)
        check("save.no_pdf_base64_in_state", all(not r["hasData"] for r in rec_state), json.dumps(rec_state, ensure_ascii=False))

        parts = (((ai_payloads[0].get("messages") or [{}, {}])[1] or {}).get("content") or [])
        kinds = [p.get("type") for p in parts] if isinstance(parts, list) else []
        check("ai.multimodal_parts", "image_url" in kinds and "file" in kinds, kinds)
        img_part = next((p for p in parts if p.get("type") == "image_url"), {})
        check("ai.image_multimodal_dataurl", str((img_part.get("image_url") or {}).get("url", "")).startswith("data:image/"),
              str((img_part.get("image_url") or {}).get("url", ""))[:40])

        # ------------------------------------------------------------ 4) 새로고침 뒤 = 드라이브에서 다시 받아오기
        page.reload()
        page.wait_for_function("window.__jeju && document.querySelectorAll('.msg-item .msg-att-img').length >= 1", timeout=25000)
        page.wait_for_timeout(600)
        msg_files = (att(page)["messageFiles"][0]["files"] if att(page)["messageFiles"] else [])
        img_id = next((r["driveFileId"] for r in msg_files if r["kind"] == "image"), "")
        pdf_id = next((r["driveFileId"] for r in msg_files if r["kind"] == "pdf"), "")
        check("reload.files_kept", len(msg_files) == 2 and bool(img_id) and bool(pdf_id),
              [(r["kind"], r["driveFileId"], r["hasData"]) for r in msg_files])
        check("reload.thumb_visible", page.is_visible(".msg-item .msg-att-img img"))
        page.click(".msg-item .msg-att-img")
        page.wait_for_selector("#attViewer.open")
        page.wait_for_selector("#attViewerBody img", timeout=20000)
        src = page.eval_on_selector("#attViewerBody img", "e => e.src.slice(0, 22)")
        check("viewer.image_from_drive", src.startswith("data:image/") and img_id in drv["gets"],
              f"{src} / {drv['gets'][:3]}")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.click(".msg-item .msg-att-file")
        page.wait_for_selector("#attViewer.open")
        page.wait_for_selector("#attViewerBody iframe", timeout=30000)
        check("viewer.pdf_from_drive", page.is_visible("#attViewerBody iframe") and pdf_id in drv["gets"], drv["gets"][:4])
        page.screenshot(path=str(OUT / "04-pdf-viewer.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # 새로고침 뒤 AI 호출도 드라이브(또는 방금 받아 둔 메모리 캐시)에서 받아 멀티모달로 전달
        before_ai = len(ai_payloads)
        page.fill("#cmdInput", "사진 다시 보고 정리해 주세요")
        page.click("#btnSend")
        wait_until(lambda: len(ai_payloads) > before_ai, 60)
        page.wait_for_function("window.__jeju && !window.__jeju.snapshot().busy", timeout=60000)
        page.wait_for_timeout(1900)
        clear_overlays(page)
        parts2 = (((ai_payloads[before_ai].get("messages") or [{}, {}])[1] or {}).get("content") or [])
        kinds2 = [p.get("type") for p in parts2] if isinstance(parts2, list) else []
        check("ai.after_reload_multimodal", "image_url" in kinds2 and "file" in kinds2, kinds2)

        # ------------------------------------------------------------ 5) 새 안건 자료 → 빼기 = 드라이브 삭제
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open")
        page.click("#btnOpenNewAgenda")
        page.wait_for_selector("#modalNewAgenda.open")
        page.fill("#inNewAgTitle", "드라이브 자료 확인")
        page.set_input_files("#newAgAttInput", [str(pdf)])
        page.wait_for_function("document.querySelectorAll('#newAgAttStrip .att-pill').length === 1", timeout=30000)
        uploads_before = len(drv["uploads"])
        page.click("#btnCreateAgenda")
        wait_until(lambda: len(drv["uploads"]) > uploads_before, 60)
        page.wait_for_timeout(800)
        clear_overlays(page)
        ag_files = att(page)["agendaFiles"]
        check("newagenda.file_on_drive", len(ag_files) == 1 and bool(ag_files[0]["driveFileId"]),
              json.dumps(ag_files, ensure_ascii=False))
        page.screenshot(path=str(OUT / "05-agenda-file.png"))
        page.click("#agFilesMount [data-agfdel]")
        page.wait_for_timeout(200)
        page.click("#agFilesMount [data-agfdel]")
        wait_until(lambda: bool(drv["deletes"]), 15)
        page.wait_for_timeout(400)
        check("delete.called_on_drive", bool(drv["deletes"]), drv["deletes"])
        check("delete.removed_locally", len(att(page)["agendaFiles"]) == 0, att(page)["agendaFiles"])

        # ------------------------------------------------------------ 6) 연결 해제 → 620KB 폴백
        page.evaluate("window.__jeju.openSettings()")
        page.wait_for_selector("#modalSettings.open")
        page.click("#btnDriveOff")
        page.wait_for_timeout(250)
        check("off.drive_not_ready", not page.evaluate("window.__jeju.drive().ready"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        page.set_input_files("#attInput", [str(pdf)])
        page.wait_for_timeout(600)
        toast = page.inner_text("#toast") if page.is_visible("#toast") else ""
        check("off.big_pdf_rejected", "너무 커요" in toast and "620KB" in toast, toast)
        check("off.no_pending_chip", len(att(page)["pending"]) == 0, att(page)["pending"])
        page.set_input_files("#attInput", [str(memo)])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 1", timeout=10000)
        check("off.small_text_still_works", len(att(page)["pending"]) == 1, att(page)["pending"])
        page.click("#cmdAttStrip .att-pill .att-x")
        page.wait_for_timeout(200)

        # ------------------------------------------------------------ 7) 모바일 390px 설정 화면
        mob = ctx.new_page()
        wire(mob, "mobile")
        mob.set_viewport_size({"width": 390, "height": 844})
        mob.goto(BASE)
        mob.wait_for_function("window.__jeju", timeout=15000)
        mob.evaluate("window.__jeju.openSettings()")
        mob.wait_for_selector("#modalSettings.open")
        mob.evaluate("document.getElementById('inDriveUrl').scrollIntoView({block:'center'})")
        mob.wait_for_timeout(500)
        over = mob.evaluate("() => ({doc: document.documentElement.scrollWidth, win: window.innerWidth, sheet: document.querySelector('#modalSettings .sheet-body').scrollWidth})")
        check("mobile.settings_no_overflow", over["doc"] <= over["win"] + 1 and over["sheet"] <= over["win"] + 1, over)
        mob.screenshot(path=str(OUT / "06-mobile-settings.png"))

        time.sleep(0.3)
        browser.close()

    check("console.no_errors", not errors, errors[:3])
    report["errors"] = errors[:10]
    report["uploads"] = drv["uploads"]
    report["deletes"] = drv["deletes"]
    (OUT / "report.json").write_text(json.dumps(
        {"report": report, "failures": failures, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + ("ALL PASS" if not failures else "FAILURES: " + " | ".join(failures)))
    print("결과:", OUT / "report.json")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

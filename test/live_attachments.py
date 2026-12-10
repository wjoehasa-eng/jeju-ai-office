"""
제주 AI 비서실 — 📎 파일 첨부 라이브 확인 (Playwright)
================================================================
배포된 https://wjoehasa-eng.github.io/jeju-ai-office/ 를 실제로 열어
· sw.js 캐시 버전(v16)과 새 첨부 UI가 서빙되는지
· 📎로 사진·텍스트·PDF를 붙였을 때 칩·썸네일·확대 보기가 되는지
· 새 안건 모달 첨부 칩과 안건 생성 후 '안건 자료' 줄이 뜨는지
· 390px 가로 넘침 없음 · 콘솔/페이지 오류 0건
을 확인합니다. (실제 AI 호출은 하지 않습니다 — 전송은 로컬 테스트에서만)

실행: LD_LIBRARY_PATH=... python3 test/live_attachments.py
결과: verification/2026-12-10-attachments/live-report.json + 화면 캡처
"""
import json
import os
import pathlib
import time

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "verification" / "2026-12-10-attachments"
FIX = OUT / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)
FIX.mkdir(parents=True, exist_ok=True)
URL = "https://wjoehasa-eng.github.io/jeju-ai-office/"

report, failures, errors = {}, [], []


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": str(extra)}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))


def fixtures():
    img = FIX / "live-shot.png"
    if not img.exists():
        im = Image.new("RGB", (1800, 1200), (20, 40, 70))
        im.save(img)
    txt = FIX / "live-note.txt"
    if not txt.exists():
        txt.write_text("라이브 첨부 확인용 메모\n두 번째 줄입니다.\n", encoding="utf-8")
    pdf = FIX / "live-ref.pdf"
    if not pdf.exists():
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    return img, txt, pdf


def main():
    img, txt, pdf = fixtures()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="allow")
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append("pageerror " + str(e)))

        def console(m):
            if m.type != "error":
                return
            if m.text.startswith("Failed to load resource: the server responded with a status of 404"):
                return
            errors.append(m.text)

        page.on("console", console)

        page.goto(URL, wait_until="networkidle")
        page.wait_for_function("window.__jeju && window.__jeju.attachments", timeout=20000)
        page.wait_for_timeout(600)

        sw = page.evaluate("async () => (await fetch('./sw.js', {cache: 'no-store'})).text()")
        check("live.sw_v16", 'jeju-ai-office-v16' in sw, sw.split('var CACHE = "')[1].split('"')[0] if 'var CACHE = "' in sw else "")
        check("live.attach_button", page.is_visible("#btnAttach"))
        check("live.new_agenda_attach_ui", page.evaluate("!!document.getElementById('btnNewAgAttach')"))
        check("live.drive_section", page.evaluate(
            "!!document.getElementById('inDriveUrl') && !!document.getElementById('btnDriveTest') && !!document.getElementById('btnSaveDrive')"))
        # ☁️ 드라이브 저장소 칸: 가짜 주소로 저장/해제 UI만 확인 (실제 호출 없음)
        page.evaluate("window.__jeju.openSettings()")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inDriveUrl", "https://script.google.com/macros/s/LIVE-CHECK/exec")
        page.click("#btnSaveDrive")
        page.wait_for_timeout(250)
        check("live.drive_save_ui", page.evaluate("window.__jeju.drive().ready") and "연결됨" in page.inner_text("#driveBadge"),
              page.inner_text("#driveBadge"))
        page.click("#btnDriveOff")
        page.wait_for_timeout(250)
        check("live.drive_off_ui", not page.evaluate("window.__jeju.drive().ready"), page.inner_text("#driveBadge"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)

        page.set_input_files("#attInput", [str(img), str(txt), str(pdf)])
        page.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 3", timeout=25000)
        a = page.evaluate("window.__jeju.attachments()")
        check("live.chips_three", len(a["pending"]) == 3, json.dumps(a["pending"], ensure_ascii=False))
        thumb = page.eval_on_selector("#cmdAttStrip .att-pill img", "e => ({w: e.naturalWidth, h: e.naturalHeight})")
        check("live.image_resized", max(thumb["w"], thumb["h"]) <= 1280, thumb)
        page.screenshot(path=str(OUT / "live-01-chips.png"))

        page.click("#cmdAttStrip .att-pill:nth-child(1)")
        page.wait_for_selector("#attViewer.open")
        check("live.viewer", page.is_visible("#attViewerBody img"))
        page.screenshot(path=str(OUT / "live-02-viewer.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.eval_on_selector_all("#cmdAttStrip .att-x", "els => els.forEach(e => e.click())")
        page.wait_for_timeout(300)

        # 새 안건 모달 — 만들지 않고 첨부 칩까지만 확인
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open")
        page.click("#btnOpenNewAgenda")
        page.wait_for_selector("#modalNewAgenda.open")
        page.fill("#inNewAgTitle", "라이브 검증 — 새 안건 첨부")
        page.set_input_files("#newAgAttInput", [str(img), str(pdf)])
        page.wait_for_function("document.querySelectorAll('#newAgAttStrip .att-pill').length === 2", timeout=25000)
        check("live.new_agenda_chips", len(page.evaluate("window.__jeju.attachments()")["newAgenda"]) == 2)
        page.screenshot(path=str(OUT / "live-03-new-agenda.png"))
        page.click("#btnCreateAgenda")
        page.wait_for_timeout(800)
        a2 = page.evaluate("window.__jeju.attachments()")
        check("live.agenda_files_row", len(a2["agendaFiles"]) == 2 and page.is_visible("#agFilesMount .ag-files"),
              json.dumps(a2["agendaFiles"], ensure_ascii=False))
        page.screenshot(path=str(OUT / "live-04-agenda-files.png"))

        # 모바일 390px
        mob = ctx.new_page()
        mob.on("pageerror", lambda e: errors.append("mobile pageerror " + str(e)))
        mob.set_viewport_size({"width": 390, "height": 844})
        mob.goto(URL, wait_until="networkidle")
        mob.wait_for_function("window.__jeju && window.__jeju.attachments", timeout=20000)
        mob.set_input_files("#attInput", [str(img), str(txt), str(pdf)])
        mob.wait_for_function("document.querySelectorAll('#cmdAttStrip .att-pill').length === 3", timeout=25000)
        mob.wait_for_timeout(400)
        of = mob.evaluate("() => ({doc: document.documentElement.scrollWidth, win: window.innerWidth})")
        check("live.mobile_no_overflow", of["doc"] <= of["win"] + 1, json.dumps(of))
        mob.screenshot(path=str(OUT / "live-05-mobile.png"))

        check("live.no_console_errors", not errors, " | ".join(errors[:3]))
        browser.close()

    report["_checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    (OUT / "live-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + ("LIVE ALL PASS" if not failures else f"LIVE FAILURES: {failures}"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

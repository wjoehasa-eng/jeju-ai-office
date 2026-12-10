"""
제주 AI 비서실 — 안건 선택 · 삭제 검증 (Playwright)
================================================================================
사용자 증상: "안건 삭제하고 싶은데 다른 안건 선택이 안 돼. 마음상담 3개중에 선택해서 삭제하고 싶은데 안 돼"
원인: 카드를 눌러도 지금 안건(state.activeAgendaId)이 바뀌지 않고 조회 모달만 떴고,
      삭제 버튼은 서랍 하단에 하나뿐이라 '지금 안건'(=다른 안건)을 지웠습니다.

확인 항목
  1) 마음상담 안건 3개를 만들고 서랍에 3줄 + 줄마다 🗑 삭제 버튼이 보임
  2) 카드를 누르면 그 안건이 지금 안건으로 전환(헤더 제목·목록 '지금' 표시·__jeju.snapshot)
  3) 🗑 → 인앱 확인 창(브라우저 confirm 아님)에 그 안건 제목이 뜸, [취소]면 아무것도 안 지워짐
  4) [삭제]면 고른 그 안건만 사라지고 나머지는 그대로
  5) 조회 모달의 [이 안건 삭제] 로도 그 안건이 지워짐
  6) 서랍 하단 [삭제] 는 화면에 적힌 '지금 안건'을 지움(예전처럼 엉뚱한 안건을 지우지 않음)
  7) 마지막 안건까지 지워도 오류 없이 빈 상태로 돌아감
  8) 새로고침해도 지운 안건이 되살아나지 않음
  9) 모바일 390px: 줄·🗑 버튼이 넘치지 않고 탭 영역이 충분함(높이 36px 이상)
 10) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=/workspace/.browserlibs/root/usr/lib/x86_64-linux-gnu python3 test/agenda_delete.py
결과·스크린샷: verification/2026-12-10-agenda-delete/
"""
import json
import os
import pathlib
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_DEL_OUT") or (ROOT / "verification" / "2026-12-10-agenda-delete"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_DEL_PORT", "8799"))

srv = ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/index.html"

errors, failures, report = [], [], {}


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(f"[{tag}.console] {txt}")
    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))
    page.on("crash", lambda: errors.append(f"[{tag}.crash]"))


def check(name, fn):
    try:
        fn()
        report[name] = "ok"
        print(f"  ok   {name}", flush=True)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{name}: {type(exc).__name__}: {str(exc)[:1200]}")
        report[name] = "FAIL"
        try:
            page.screenshot(path=str(OUT / f"fail-{name}.png"))
            report[f"fail_state_{name}"] = {
                "titles": titles(page), "rows": rows(page),
                "drawer": is_open(page, "#drawerAgenda"),
                "confirm": is_open(page, "#modalConfirm"),
                "view": is_open(page, "#modalAgendaView"),
            }
        except Exception:
            pass
        print(f"  FAIL {name}: {type(exc).__name__}: {str(exc)[:400]}", flush=True)


def agendas(page):
    return page.evaluate("() => window.__jeju.agendas()")


def snap(page):
    return page.evaluate("() => window.__jeju.snapshot()")


def titles(page):
    return [a["title"] for a in agendas(page)]


def rows(page):
    return page.evaluate("""() => [...document.querySelectorAll('#agListMount .ag-row')].map(r => {
        const t = r.querySelector('.ag-item-t');
        return { title: t ? t.textContent.replace('지금', '').trim() : '',
                 now: !!r.querySelector('.ag-item.active'),
                 del: !!r.querySelector('.ag-del') };
    })""")


def row_names(page):
    out = []
    for r in rows(page):
        t = r["title"]
        out.append(t.split(" ", 1)[1] if " " in t else t)   # 앞 이모지 제거
    return out


def is_open(page, sel):
    return page.locator(sel).evaluate("el => el.classList.contains('open')")


def wait_open(page, sel, want=True, ms=2500):
    step = 50
    for _ in range(max(1, ms // step)):
        if is_open(page, sel) == want:
            page.wait_for_timeout(420)   # 열림·닫힘 애니메이션이 끝난 화면을 찍기 위해
            return True
        page.wait_for_timeout(step)
    raise AssertionError(f"{sel} open={is_open(page, sel)} (기대 {want})")


def open_drawer(page):
    if not is_open(page, "#drawerAgenda"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        page.click("#btnOpenAgenda")
    wait_open(page, "#drawerAgenda")


def new_counsel(page, title):
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    wait_open(page, "#drawerAgenda", False, 1500)
    page.click("#btnOpenAgenda")
    wait_open(page, "#drawerAgenda")
    page.click("#btnOpenNewAgenda")
    page.wait_for_timeout(250)
    page.fill("#inNewAgTitle", title)
    page.click('#newAgMode [data-mode="counsel"]')
    page.wait_for_timeout(180)
    page.click("#btnCreateAgenda")
    page.wait_for_timeout(900)
    assert title in titles(page), titles(page)


with __import__("playwright.sync_api", fromlist=["sync_playwright"]).sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="ko-KR", service_workers="block")
    page = ctx.new_page()
    wire(page, "pc")
    page.goto(BASE, wait_until="load")
    page.wait_for_timeout(1600)
    SAMPLE = titles(page)
    report["sample_agendas"] = SAMPLE

    for t in ("상담 A", "상담 B", "상담 C"):
        new_counsel(page, t)

    def three_rows():
        open_drawer(page)
        names = row_names(page)
        report["rows"] = names
        assert names[:3] == ["상담 C", "상담 B", "상담 A"], names
        assert all(r["del"] for r in rows(page)), "줄마다 삭제 버튼이 없습니다"
        assert sum(1 for r in rows(page) if r["now"]) == 1, "지금 안건 표시가 하나가 아닙니다"
        page.screenshot(path=str(OUT / "01-drawer-3-rows.png"))

    check("three_counsel_rows_with_delete", three_rows)

    def card_selects():
        page.locator('#agListMount .ag-row', has_text="상담 B").locator('.ag-item').click()
        page.wait_for_timeout(500)
        s = snap(page)
        b_id = [a["id"] for a in agendas(page) if a["title"] == "상담 B"][0]
        report["after_select"] = {"active": s["activeAgendaId"], "expect": b_id}
        assert s["activeAgendaId"] == b_id, s
        assert page.inner_text("#hdrTitle").strip() == "상담 B", page.inner_text("#hdrTitle")
        assert is_open(page, "#modalAgendaView"), "조회 모달이 열리지 않았습니다"
        assert page.input_value("#inAgViewTitle") == "상담 B"
        assert "지금 안건" in page.inner_text("#agFootMount"), page.inner_text("#agFootMount")
        assert "지금 열려 있는 안건" in page.inner_text("#agViewMeta")
        page.screenshot(path=str(OUT / "02-select-switches-current.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        open_drawer(page)
        now = [r["title"] for r in rows(page) if r["now"]]
        report["now_row"] = now
        assert now and "상담 B" in now[0], now
        page.screenshot(path=str(OUT / "03-drawer-current-marker.png"))

    check("card_click_switches_current", card_selects)

    def cancel_keeps():
        before = titles(page)
        page.locator('#agListMount .ag-row', has_text="상담 A").locator('.ag-del').click()
        wait_open(page, "#modalConfirm")
        msg = page.inner_text("#cfMsg")
        report["confirm_msg_cancel_case"] = msg
        assert "상담 A" in msg, msg
        assert is_open(page, "#drawerAgenda"), "확인 창이 서랍을 닫아 버렸습니다"
        page.screenshot(path=str(OUT / "04-confirm-dialog.png"))
        page.click("#cfCancel")
        wait_open(page, "#modalConfirm", False, 1500)
        assert is_open(page, "#drawerAgenda"), "취소 후 서랍이 닫혔습니다"
        assert titles(page) == before, titles(page)

    check("delete_confirm_cancel_keeps", cancel_keeps)

    def delete_b():
        before = titles(page)
        page.locator('#agListMount .ag-row', has_text="상담 B").locator('.ag-del').click()
        wait_open(page, "#modalConfirm")
        assert "상담 B" in page.inner_text("#cfMsg")
        page.click("#cfOk")
        page.wait_for_timeout(600)
        after = titles(page)
        report["delete_b"] = {"before": before, "after": after}
        assert "상담 B" not in after, after
        assert set(after) == set(before) - {"상담 B"}, after
        assert "상담 B" not in row_names(page), row_names(page)
        page.screenshot(path=str(OUT / "05-after-delete-row.png"))

    check("delete_row_targets_that_row", delete_b)

    def delete_from_view():
        before = titles(page)
        page.locator('#agListMount .ag-row', has_text="상담 C").locator('.ag-item').click()
        page.wait_for_timeout(450)
        assert is_open(page, "#modalAgendaView")
        page.click("#btnDelAgendaView")
        wait_open(page, "#modalConfirm")
        assert "상담 C" in page.inner_text("#cfMsg"), page.inner_text("#cfMsg")
        page.click("#cfOk")
        page.wait_for_timeout(700)
        after = titles(page)
        report["delete_from_view"] = {"before": before, "after": after}
        assert "상담 C" not in after, after
        s = snap(page)
        assert s["activeAgendaId"], "지금 안건이 비었습니다"
        assert s["openAgendaId"] == "", "지운 안건이 조회 모달에 남아 있습니다"
        assert not is_open(page, "#modalAgendaView"), "지운 안건의 모달이 남아 있습니다"
        assert page.inner_text("#hdrTitle").strip() != "상담 C"
        page.screenshot(path=str(OUT / "06-after-delete-from-view.png"))

    check("delete_from_view_modal", delete_from_view)

    def footer_matches_shown():
        open_drawer(page)
        foot = page.inner_text("#agFootMount")
        s = snap(page)
        cur_title = [a["title"] for a in agendas(page) if a["id"] == s["activeAgendaId"]][0]
        report["foot_vs_current"] = [foot.split("\n")[0], cur_title]
        assert cur_title in foot, (foot, cur_title)
        page.click("#btnDelAgenda")
        wait_open(page, "#modalConfirm")
        msg = page.inner_text("#cfMsg")
        report["confirm_msg_footer"] = msg
        assert cur_title in msg, (msg, cur_title)
        page.click("#cfOk")
        page.wait_for_timeout(600)
        assert titles(page) == SAMPLE, titles(page)
        page.screenshot(path=str(OUT / "07-footer-delete.png"))

    check("footer_delete_matches_current", footer_matches_shown)

    def delete_last_agenda():
        # 남은 안건을 끝까지 지워 빈 상태
        for _ in range(10):
            page.wait_for_timeout(150)
            if not is_open(page, "#drawerAgenda"):
                open_drawer(page)
            if not titles(page):
                break
            page.locator('#agListMount [data-del-ag]').first.click()
            wait_open(page, "#modalConfirm")
            page.click("#cfOk")
            page.wait_for_timeout(500)
            # 지운 뒤에도 남은 안건이 서랍에 보여야 합니다(상태 탭이 비어 보이지 않게)
            assert not titles(page) or rows(page), f"남은 안건이 목록에 없습니다: {titles(page)}"
        assert titles(page) == [], titles(page)
        assert not page.inner_text("#agFootMount").strip()
        assert page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        page.screenshot(path=str(OUT / "08-empty-state.png"))

    check("delete_last_agenda", delete_last_agenda)

    def reload_keeps_deleted():
        page.reload(wait_until="load")
        page.wait_for_timeout(1500)
        assert titles(page) == [], titles(page)

    check("reload_keeps_deleted", reload_keeps_deleted)

    # ------------------------------------------------------------- 모바일 390px
    mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                               service_workers="block", is_mobile=True, has_touch=True)
    mp = mctx.new_page()
    wire(mp, "mobile")
    mp.goto(BASE, wait_until="load")
    mp.wait_for_timeout(1500)
    m_sample = titles(mp)
    for t in ("모바일 상담 1", "모바일 상담 2"):
        new_counsel(mp, t)

    def mobile_rows():
        open_drawer(mp)
        box = mp.evaluate("""() => {
          const list = document.getElementById('agListMount');
          const rows = [...document.querySelectorAll('#agListMount .ag-row')];
          const del = document.querySelector('#agListMount .ag-del').getBoundingClientRect();
          return { lw: list.clientWidth, sw: list.scrollWidth,
                   wide: rows.map(r => [Math.round(r.getBoundingClientRect().width), r.scrollWidth]),
                   del: [Math.round(del.width), Math.round(del.height)] };
        }""")
        report["mobile_rows"] = box
        assert box["sw"] <= box["lw"] + 2, box
        assert all(w <= lw + 2 for w, lw in box["wide"]), box
        assert box["del"][0] >= 36 and box["del"][1] >= 36, box
        assert mp.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        mp.screenshot(path=str(OUT / "09-mobile-drawer.png"))

    check("mobile_rows_fit", mobile_rows)

    def mobile_select_then_delete():
        mp.locator('#agListMount .ag-row', has_text="모바일 상담 1").locator('.ag-item').click()
        mp.wait_for_timeout(450)
        assert mp.inner_text("#hdrTitle").strip() == "모바일 상담 1", mp.inner_text("#hdrTitle")
        mp.screenshot(path=str(OUT / "10-mobile-selected.png"))
        mp.keyboard.press("Escape")
        mp.wait_for_timeout(300)
        open_drawer(mp)
        mp.locator('#agListMount .ag-row', has_text="모바일 상담 1").locator('.ag-del').click()
        wait_open(mp, "#modalConfirm")
        mp.screenshot(path=str(OUT / "11-mobile-confirm.png"))
        mp.click("#cfOk")
        mp.wait_for_timeout(600)
        after = titles(mp)
        report["mobile_after"] = after
        assert "모바일 상담 1" not in after and "모바일 상담 2" in after, after
        assert set(after) == set(m_sample) | {"모바일 상담 2"}, after
        assert mp.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        mp.screenshot(path=str(OUT / "12-mobile-after.png"))

    check("mobile_select_then_delete", mobile_select_then_delete)

    browser.close()

report["errors"] = errors
report["failures"] = failures
print(json.dumps(report, ensure_ascii=False, indent=2))
with open(OUT / "report.json", "w") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
if failures or errors:
    raise SystemExit(1)

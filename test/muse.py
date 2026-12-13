"""
제주 AI 비서실 — Meta Muse 비서 2종(Muse·Muse_A) 검증 (Playwright)
================================================================================
사용자 요청: "그럼 muse_a와 그냥 muse로 넣어줄수 있지? Muse_a는 api"
  · Muse    — 피클 그룹 / 수동(시트 브릿지·복붙) 비서
  · Muse_A  — 외부 AI 그룹 / OpenRouter API 비서 (Meta Muse 모델)

확인 항목
  1) 새로 시작한 기기: 비서 8명, 무대 이름표 8개, 피클 그룹에 Muse · 외부 AI 그룹에 Muse_A
  2) 이미 쓰던 기기(예전 6명 저장본 + 사용자가 영입한 비서 + 이름 커스터마이즈):
     Muse·Muse_A만 보충되고 기존 비서·커스텀 비서·바꾼 이름은 그대로 (새로고침 직후 저장까지)
  3) 무대: 두 사람 모두 캐릭터·이름표가 그려지고(옅은 고리 시그니처), 산책으로 위치가 바뀌며,
     이름표가 서로 겹치지 않음
  4) 참석자 서랍: Muse 는 '수동 브릿지 (0원)' + 📋 복붙 입력, Muse_A 는 모델 이름(Muse Ember 1.1 (무료))
  5) 설정: Meta Muse 3모델(Ember 무료·Spark 1.3·Wonder)이 드롭다운에 뜨고, 고른 모델이 저장됨
  6) 화력 등급: 초가성비 → `meta/muse-ember-1.1:free`, 주력 → `meta/muse-spark-1.3`
  7) 피클 시트 브릿지: Muse 에게 지시하면 `target_id=muse` 로 enqueue 되고, 시트 답변이 회의록에 합쳐짐
  8) 마음상담: 상담가로 Muse 를 골라도 오류 없이 'Muse 전담 상담' 으로 뜸(전용 학파 문구 없음)
  9) 모바일 390px: 가로 넘침 없음 · Muse 카드 · Muse_A 모델 선택
 10) 콘솔/페이지 오류 0건

실행:  LD_LIBRARY_PATH=... python3 test/muse.py
결과·스크린샷: verification/2026-12-13-muse/
"""
import json
import os
import pathlib
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_MUSE_OUT") or (ROOT / "verification" / "2026-12-13-muse"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_MUSE_PORT", "8801"))
BASE = f"http://127.0.0.1:{PORT}/index.html"
MOCK = f"http://127.0.0.1:{PORT}/mock-sheet"

errors, failures, report = [], [], {}
SHEET = {"rows": []}
LOCK = threading.Lock()
STATE_KEY = "jeju-ai-office/hanji-toss-v2"


class Handler(SimpleHTTPRequestHandler):
    """레포 루트를 정적으로 서빙 + /mock-sheet 는 Apps Script doGet/doPost 흉내."""

    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path.startswith("/mock-sheet"):
            q = parse_qs(u.query)
            with LOCK:
                rows = [dict(r) for r in SHEET["rows"]]
            if q.get("id"):
                rows = [r for r in rows if r["id"] == q["id"][0]]
            if q.get("agenda_id"):
                rows = [r for r in rows if r["agenda_id"] == q["agenda_id"][0]]
            if q.get("status"):
                rows = [r for r in rows if r["status"].lower() == q["status"][0].lower()]
            self._json({"ok": True, "count": len(rows), "rows": rows})
            return
        super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        if not u.path.startswith("/mock-sheet"):
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            self._json({"ok": False, "error": "bad json"})
            return
        action = str(body.get("action", "")).lower()
        with LOCK:
            if action == "enqueue":
                row = {
                    "id": body.get("id", ""), "created_at": body.get("created_at", ""),
                    "agenda_id": body.get("agenda_id", ""), "agenda_title": body.get("agenda_title", ""),
                    "mode": body.get("mode", "meeting"), "target_id": body.get("target_id", ""),
                    "target_name": body.get("target_name", ""), "directive": body.get("directive", ""),
                    "prompt": body.get("prompt", ""), "status": "pending", "reply": "", "replied_at": "",
                }
                SHEET["rows"] = [r for r in SHEET["rows"] if r["id"] != row["id"]] + [row]
                out = {"ok": True, "id": row["id"], "row": len(SHEET["rows"]) + 1}
            elif action in ("reply", "answer"):
                found = None
                for r in SHEET["rows"]:
                    if r["id"] == body.get("id"):
                        r["reply"] = body.get("reply", "")
                        r["status"] = body.get("status", "done")
                        r["replied_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        found = r
                out = {"ok": True, "row": found} if found else {"ok": False, "error": "row not found"}
            elif action in ("ack", "ingest"):
                found = None
                for r in SHEET["rows"]:
                    if r["id"] == body.get("id"):
                        r["status"] = body.get("status", "ingested")
                        found = r
                out = {"ok": True, "row": found} if found else {"ok": False, "error": "row not found"}
            else:
                out = {"ok": True, "now": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self._json(out)


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        # 같은 폴더의 bg-day/sunset/night.(png|jpg) 자동 탐색 404 는 기존 동작
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            return
        errors.append(f"[{tag}.console] {txt}")

    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))
    page.on("crash", lambda: errors.append(f"[{tag}.crash]"))


def check(name, cond, extra=""):
    report[name] = {"ok": bool(cond), "extra": extra}
    if not cond:
        failures.append(f"{name} {extra}".strip())
    print(("PASS " if cond else "FAIL ") + name + (f" · {extra}" if extra else ""))
    return cond


def snap(page):
    return page.evaluate("window.__jeju.snapshot()")


def state(page):
    return page.evaluate(f"JSON.parse(localStorage.getItem('{STATE_KEY}'))")


def members(page):
    return page.evaluate("window.__jeju.snapshot().members")


OLD_MEMBERS = [
    {"id": "mobong", "name": "모봉", "short": "모", "group": "pickle", "color": "#D9A648",
     "acc": "scarf", "execMode": "manual", "customModel": "google/gemini-3.8-flash", "basePrompt": "총괄 비서"},
    {"id": "heeh", "name": "희희", "short": "희", "group": "pickle", "color": "#57A6C6",
     "acc": "glasses", "execMode": "manual", "customModel": "anthropic/claude-haiku-5.5", "basePrompt": "자료 비서"},
    {"id": "kkum", "name": "꿈동감동", "short": "꿈", "group": "pickle", "color": "#E07A3C",
     "acc": "leaf", "execMode": "manual", "customModel": "openai/gpt-6-luna", "basePrompt": "건강 비서"},
    {"id": "gemini", "name": "제미나이", "short": "제", "group": "external", "color": "#4FA79E",
     "acc": "star", "execMode": "api", "customModel": "google/gemini-3.8-flash", "basePrompt": "전략 비서"},
    {"id": "claude", "name": "클로드", "short": "클", "group": "external", "color": "#8E7AB8",
     "acc": "collar", "execMode": "api", "customModel": "anthropic/claude-haiku-5.5", "basePrompt": "검토 비서"},
    {"id": "gpt", "name": "지피티", "short": "지", "group": "external", "color": "#C9788A",
     "acc": "beret", "execMode": "api", "customModel": "openai/gpt-6-luna", "basePrompt": "종합 비서"},
    {"id": "custom1", "name": "사용자비서", "short": "사", "group": "external", "color": "#9A8AD0",
     "acc": "collar", "execMode": "api", "customModel": "openai/gpt-4o-mini", "basePrompt": "내가 영입한 비서"},
]


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=str(ROOT)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])

        # ------------------------------------------------------- 1) 새 기기
        ctx = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR",
                                  service_workers="block")
        page = ctx.new_page()
        wire(page, "desktop")
        page.goto(BASE)
        page.evaluate("localStorage.clear()")
        page.reload()
        page.wait_for_function("window.__jeju && window.__jeju.snapshot().actors.length > 0")
        page.wait_for_timeout(900)

        ids = [m["id"] for m in members(page)]
        check("fresh.members_eight", ids == ["mobong", "heeh", "kkum", "gemini", "claude", "gpt", "muse", "muse_a"], str(ids))
        check("fresh.labels_eight", page.locator(".stage-label").count() == 8,
              str(page.locator(".stage-label").count()))
        label_texts = page.eval_on_selector_all(".stage-label .lbl-name", "els => els.map(e => e.textContent)")
        check("fresh.muse_labels", "Muse" in label_texts and "Muse_A" in label_texts, str(label_texts))

        page.click("#btnOpenMembers")
        page.wait_for_selector("#drawerMembers.open")
        page.wait_for_timeout(300)
        drawer = page.inner_text("#membersBody")
        check("drawer.muse_in_pickle_group", "피클 그룹 (수동 브릿지)" in drawer and "Muse" in drawer, drawer[:120].replace("\n", " / "))
        groups = page.evaluate("""() => {
          const out = {};
          document.querySelectorAll('#membersBody .grp-label').forEach(g => {
            const names = [];
            let n = g.nextElementSibling;
            while (n && !n.classList.contains('grp-label')) {
              const nm = n.querySelector('.mem-nm'); if (nm) names.push(nm.textContent.trim());
              n = n.nextElementSibling;
            }
            out[g.textContent.trim()] = names;
          });
          return out;
        }""")
        report["drawer_groups"] = groups
        check("drawer.groups_split",
              "Muse" in groups.get("피클 그룹 (수동 브릿지)", []) and "Muse_A" in groups.get("외부 AI 그룹 (OpenRouter API)", []),
              json.dumps(groups, ensure_ascii=False))
        check("drawer.muse_manual_bridge",
              page.locator('#membersBody [data-open-bridge="muse"]').count() == 1)
        muse_card = page.locator("#membersBody .mem-card", has_text="Muse").first.inner_text()
        muse_a_card = page.locator("#membersBody .mem-card", has_text="Muse_A").first.inner_text()
        check("drawer.muse_zero_cost", "수동 브릿지 (0원)" in muse_card, muse_card.replace("\n", " / "))
        check("drawer.muse_a_free_model", "Muse Ember 1.1 (무료)" in muse_a_card, muse_a_card.replace("\n", " / "))
        page.screenshot(path=str(OUT / "01-drawer.png"))
        page.click("#drawerMembers .sheet-head [data-close]")
        page.wait_for_timeout(250)

        # 무대: 두 사람이 각자 공간에서 그려지고 걷는다
        page.evaluate("() => window.__jeju.endMeeting()")
        page.wait_for_timeout(600)
        seen_spaces, moved = {}, False
        first = {a["id"]: (a["x"], a["y"]) for a in snap(page)["actors"]}
        for _ in range(16):
            s = snap(page)
            for a in s["actors"]:
                if a["id"] in ("muse", "muse_a") and a["space"]:
                    seen_spaces[a["id"]] = a["space"]
            if all(k in seen_spaces for k in ("muse", "muse_a")):
                break
            page.wait_for_timeout(900)
        for _ in range(10):
            s = {a["id"]: (a["x"], a["y"]) for a in snap(page)["actors"]}
            if any(abs(s[i][0] - first[i][0]) > 3 or abs(s[i][1] - first[i][1]) > 3 for i in ("muse", "muse_a")):
                moved = True
                break
            page.wait_for_timeout(700)
        check("stage.seen_in_spaces", len(seen_spaces) == 2, json.dumps(seen_spaces, ensure_ascii=False))
        check("stage.walking", moved)
        for aid, sid in seen_spaces.items():
            page.click(f'#spaceBar [data-space="{sid}"]')
            page.wait_for_timeout(900)
            lb = page.locator(f'[data-actor-label="{aid}"]')
            bb = lb.bounding_box()
            check(f"stage.{aid}_label_drawn", bool(bb) and bb["width"] > 20 and bb["height"] > 15, str(bb))
            if bb:
                page.screenshot(path=str(OUT / f"02-stage-{aid}.png"),
                                clip={"x": max(0, bb["x"] - 60), "y": max(0, bb["y"] - 190),
                                      "width": 170, "height": 250})
        boxes = page.eval_on_selector_all(".stage-label.on", "els => els.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })")
        overlap = []
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                ax, ay, aw, ah = boxes[i]
                bx, by, bw, bh = boxes[j]
                if ax < bx + bw - 2 and bx < ax + aw - 2 and ay < by + bh - 2 and by < ay + ah - 2:
                    overlap.append((i, j))
        check("stage.labels_not_overlapping", not overlap, str(overlap))

        # ------------------------------------------------------- 5) 설정 모델
        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.click('#tierSeg [data-tier="custom"]')
        page.wait_for_timeout(350)
        sels = page.locator("#customModelsBox select")
        check("settings.selects_four", sels.count() == 4, str(sels.count()))
        values = sels.first.evaluate("el => [...el.options].map(o => o.value)")
        labels = sels.first.evaluate("el => [...el.options].map(o => o.textContent)")
        groups = page.locator("#customModelsBox optgroup").evaluate_all("els => els.map(e => e.label)")
        check("settings.meta_muse_models",
              all(v in values for v in ["meta/muse-ember-1.1:free", "meta/muse-spark-1.3", "meta/muse-wonder"]),
              str([v for v in values if v.startswith("meta/")]))
        check("settings.meta_muse_group", "Meta Muse" in groups, str(groups[:3]))
        check("settings.muse_labels_ko",
              any("Muse Ember 1.1 (무료)" in t for t in labels) and any("Muse Wonder" in t for t in labels),
              str([t for t in labels if "Muse" in t]))
        muse_a_sel = page.locator('#customModelsBox select[data-mod-sel="muse_a"]')
        check("settings.muse_a_select", muse_a_sel.count() == 1)
        muse_a_sel.select_option("meta/muse-spark-1.3")
        page.wait_for_timeout(300)
        saved = [m for m in members(page) if m["id"] == "muse_a"][0]["customModel"]
        check("settings.muse_a_saved", saved == "meta/muse-spark-1.3", saved)
        page.screenshot(path=str(OUT / "03-settings-models.png"))
        muse_a_sel.select_option("meta/muse-ember-1.1:free")
        page.wait_for_timeout(250)
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)

        # 화력 등급별 모델
        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.click('#tierSeg [data-tier="budget"]')
        page.wait_for_timeout(300)
        preview = page.inner_text("#tierPreview")
        check("tier.budget_free", "Muse_A" in preview and "meta/muse-ember-1.1:free ($0/$0)" in preview,
              preview.replace("\n", " / "))
        page.click('#tierSeg [data-tier="flagship"]')
        page.wait_for_timeout(300)
        preview2 = page.inner_text("#tierPreview")
        check("tier.flagship_spark", "meta/muse-spark-1.3" in preview2, preview2.replace("\n", " / "))
        page.click('#tierSeg [data-tier="budget"]')
        page.wait_for_timeout(200)
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)

        # ------------------------------------------------------- 7) 브릿지
        page.click("#btnOpenMembers")
        page.wait_for_selector("#drawerMembers.open")
        page.click("#drawerMembers [data-tog-att='muse']")
        page.wait_for_timeout(250)
        page.click("#drawerMembers .sheet-head [data-close]")
        page.wait_for_timeout(300)

        page.click("#btnOpenSettings")
        page.wait_for_selector("#modalSettings.open")
        page.fill("#inSheetUrl", MOCK)
        page.click("#btnSaveSheet")
        page.wait_for_timeout(250)
        page.click("#btnSheetTest")
        page.wait_for_function("document.getElementById('pickleSheetInfo').textContent.includes('연결 성공')", timeout=5000)
        page.click("#modalSettings [data-close]")
        page.wait_for_timeout(250)

        page.click("#btnTargetPill")
        page.wait_for_timeout(250)
        page.click("#popTarget [data-set-t='muse']")
        page.wait_for_timeout(200)
        page.fill("#cmdInput", "이번 주 가족 일정에서 빠뜨린 준비물만 짚어줘")
        page.click("#btnSend")
        page.wait_for_timeout(900)
        with LOCK:
            rows = [dict(r) for r in SHEET["rows"]]
        check("bridge.enqueued_muse", len(rows) == 1 and rows[0]["target_id"] == "muse"
              and rows[0]["target_name"] == "Muse" and rows[0]["status"] == "pending",
              json.dumps(rows, ensure_ascii=False)[:240])
        badge = page.inner_text("#progressMount")
        check("bridge.waiting_badge", "피클 응답 대기 중" in badge and "Muse" in badge, badge.replace("\n", " / "))
        page.screenshot(path=str(OUT / "04-bridge-waiting.png"))
        with LOCK:
            if SHEET["rows"]:
                SHEET["rows"][0]["reply"] = "**준비물** — 물티슈·간식·여분 양말. 우산은 차에 두면 됩니다."
                SHEET["rows"][0]["status"] = "done"
        page.click("#btnPollNow")
        page.wait_for_function("window.__jeju.snapshot().pending === 0", timeout=8000)
        page.wait_for_timeout(400)
        log = page.inner_text("#logStream")
        check("bridge.reply_merged", "여분 양말" in log and "피클 시트 · 0원" in log)
        with LOCK:
            status_after = SHEET["rows"][0]["status"] if SHEET["rows"] else ""
        check("bridge.ack", status_after == "ingested", status_after)
        page.screenshot(path=str(OUT / "05-bridge-merged.png"))

        # ------------------------------------------------------- 8) 마음상담
        page.click("#btnOpenMembers")
        page.wait_for_selector("#drawerMembers.open")
        page.click("#drawerMembers [data-tog-att='muse']")
        page.wait_for_timeout(200)
        page.click("#drawerMembers .sheet-head [data-close]")
        page.wait_for_timeout(250)
        page.click("#btnOpenAgenda")
        page.wait_for_selector("#drawerAgenda.open")
        page.click("#btnOpenNewAgenda")
        page.wait_for_selector("#modalNewAgenda.open")
        page.fill("#inNewAgTitle", "Muse 상담 확인용")
        page.click('#newAgMode [data-mode="counsel"]')
        page.wait_for_timeout(200)
        page.click('[data-new-csl="muse"]')
        page.wait_for_timeout(250)
        desc = page.inner_text("#newAgCounselorDesc")
        check("counsel.muse_desc", "Muse" in desc and "전담 상담" in desc, desc)
        page.screenshot(path=str(OUT / "06-counsel-muse.png"))
        page.click("#btnCreateAgenda")
        page.wait_for_timeout(1200)
        check("counsel.no_error_after_create", snap(page)["activeAgendaId"] != "", snap(page)["activeAgendaId"])
        page.screenshot(path=str(OUT / "07-counsel-room.png"))

        # ------------------------------------------------------- 2) 기존 저장본
        c2 = browser.new_context(viewport={"width": 1280, "height": 960}, locale="ko-KR", service_workers="block")
        p2 = c2.new_page()
        wire(p2, "migrate")
        p2.goto(BASE)
        p2.evaluate(f"""() => localStorage.setItem('{STATE_KEY}', JSON.stringify({{
          apiKey: '', tier: 'budget', webSearch: false, timeMode: 'auto', globalCtx: '',
          myName: '지휘자', spendKrw: 0, sheetUrl: '', pickleQueue: [],
          members: {json.dumps(OLD_MEMBERS, ensure_ascii=False)},
          agendas: [], activeAgendaId: ''
        }}))""")
        p2.reload()
        p2.wait_for_function("window.__jeju && window.__jeju.snapshot().actors.length > 0")
        p2.wait_for_timeout(600)
        st = state(p2)
        ids2 = [m["id"] for m in st["members"]]
        check("migrate.added_two", ids2 == ["mobong", "heeh", "kkum", "gemini", "claude", "gpt", "custom1", "muse", "muse_a"], str(ids2))
        names = {m["id"]: m["name"] for m in st["members"]}
        check("migrate.kept_custom_name", names.get("heeh") == "희희", str(names))
        check("migrate.kept_custom_member", names.get("custom1") == "사용자비서", str(names.get("custom1")))
        stored_again = p2.evaluate(f"JSON.parse(localStorage.getItem('{STATE_KEY}')).members.map(m => m.id)")
        check("migrate.persisted", "muse" in stored_again and "muse_a" in stored_again, str(stored_again))
        p2.reload()
        p2.wait_for_timeout(900)
        ids3 = [m["id"] for m in state(p2)["members"]]
        check("migrate.no_duplicates", ids3 == ids2, str(ids3))
        p2.click("#btnOpenMembers")
        p2.wait_for_selector("#drawerMembers.open")
        p2.wait_for_timeout(300)
        p2.screenshot(path=str(OUT / "08-migrated-drawer.png"))
        c2.close()

        # ------------------------------------------------------- 9) 모바일
        mctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR",
                                   service_workers="block", is_mobile=True, has_touch=True)
        mp = mctx.new_page()
        wire(mp, "mobile")
        mp.goto(BASE)
        mp.wait_for_function("window.__jeju && window.__jeju.snapshot().actors.length > 0")
        mp.wait_for_timeout(800)
        overflow = mp.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("mobile.no_overflow", overflow <= 1, f"overflow={overflow}px")
        check("mobile.labels_eight", mp.locator(".stage-label").count() == 8, str(mp.locator(".stage-label").count()))
        mp.screenshot(path=str(OUT / "09-mobile-stage.png"))
        mp.click("#btnOpenMembers")
        mp.wait_for_selector("#drawerMembers.open")
        mp.wait_for_timeout(350)
        card = mp.locator("#membersBody .mem-card", has_text="Muse").first
        box = card.bounding_box()
        check("mobile.muse_card_fits", bool(box) and box["x"] >= 0 and box["x"] + box["width"] <= 390 + 1,
              str(box and (box["x"], box["width"])))
        check("mobile.no_overflow_drawer",
              mp.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1)
        mp.screenshot(path=str(OUT / "10-mobile-drawer.png"))
        mp.click("#drawerMembers .sheet-head [data-close]")
        mp.wait_for_timeout(250)
        mp.click("#btnOpenSettings")
        mp.wait_for_selector("#modalSettings.open")
        mp.click('#tierSeg [data-tier="custom"]')
        mp.wait_for_timeout(350)
        check("mobile.muse_a_select", mp.locator('#customModelsBox select[data-mod-sel="muse_a"]').count() == 1)
        check("mobile.no_overflow_settings",
              mp.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1)
        mp.screenshot(path=str(OUT / "11-mobile-settings.png"))
        mctx.close()

        browser.close()

    report["errors"] = errors
    report["failures"] = failures
    print(json.dumps({"failures": failures, "errors": errors}, ensure_ascii=False, indent=2))
    with open(OUT / "report.json", "w") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    if failures or errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

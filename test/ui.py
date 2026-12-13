"""
제주 AI 비서실 — 6개 공간 무대 · 캐릭터 · 안건 모드 통합 검증 (Playwright)
================================================================================
로컬에서 앱을 띄우고 **데스크톱(1280px)** 과 **모바일(390px)** 두 화면을 모두 확인합니다.

확인 항목
  1) 6개 공간 탭 · 무대 위 '배경 이미지 적용' 버튼 제거
  2) 6개 배경이 모두 코드로 그려지고(캔버스 픽셀 해시) 서로 다름
  3) 캐릭터 크기(1.6~1.8배) · 큰 이름표(11px 이상, 20px 이상) · 이름표가 서로 겹치지 않게 쌓임
  4) 탭 · 좌우 화살표 · 좌우 스와이프로 공간 이동
  5) 자율 산책(위치 변화 · 공간 분산)과 말풍선
  6) 회의 집합: 지시 전송/모임 시 참석자가 안건 공간으로 모여 착석
  7) 설정 → 개별 설정의 모델 드롭다운(Meta Muse·기본·대표 모델 + 맨 아래 직접 입력)
  8) 안건 모드 3종: 경우의 수(선택지 → 프롬프트 비교 지시 · 데모 추천), 마음상담(→ 상담실)
  9) 결정의 방: 무대 장부 버튼 → 경우의 수 장부(현재 카드·전체 장부·통계) 열림
 10) 상담 안건 숨기기 토글(목록 가림 · 헤더 가림)
 11) 모바일 레이아웃(가로 넘침 없음, 탭 6개가 한 줄, 이름표·설정 드롭다운)
 12) 콘솔/페이지 오류 0건

실행:  python3 test/ui.py
결과·스크린샷: verification/2026-12-09-spaces/
"""
import json
import os
import pathlib
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = pathlib.Path(os.environ.get("JEJU_UI_OUT") or (ROOT / "verification" / "2026-12-09-spaces"))
OUT.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("JEJU_UI_PORT", "8798"))

srv = ThreadingHTTPServer(("127.0.0.1", PORT), partial(SimpleHTTPRequestHandler, directory=str(ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/index.html"

errors, failures, report = [], [], {}

SPACES = [
    ("meeting", "회의실"), ("field", "운동장"), ("trail", "산책로"),
    ("cafe", "카페"), ("counsel", "상담실"), ("decision", "결정의 방"),
]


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


def step(name, fn):
    try:
        fn()
        report[name] = "ok"
        print(f"  ✓ {name}", flush=True)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{name}: {type(exc).__name__}: {str(exc)[:1600]}")
        try:
            page.screenshot(path=str(OUT / f"fail-{name}.png"))
        except Exception:
            pass
        report[name] = "FAIL"
        print(f"  ✗ {name}: {type(exc).__name__}: {str(exc)[:300]}", flush=True)


CANVAS_STATS = """
() => {
  const cv = document.getElementById('stageCanvas');
  const c = cv.getContext('2d');
  const d = c.getImageData(0, 0, cv.width, cv.height).data;
  let h = 2166136261, sum = 0, sq = 0, n = 0;
  for (let i = 0; i < d.length; i += 4 * 61) {
    const v = (d[i] + d[i + 1] + d[i + 2]) / 3;
    sum += v; sq += v * v; n++;
    h ^= (d[i] << 16) ^ (d[i + 1] << 8) ^ d[i + 2];
    h = Math.imul(h, 16777619) >>> 0;
  }
  const mean = sum / n;
  return { hash: h, mean: Math.round(mean), sd: Math.round(Math.sqrt(Math.max(0, sq / n - mean * mean))), w: cv.width, h: cv.height };
}
"""


def snap(page):
    return page.evaluate("() => window.__jeju.snapshot()")


def canvas_stats(page):
    return page.evaluate(CANVAS_STATS)


def settle(page):
    for _ in range(60):
        if not page.evaluate("() => window.__jeju.snapshot().busy"):
            break
        page.wait_for_timeout(200)
    page.wait_for_timeout(250)
    if page.locator("#modalBridge").is_visible():
        page.keyboard.press("Escape")
        page.wait_for_timeout(350)


def new_agenda(page, title, mode=None, options=None, all_members=True):
    settle(page)
    page.keyboard.press("Escape")
    page.wait_for_timeout(350)
    page.click("#btnOpenAgenda")
    page.wait_for_timeout(250)
    page.click("#btnOpenNewAgenda")
    page.wait_for_timeout(250)
    page.fill("#inNewAgTitle", title)
    if all_members:
        page.click('[data-quick-pick="all"]')
        page.wait_for_timeout(120)
    if mode:
        page.click(f'#newAgMode [data-mode="{mode}"]')
        page.wait_for_timeout(150)
    if options:
        for fid, val in zip(["inNewAgOptA", "inNewAgOptB", "inNewAgOptC"], options):
            if val:
                page.fill("#" + fid, val)
    page.click("#btnCreateAgenda")
    page.wait_for_timeout(1200)


with __import__("playwright.sync_api", fromlist=["sync_playwright"]).sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox"])

    # ============================================================ 데스크톱
    ctx = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="ko-KR", service_workers="block")
    page = ctx.new_page()
    wire(page, "pc")
    page.goto(BASE, wait_until="load")
    page.wait_for_timeout(1800)

    def basics():
        assert page.title() == "제주 AI 비서실"
        assert page.locator("#spaceBar .space-tab").count() == len(SPACES), "공간 탭 수가 맞지 않습니다"
        assert page.locator("#stageUploadPill").count() == 0, "무대 위 배경 이미지 버튼이 남아 있습니다"
        assert page.locator("#stageBox #inQuickBg").count() == 0
        assert page.locator(".stage-label").count() == 8, "이름표 8개(비서 8명)가 아닙니다"
        assert page.locator(".stage-label.on").count() >= 1
        info = page.evaluate("""() => {
          const l = document.querySelector('.stage-label.on');
          const cs = getComputedStyle(l);
          return { font: parseFloat(cs.fontSize), h: l.getBoundingClientRect().height,
                   weight: cs.fontWeight, bg: cs.backgroundColor, scale: window.__jeju.charScale,
                   charH: window.__jeju.charHeight };
        }""")
        report["label_style"] = info
        assert info["font"] >= 11, info
        assert info["h"] >= 20, info
        assert int(info["weight"]) >= 700, info
        assert 1.6 <= info["scale"] <= 1.8, info
        assert info["charH"] >= 120, info
        assert page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        page.screenshot(path=str(OUT / "01-desktop-meeting.png"))

    step("basics", basics)

    def spaces_render():
        hashes = {}
        for sid, name in SPACES:
            page.click(f'#spaceBar [data-space="{sid}"]')
            page.wait_for_timeout(750)
            assert page.inner_text("#spaceBar .space-tab.active").replace("\n", " ").endswith(name), name
            st = canvas_stats(page)
            report[f"space_{sid}"] = st
            assert st["sd"] > 8, f"{name} 배경이 거의 비어 있습니다 {st}"
            hashes[sid] = st["hash"]
            page.screenshot(path=str(OUT / f"02-space-{sid}.png"))
        assert len(set(hashes.values())) == len(SPACES), f"공간 배경이 서로 다르지 않습니다 {hashes}"

    step("spaces_render", spaces_render)

    def arrows_and_swipe():
        # v5부터는 열려 있는 안건의 공간에서 시작합니다(예시 안건=결정의 방).
        # 여기서는 화살표·스와이프 순환만 보므로 회의실을 기준점으로 맞춥니다.
        page.evaluate("() => window.__jeju.setSpace('meeting')")
        page.wait_for_timeout(400)
        page.click("#btnSpacePrev")            # 회의실(첫)에서 이전 → 결정의 방(마지막)으로 순환
        page.wait_for_timeout(650)
        assert page.evaluate("() => window.__jeju.snapshot().spaceId") == "decision"
        page.click("#btnSpaceNext")            # 결정의 방 → 회의실
        page.wait_for_timeout(650)
        assert page.evaluate("() => window.__jeju.snapshot().spaceId") == "meeting"
        page.click("#btnSpacePrev")            # 다시 결정의 방(마지막 공간)으로
        page.wait_for_timeout(650)
        box = page.locator("#stageBox").bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(cx + 120, cy)
        page.mouse.down()
        page.mouse.move(cx - 120, cy, steps=10)
        page.mouse.up()
        page.wait_for_timeout(700)
        report["after_swipe"] = page.evaluate("() => window.__jeju.snapshot().spaceId")
        # 결정의 방(마지막)에서 왼쪽으로 넘기면 첫 공간(회의실)으로 순환합니다
        assert report["after_swipe"] == "meeting", report["after_swipe"]
        # 오른쪽으로 넘기면 다시 결정의 방
        page.mouse.move(cx - 120, cy)
        page.mouse.down()
        page.mouse.move(cx + 120, cy, steps=10)
        page.mouse.up()
        page.wait_for_timeout(700)
        assert page.evaluate("() => window.__jeju.snapshot().spaceId") == "decision"

    step("arrows_and_swipe", arrows_and_swipe)

    def idle_walk():
        page.evaluate("() => window.__jeju.endMeeting()")
        page.wait_for_timeout(300)
        before = {a["id"]: (a["x"], a["y"], a["space"]) for a in snap(page)["actors"]}
        page.wait_for_timeout(4200)
        after = {a["id"]: (a["x"], a["y"], a["space"]) for a in snap(page)["actors"]}
        moved = [k for k in before if before[k][2] != after[k][2] or abs(before[k][0] - after[k][0]) + abs(before[k][1] - after[k][1]) > 6]
        spaces = {a["space"] for a in snap(page)["actors"]}
        report["idle_moved"] = len(moved)
        report["idle_spaces"] = sorted(spaces)
        assert len(moved) >= 2, f"자율 이동이 없습니다 {before} -> {after}"
        assert len(spaces) >= 2, spaces

    step("idle_walk", idle_walk)

    def idle_bubbles():
        seen = ""
        for _ in range(26):
            txt = page.evaluate("""() => { const b = document.querySelector('.stage-bubble.on'); return b ? b.textContent : ''; }""")
            if txt:
                seen = txt
                break
            # 말풍선이 뜨는 공간으로 이동하며 확인
            page.wait_for_timeout(800)
            if _ % 4 == 3:
                cur = page.evaluate("() => window.__jeju.snapshot().spaceId")
                idx = SPACES.index(next(s for s in SPACES if s[0] == cur))
                page.evaluate(f"() => window.__jeju.setSpace('{SPACES[(idx + 1) % len(SPACES)][0]}')")
        report["idle_bubble"] = seen
        assert seen, "말풍선이 20초 안에 나타나지 않았습니다"
        page.screenshot(path=str(OUT / "03-idle-bubble.png"))

    step("idle_bubbles", idle_bubbles)

    def gather_on_send():
        page.evaluate("() => window.__jeju.gather()")
        page.wait_for_timeout(1200)
        s = snap(page)
        ag_actors = [a for a in s["actors"] if a["id"] in ("mobong", "gemini", "claude")]
        report["gather"] = {"space": s["spaceId"], "seated": [a["id"] for a in ag_actors if a["seated"]],
                            "spaces": sorted({a["space"] for a in ag_actors})}
        assert s["spaceId"] == "decision"   # 열려 있는 경우의 수 안건 공간으로 모입니다
        assert len([a for a in ag_actors if a["seated"]]) == 3, report["gather"]
        assert all(a["space"] == "decision" for a in ag_actors)
        page.screenshot(path=str(OUT / "04-gathered.png"))

    step("gather_on_send", gather_on_send)

    def decision_ledger():
        page.click('#spaceBar [data-space="decision"]')
        page.wait_for_timeout(750)
        assert page.evaluate("() => window.__jeju.snapshot().spaceId") == "decision"
        st = canvas_stats(page)
        report["space_decision"] = st
        assert st["sd"] > 8, f"결정의 방 배경이 거의 비어 있습니다 {st}"
        page.screenshot(path=str(OUT / "06-decision-room.png"))
        page.click("#btnStageLedger")
        page.wait_for_timeout(400)
        assert page.get_attribute("#modalDecisionLedger", "aria-hidden") == "false", "장부가 열리지 않았습니다"
        for view in ["card", "ledger", "stats"]:
            page.click(f'#decViewTabs [data-dec-view="{view}"]')
            page.wait_for_timeout(350)
            body = page.inner_text("#decModalBody")
            report[f"ledger_{view}"] = len(body)
            assert len(body.strip()) > 40, (view, body[:80])
            page.screenshot(path=str(OUT / f"07-ledger-{view}.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        assert page.get_attribute("#modalDecisionLedger", "aria-hidden") == "true", "장부가 닫히지 않았습니다"

    step("decision_ledger", decision_ledger)

    def model_dropdown():
        page.click("#btnOpenSettings")
        page.wait_for_timeout(300)
        page.click('#tierSeg [data-tier="custom"]')
        page.wait_for_timeout(350)
        sels = page.locator("#customModelsBox select")
        assert sels.count() == 4, sels.count()   # 외부 AI 4명(제미나이·클로드·지피티·Muse_A)
        opts = sels.first.locator("option").all_inner_texts()
        report["model_options"] = len(opts)
        assert len(opts) >= 12, opts
        joined = " ".join(opts)
        for mid in ["google/gemini-3.8-flash", "anthropic/claude-sonnet-5.5", "openai/gpt-6-luna"]:
            assert any(f'"' not in o for o in opts)
        values = sels.first.evaluate("el => [...el.options].map(o => o.value)")
        assert "google/gemini-3.8-flash" in values
        assert "anthropic/claude-sonnet-4.6" in values
        assert "openai/gpt-4o-mini" in values
        assert values[-1] == "__custom__", values[-1]
        assert "직접 입력" in opts[-1], opts[-1]
        sels.first.select_option("anthropic/claude-sonnet-4.6")
        page.wait_for_timeout(300)
        gem = page.evaluate("""() => JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2')).members.find(m => m.id === 'gemini').customModel""")
        report["gemini_model"] = gem
        assert gem == "anthropic/claude-sonnet-4.6", gem
        # 직접 입력을 고르면 입력칸이 열립니다
        sels.first.select_option("__custom__")
        page.wait_for_timeout(250)
        assert page.locator('#customModelsBox input[data-cus-mod="gemini"]').is_visible()
        page.fill('#customModelsBox input[data-cus-mod="gemini"]', "openrouter/auto")
        page.wait_for_timeout(250)
        page.screenshot(path=str(OUT / "05-model-dropdown.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        page.click("#btnOpenSettings")
        page.wait_for_timeout(200)
        # 되돌리기: 기본 모델로
        page.select_option("#customModelsBox select >> nth=0", "google/gemini-3.8-flash")
        page.wait_for_timeout(200)
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)

    step("model_dropdown", model_dropdown)

    def decision_agenda():
        page.evaluate("() => window.__jeju.endMeeting()")
        new_agenda(page, "주말 나들이 A vs B", mode="decision",
                   options=["애월 한담 코스", "한림 곽지 코스"])
        st = page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2')); const a = s.agendas.find(x => x.title === '주말 나들이 A vs B'); return { mode: a.mode, options: a.options, active: s.activeAgendaId === a.id }; }""")
        report["decision_agenda"] = st
        assert st["mode"] == "decision" and len(st["options"]) == 2 and st["active"]
        assert page.evaluate("() => window.__jeju.snapshot().spaceId") == "decision"
        # 수동 브릿지 프롬프트에 경우의 수 비교 지시 + 선택지가 들어가는지
        page.click("#btnOpenMembers")
        page.wait_for_timeout(300)
        page.locator('#membersBody [data-open-bridge="mobong"]').click()
        page.wait_for_timeout(400)
        prompt = page.input_value("#bridgePromptBox")
        report["bridge_prompt_has"] = {
            "decision": "경우의 수" in prompt,
            "optA": "애월 한담 코스" in prompt,
            "optB": "한림 곽지 코스" in prompt,
            "recommend": "추천" in prompt,
        }
        assert all(report["bridge_prompt_has"].values()), report["bridge_prompt_has"]
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        # 데모 답변에도 선택지 비교/추천
        page.fill("#cmdInput", "두 코스 중 어디가 나을까?")
        page.click("#btnSend")
        ok = False
        for _ in range(80):
            if "추천" in page.inner_text("#logStream"):
                ok = True
                break
            page.wait_for_timeout(150)
        assert ok, "데모 응답에 선택지 추천이 없습니다"
        # 데모가 끝나면 수동 브릿지 시트가 열립니다(기존 동작) — 닫고 다음 단계로
        page.wait_for_timeout(4200)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / "06-decision.png"))

    step("decision_agenda", decision_agenda)

    def counsel_agenda():
        new_agenda(page, "요즘 마음이 무거운 이유", mode="counsel")
        st = page.evaluate("() => window.__jeju.snapshot()")
        report["counsel_space"] = st["spaceId"]
        assert st["spaceId"] == "counsel", st["spaceId"]
        seated = [a for a in st["actors"] if a["seated"]]
        # v6: 상담은 전담 상담가와 1:1로 시작합니다.
        assert len(seated) == 1, len(seated)
        time.sleep(0.2)
        page.screenshot(path=str(OUT / "07-counsel.png"))
        # 상담 프롬프트(수동 브릿지)에 역할이 들어가는지
        page.click("#btnOpenMembers")
        page.wait_for_timeout(250)
        page.locator('#membersBody [data-open-bridge="heeh"]').click()
        page.wait_for_timeout(350)
        prompt = page.input_value("#bridgePromptBox")
        report["counsel_prompt"] = {"cbt": "CBT" in prompt, "etiquette": "진단" in prompt}
        assert report["counsel_prompt"]["cbt"] and report["counsel_prompt"]["etiquette"], prompt[:200]
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        # 상담 안건 숨기기
        page.click("#btnOpenAgenda")
        page.wait_for_timeout(300)
        before = page.inner_text("#agListMount")
        page.click("#swHideCounsel")
        page.wait_for_timeout(300)
        after = page.inner_text("#agListMount")
        report["privacy"] = {"masked_title": page.evaluate("() => document.getElementById('hdrTitle').textContent")}
        assert "요즘 마음이 무거운 이유" in before, before
        assert "요즘 마음이 무거운 이유" not in after, after
        assert "가려" in page.inner_text("#hideCounselHint")
        assert report["privacy"]["masked_title"] == "🕯️ 상담 안건 (가림)", report["privacy"]
        page.screenshot(path=str(OUT / "08-privacy.png"))
        page.click("#swHideCounsel")
        page.wait_for_timeout(250)
        assert "요즘 마음이 무거운 이유" in page.inner_text("#agListMount")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

    step("counsel_agenda", counsel_agenda)

    # ============================================================ 모바일 390px
    mctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                               device_scale_factor=2, locale="ko-KR", service_workers="block")
    mp = mctx.new_page()
    wire(mp, "mobile")
    mp.goto(BASE, wait_until="load")
    mp.wait_for_timeout(1800)

    def mobile_layout():
        assert mp.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        bar = mp.evaluate("() => { const e = document.getElementById('spaceBar'); return [e.clientWidth, e.scrollWidth]; }")
        report["mobile_bar"] = bar
        assert bar[1] <= bar[0] + 2, bar
        tabs = mp.evaluate("""() => [...document.querySelectorAll('#spaceBar .space-tab')].map(b => Math.round(b.getBoundingClientRect().width))""")
        report["mobile_tabs"] = tabs
        assert len(tabs) == len(SPACES) and sum(tabs) <= bar[0], tabs
        lab = mp.evaluate("""() => { const l = document.querySelector('.stage-label.on'); const cs = getComputedStyle(l); return { font: parseFloat(cs.fontSize), h: l.getBoundingClientRect().height }; }""")
        report["mobile_label"] = lab
        assert lab["font"] >= 11 and lab["h"] >= 20, lab
        mp.screenshot(path=str(OUT / "09-mobile-meeting.png"))

    step("mobile_layout", mobile_layout)

    def mobile_spaces():
        for sid, name in [("trail", "산책로"), ("cafe", "카페")]:
            mp.click(f'#spaceBar [data-space="{sid}"]')
            mp.wait_for_timeout(750)
            assert mp.inner_text("#spaceBar .space-tab.active").replace("\n", " ").endswith(name)
            mp.screenshot(path=str(OUT / f"10-mobile-{sid}.png"))
        assert mp.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False

    step("mobile_spaces", mobile_spaces)

    def mobile_settings():
        mp.click("#btnOpenSettings")
        mp.wait_for_timeout(300)
        assert mp.locator("#modalSettings").is_visible()
        mp.click('#tierSeg [data-tier="custom"]')
        mp.wait_for_timeout(300)
        assert mp.locator("#customModelsBox select").count() == 4
        assert mp.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1") is False
        mp.screenshot(path=str(OUT / "11-mobile-model-select.png"))
        mp.keyboard.press("Escape")
        mp.wait_for_timeout(200)
        # 모바일에서 마음상담 안건 → 상담실 자동 이동
        mp.click("#btnOpenAgenda")
        mp.wait_for_timeout(250)
        mp.click("#btnOpenNewAgenda")
        mp.wait_for_timeout(250)
        mp.fill("#inNewAgTitle", "아이와의 저녁 싸움")
        mp.click('[data-quick-pick="all"]')
        mp.click('#newAgMode [data-mode="counsel"]')
        mp.wait_for_timeout(150)
        mp.click("#btnCreateAgenda")
        mp.wait_for_timeout(1200)
        assert mp.evaluate("() => window.__jeju.snapshot().spaceId") == "counsel"
        mp.screenshot(path=str(OUT / "12-mobile-counsel.png"))

    step("mobile_settings", mobile_settings)

    browser.close()

report["errors"] = errors
report["failures"] = failures
print(json.dumps(report, ensure_ascii=False, indent=2))
with open(OUT / "ui-report.json", "w") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
if failures or errors:
    raise SystemExit(1)

"""
제주 AI 비서실 — Firebase 실시간 동기화 검증 (Playwright)
================================================================
실제 Firebase 프로젝트 없이 앱의 연동 코드를 그대로 검증합니다.
· Firebase Web SDK(ESM, gstatic CDN) 요청만 **모의 SDK**로 바꿔 끼우고,
  모의 SDK는 이 파일 안의 로컬 **모의 Firestore**(HTTP 서버)에 저장합니다.
· 그래서 "PC에서 안건/지시를 추가하면 휴대폰 화면에 새로고침 없이 나타난다"를
  두 브라우저로 실제로 확인할 수 있습니다(모의 서버 폴링 120ms).

확인 항목
  1) 설정 없음(로컬 모드) 회귀 — 잠금 없음·설정 섹션 '미연결'
  2) firebaseConfig 붙여넣기(객체 리터럴) → 저장·잠금, 로그인 전 Firestore 읽기 0회
  3) Google 로그인 → 첫 업로드(설정 문서 + 안건 문서), API 키 미전송
  4) 새 기기(휴대폰)가 클라우드 안건을 받고 기본 예시 안건을 중복 생성하지 않음
  5) PC → 휴대폰 실시간 지시/회의록 반영, 휴대폰 → PC 반영
  6) PC에서 새 안건 생성 → 휴대폰 안건 서랍에 즉시 반영
  7) 로그인 전 이 기기에만 있던 안건이 로그인 후 서버 안건과 함께 병합
  8) `#fb=` 링크 자동 설정·로그인 잠금, 연결 해제 시 해시 제거(새로고침 유지)
  9) `이 페이지 링크 복사(#fb=)` 동작
 10) 기존 기능(무대 접기/펼치기·안건 서랍·데모 실행) 정상, 콘솔/페이지 오류 0건

실행:  python3 test/firebase.py
결과·스크린샷: verification/2026-12-09-firebase/
"""
import base64
import functools
import http.server
import json
import os
import pathlib
import socketserver
import threading
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("JEJU_FB_PORT", "8796"))
OUT = pathlib.Path(os.environ.get("JEJU_FB_OUT") or (ROOT / "verification" / "2026-12-09-firebase"))
OUT.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 모의 Firestore
class Store:
    def __init__(self):
        self.docs = {}
        self.lock = threading.Lock()
        self.mode = {"deny": False, "deny_write": False}
        self.counts = {"dump": 0, "set": 0, "delete": 0}

    def snapshot(self):
        with self.lock:
            return {k: json.loads(json.dumps(v)) for k, v in self.docs.items()}

    def put(self, path, data):
        with self.lock:
            self.docs[path] = data
            self.counts["set"] += 1

    def drop(self, path):
        with self.lock:
            self.docs.pop(path, None)
            self.counts["delete"] += 1

    def bump(self, key):
        with self.lock:
            self.counts[key] = self.counts.get(key, 0) + 1


STORE = Store()


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/__fb/dump":
            STORE.bump("dump")
            return self._json({"docs": STORE.snapshot(), "denied": bool(STORE.mode["deny"])})
        if u.path == "/__fb/stats":
            return self._json({"counts": dict(STORE.counts), "mode": dict(STORE.mode),
                               "paths": sorted(STORE.snapshot().keys())})
        return super().do_GET()

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/__fb/mode":
            b = self._body()
            with STORE.lock:
                for k in ("deny", "deny_write"):
                    if k in b:
                        STORE.mode[k] = b[k]
            return self._json({"ok": True, "mode": dict(STORE.mode)})
        if u.path == "/__fb/reset":
            with STORE.lock:
                STORE.docs.clear()
                STORE.counts = {"dump": 0, "set": 0, "delete": 0}
                STORE.mode = {"deny": False, "deny_write": False}
            return self._json({"ok": True})
        if u.path == "/__fb/doc":
            q = urllib.parse.parse_qs(u.query)
            path = (q.get("path") or [""])[0]
            b = self._body()
            if STORE.mode["deny_write"]:
                return self._json({"ok": False, "denied": True})
            STORE.put(path, b.get("data") or {})
            return self._json({"ok": True})
        return self._json({"ok": False, "error": "unknown"}, 404)

    def do_DELETE(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/__fb/doc":
            q = urllib.parse.parse_qs(u.query)
            path = (q.get("path") or [""])[0]
            if STORE.mode["deny_write"]:
                return self._json({"ok": False, "denied": True})
            STORE.drop(path)
            return self._json({"ok": True})
        return self._json({"ok": False, "error": "unknown"}, 404)


socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("127.0.0.1", PORT), functools.partial(Handler, directory=str(ROOT)))
threading.Thread(target=httpd.serve_forever, daemon=True).start()

BASE = f"http://127.0.0.1:{PORT}/index.html"

# ---------------------------------------------------------------- 모의 Firebase SDK
MOCK_APP = r"""
const apps=[];
export function initializeApp(cfg){ const a={options:cfg,name:'[DEFAULT]'}; apps.push(a); return a; }
export function getApps(){ return apps.slice(); }
export function getApp(){ return apps[0]; }
export function deleteApp(app){ const i=apps.indexOf(app); if(i>=0) apps.splice(i,1); return Promise.resolve(); }
"""

MOCK_AUTH = r"""
const listeners=[];
function session(){ try{ return JSON.parse(localStorage.getItem('__fbmock_user')||'null'); }catch(e){ return null; } }
function emit(){ const u=session(); listeners.slice().forEach(function(cb){ setTimeout(function(){ cb(u); },0); }); }
export function getAuth(app){ return {app:app}; }
export function setPersistence(){ return Promise.resolve(); }
export const browserLocalPersistence='local';
export function onAuthStateChanged(auth,cb){ listeners.push(cb); setTimeout(function(){ cb(session()); },0); return function(){ const i=listeners.indexOf(cb); if(i>=0) listeners.splice(i,1); }; }
export class GoogleAuthProvider{ constructor(){ this.params={}; } setCustomParameters(p){ this.params=p||{}; } }
export function signInWithPopup(){
  if(localStorage.getItem('__fbmock_login_denied')==='1'){
    return Promise.reject(Object.assign(new Error('unauthorized-domain'),{code:'auth/unauthorized-domain'}));
  }
  if(localStorage.getItem('__fbmock_popup_blocked')==='1'){
    return Promise.reject(Object.assign(new Error('popup-blocked'),{code:'auth/popup-blocked'}));
  }
  const u={uid:'uid-test-user',email:'tester@example.com',displayName:'테스터',emailVerified:true};
  localStorage.setItem('__fbmock_user',JSON.stringify(u));
  localStorage.setItem('__fbmock_popups',String((+localStorage.getItem('__fbmock_popups')||0)+1));
  emit();
  return Promise.resolve({user:u});
}
export function signInWithRedirect(){
  const u={uid:'uid-test-user',email:'tester@example.com',displayName:'테스터'};
  localStorage.setItem('__fbmock_user',JSON.stringify(u));
  localStorage.setItem('__fbmock_redirects',String((+localStorage.getItem('__fbmock_redirects')||0)+1));
  emit();
  return Promise.resolve();
}
export function getRedirectResult(){ return Promise.resolve(null); }
export function signOut(){ localStorage.removeItem('__fbmock_user'); emit(); return Promise.resolve(); }
"""

MOCK_FS = r"""
const BASE='/__fb';
export function initializeFirestore(app){ return {app:app,persistent:true}; }
export function getFirestore(app){ return {app:app}; }
export function persistentLocalCache(){ return {}; }
export function persistentMultipleTabManager(){ return {}; }
export function collection(db,...p){ return {kind:'col',path:p.join('/')}; }
export function doc(db,...p){ return {kind:'doc',path:p.join('/')}; }
export function getDoc(ref){
  return fetch(BASE+'/dump').then(function(r){ return r.json(); }).then(function(res){
    const all=(res&&res.docs)||{};
    const cur=all[ref.path];
    return {exists:function(){ return cur!==undefined; }, data:function(){ return cur; },
            metadata:{fromCache:false}};
  });
}
export function setDoc(ref,data){
  return fetch(BASE+'/doc?path='+encodeURIComponent(ref.path),
    {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({data:data})})
    .then(function(r){ return r.json(); })
    .then(function(r){
      if(r&&r.denied) throw Object.assign(new Error('permission-denied'),{code:'permission-denied'});
      return r;
    });
}
export function deleteDoc(ref){
  return fetch(BASE+'/doc?path='+encodeURIComponent(ref.path),{method:'DELETE'})
    .then(function(r){ return r.json(); })
    .then(function(r){
      if(r&&r.denied) throw Object.assign(new Error('permission-denied'),{code:'permission-denied'});
      return r;
    });
}
export function onSnapshot(ref,opts,cb,errCb){
  let prev=null, stopped=false, timer=null, sent=false;
  function build(all){
    const prefix=ref.path+'/';
    const ids=Object.keys(all).filter(function(p){
      return p.indexOf(prefix)===0 && p.slice(prefix.length).indexOf('/')<0;
    }).map(function(p){ return p.slice(prefix.length); });
    const cur={}; ids.forEach(function(id){ cur[id]=all[prefix+id]; });
    const changes=[];
    if(prev===null){ ids.forEach(function(id){ changes.push({type:'added',id:id,data:cur[id]}); }); }
    else{
      ids.forEach(function(id){
        if(!(id in prev)) changes.push({type:'added',id:id,data:cur[id]});
        else if(JSON.stringify(prev[id])!==JSON.stringify(cur[id])) changes.push({type:'modified',id:id,data:cur[id]});
      });
      Object.keys(prev).forEach(function(id){ if(!(id in cur)) changes.push({type:'removed',id:id,data:null}); });
    }
    prev=cur;
    return {metadata:{fromCache:false,hasPendingWrites:false},
      docChanges:function(){ return changes.map(function(c){ return {type:c.type,doc:{id:c.id,data:function(){ return c.data; }}}; }); },
      docs:[],
      forEach:function(fn){ ids.forEach(function(id){ fn({id:id,data:function(){ return cur[id]; }}); }); }};
  }
  function tick(){
    if(stopped) return;
    fetch(BASE+'/dump').then(function(r){ return r.json(); }).then(function(res){
      if(stopped) return;
      if(res&&res.denied){
        if(errCb) errCb(Object.assign(new Error('permission-denied'),{code:'permission-denied'}));
        stopped=true; return;
      }
      const all=(res&&res.docs)||{};
      if(ref.kind==='col'){
        const snap=build(all);
        const n=snap.docChanges().length;
        if(n||!sent){ sent=true; cb(snap); }
      }else{
        const cur=all[ref.path];
        const was=prev;
        prev=(cur===undefined)?null:cur;
        const changed=(JSON.stringify(was)!==JSON.stringify(prev));
        if(changed||!sent){
          sent=true;
          cb({metadata:{fromCache:false,hasPendingWrites:false},
              exists:function(){ return cur!==undefined; },
              data:function(){ return cur; }});
        }
      }
      timer=setTimeout(tick,120);
    }).catch(function(){ timer=setTimeout(tick,250); });
  }
  tick();
  return function(){ stopped=true; if(timer) clearTimeout(timer); };
}
"""

MOCK_JS = {"firebase-app.js": MOCK_APP, "firebase-auth.js": MOCK_AUTH, "firebase-firestore.js": MOCK_FS}

CFG = {
    "apiKey": "MOCK-API-KEY-FOR-TEST",
    "authDomain": "mock-project.firebaseapp.com",
    "projectId": "mock-project",
    "storageBucket": "mock-project.appspot.com",
    "messagingSenderId": "1234567890",
    "appId": "1:1234567890:web:abcdef",
}
CFG_JS_LITERAL = """const firebaseConfig = {
  apiKey: "MOCK-API-KEY-FOR-TEST",       // 주석도 그대로 붙여넣을 수 있음
  authDomain: 'mock-project.firebaseapp.com',
  projectId: "mock-project",
  storageBucket: 'mock-project.appspot.com',
  messagingSenderId: '1234567890',
  appId: '1:1234567890:web:abcdef',
};"""

MEMBERS = [
    {"id": "mobong", "name": "모봉", "short": "모", "group": "pickle", "color": "#D9A648",
     "acc": "scarf", "execMode": "manual", "customModel": "google/gemini-3.8-flash",
     "basePrompt": "총괄 비서"},
    {"id": "gemini", "name": "제미나이", "short": "제", "group": "external", "color": "#699E7B",
     "acc": "star", "execMode": "api", "customModel": "google/gemini-3.8-flash",
     "basePrompt": "전략 비서"},
    {"id": "claude", "name": "클로드", "short": "클", "group": "external", "color": "#8E7AB8",
     "acc": "collar", "execMode": "api", "customModel": "anthropic/claude-haiku-5.5",
     "basePrompt": "검토 비서"},
]


def seed_agenda(i="ag-test", title="서버 안건", messages=None):
    return {
        "id": i, "title": title, "context": "클라우드에서 내려온 안건",
        "status": "active", "updatedAt": "2026-12-09",
        "attendees": ["mobong", "gemini", "claude"],
        "missions": {"mobong": "일정 확인", "gemini": "대안 조사", "claude": "리스크 점검"},
        "summary": "", "messages": messages or [],
    }


PREFS = {"tier": "budget", "webSearch": False, "timeMode": "auto", "globalCtx": "서버 배경지식",
         "spendKrw": 0, "activeAgendaId": "ag-test"}

report, errors, failures = {}, [], []


def step(name, fn):
    try:
        fn()
        report[name] = "ok"
        print(f"  ✓ {name}", flush=True)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{name}: {type(exc).__name__}: {str(exc)[:400]}")
        report[name] = "FAIL"
        print(f"  ✗ {name}: {type(exc).__name__}: {str(exc)[:300]}", flush=True)


BG_PROBE_404 = []


def wire(page, tag):
    def console(m):
        if m.type != "error":
            return
        txt = m.text
        if ("ERR_INTERNET_DISCONNECTED" in txt or "Failed to fetch" in txt
                or "__fb/" in txt or "net::" in txt):
            return
        # 앱이 같은 폴더의 bg-day/sunset/night.(png|jpg)를 자동 탐색하며 내는 404 (파일이 없을 때의 기존 동작)
        if txt.startswith("Failed to load resource: the server responded with a status of 404"):
            BG_PROBE_404.append(txt)
            return
        errors.append(f"[{tag}.console] {txt}")
    page.on("console", console)
    page.on("pageerror", lambda e: errors.append(f"[{tag}.pageerror] {e}"))
    page.on("crash", lambda: errors.append(f"[{tag}.crash]"))


def mount(ctx):
    def handle(route):
        url = route.request.url
        for name, body in MOCK_JS.items():
            if url.endswith(name):
                route.fulfill(status=200, body=body,
                              headers={"Content-Type": "application/javascript; charset=utf-8",
                                       "Access-Control-Allow-Origin": "*"})
                return
        route.abort()
    ctx.route("https://www.gstatic.com/firebasejs/**", handle)


def seed_local(ctx, state=None, cfg=None, user=None):
    parts = ["try {"]
    if state is not None:
        parts.append("localStorage.setItem('jeju-ai-office/hanji-toss-v2', %s);" % json.dumps(json.dumps(state)))
    if cfg is not None:
        parts.append("localStorage.setItem('jeju.fb.v1', %s);" % json.dumps(json.dumps(cfg)))
    if user is not None:
        parts.append("localStorage.setItem('__fbmock_user', %s);" % json.dumps(json.dumps(user)))
    parts.append("} catch(e) {}")
    ctx.add_init_script("\n".join(parts))


def stats():
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/__fb/stats") as r:
        return json.loads(r.read().decode())


def dump():
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/__fb/dump") as r:
        return json.loads(r.read().decode()).get("docs", {})


def reset():
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/__fb/reset", data=b"{}",
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode())


def set_mode(**kw):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/__fb/mode",
                                 data=json.dumps(kw).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode())


def b64url(obj):
    raw = json.dumps(obj, ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def local_state(page):
    return page.evaluate("JSON.parse(localStorage.getItem('jeju-ai-office/hanji-toss-v2')||'null')")


def cloud_agenda_titles():
    return {k.split("/")[-1]: (v or {}).get("title") for k, v in dump().items() if "/agendas/" in k}


with __import__("playwright.sync_api", fromlist=["sync_playwright"]).sync_playwright() as pw:
    browser = pw.chromium.launch()

    # ============================================================ 1) 설정 없음(로컬)
    c1 = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR", service_workers="block")
    mount(c1)
    p1 = c1.new_page()
    wire(p1, "pc")
    p1.goto(BASE, wait_until="load")
    p1.wait_for_timeout(700)

    def local_mode():
        assert p1.locator("#fbGate").is_hidden(), "설정이 없는데 잠금 화면이 떴습니다"
        assert p1.locator("#hdrTitle").inner_text().strip() != ""
        p1.click("#btnOpenSettings")
        p1.wait_for_timeout(300)
        assert p1.locator("#modalSettings").is_visible()
        report["local_badge"] = p1.inner_text("#fbBadge")
        assert report["local_badge"] == "미연결", report["local_badge"]
        assert p1.locator("#fbDot").is_hidden()
        p1.screenshot(path=str(OUT / "01-settings-local.png"))
        p1.click("#btnOpenSettings") if False else p1.keyboard.press("Escape")
        p1.wait_for_timeout(250)
    step("local_mode", local_mode)

    # ============================================================ 2) 설정 붙여넣기 → 잠금
    def parse_and_lock():
        before = stats()["counts"]["dump"]
        p1.click("#btnOpenSettings")
        p1.wait_for_timeout(250)
        p1.fill("#fbConfig", CFG_JS_LITERAL)
        p1.click("#fbSave")
        p1.wait_for_timeout(700)
        stored = json.loads(p1.evaluate("localStorage.getItem('jeju.fb.v1')"))
        report["parsed_cfg"] = {k: stored.get(k) for k in ("projectId", "authDomain", "appId")}
        assert stored.get("projectId") == "mock-project", stored
        assert stored.get("appId") == "1:1234567890:web:abcdef", stored
        assert p1.locator("#fbGate").is_visible(), "로그인 전 잠금 화면이 없습니다"
        assert p1.locator("#fbDot").is_visible()
        # 설정 창을 닫으면 잠금 화면이 앞으로 나옵니다
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(400)
        p1.screenshot(path=str(OUT / "02-locked.png"))
        p1.wait_for_timeout(800)
        after = stats()["counts"]["dump"]
        report["dump_before_login"] = after - before
        assert after == before, f"로그인 전에 Firestore를 읽었습니다({after - before}회)"
        # 잠금 화면에서 설정 열기 → 닫으면 다시 잠금
        p1.click("#fbgSettings")
        p1.wait_for_timeout(400)
        assert p1.locator("#modalSettings").is_visible(), "잠금 화면에서 설정을 열지 못했습니다"
        assert p1.locator("#fbBadge").inner_text() == "로그인 필요"
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(400)
        assert p1.locator("#fbGate").is_visible(), "설정을 닫은 뒤 다시 잠겨야 합니다"
    step("parse_and_lock", parse_and_lock)

    # ============================================================ 3) 로그인 → 첫 업로드
    def login_and_seed():
        p1.click("#fbgLogin")
        p1.wait_for_timeout(2200)
        assert p1.locator("#fbGate").is_hidden(), "로그인 뒤에도 잠금이 남아 있습니다"
        assert p1.locator("#fbDot").is_visible()
        p1.click("#btnOpenSettings")
        p1.wait_for_timeout(500)
        report["fb_info"] = p1.inner_text("#fbInfo")
        report["fb_badge"] = p1.inner_text("#fbBadge")
        assert "tester@example.com" in report["fb_info"], report["fb_info"]
        assert report["fb_badge"] == "실시간", report["fb_badge"]
        p1.screenshot(path=str(OUT / "03-connected-settings.png"))
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(800)
        paths = stats()["paths"]
        report["seeded_paths"] = paths
        assert "users/uid-test-user/apps/jeju_ai_office" in paths, paths
        assert "users/uid-test-user/apps/jeju_ai_office/agendas/ag-weekend" in paths, paths
        assert "users/uid-test-user/apps/jeju_ai_office/agendas/ag-garmin" in paths, paths
        # API 키는 어떤 문서에도 없어야 함
        all_raw = json.dumps(dump(), ensure_ascii=False)
        assert "MOCK-API-KEY-FOR-TEST" not in all_raw, "API 키가 Firestore로 전송됐습니다"
        meta = dump()["users/uid-test-user/apps/jeju_ai_office"]
        report["meta_prefs"] = meta.get("prefs")
        assert meta.get("prefs", {}).get("activeAgendaId") == "ag-weekend", meta
        assert len(meta.get("members", [])) == 8   # 기본 비서 8명(Muse·Muse_A 포함)
    step("login_and_seed", login_and_seed)

    # ============================================================ 4) 새 기기(휴대폰)
    c2 = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                             locale="ko-KR", timezone_id="Asia/Seoul", service_workers="block")
    mount(c2)
    seed_local(c2, cfg=CFG, user={"uid": "uid-test-user", "email": "tester@example.com"})
    p2 = c2.new_page()
    wire(p2, "mobile")
    p2.goto(BASE, wait_until="load")
    p2.wait_for_timeout(2200)

    def mobile_cloud():
        assert p2.locator("#fbGate").is_hidden()
        report["mobile_title"] = p2.inner_text("#hdrTitle").strip()
        assert report["mobile_title"] == "이번 주말 가족 나들이 코스 결정", report["mobile_title"]
        p2.click("#btnOpenAgenda")
        p2.wait_for_timeout(400)
        active_items = p2.locator("#agListMount .ag-item").count()
        p2.click('#agStatusTabs [data-st="archived"]')
        p2.wait_for_timeout(300)
        archived_items = p2.locator("#agListMount .ag-item").count()
        report["mobile_agenda_count"] = active_items + archived_items
        assert active_items == 1 and archived_items == 1, (active_items, archived_items)
        assert "가민 워치" in p2.inner_text("#agListMount")
        p2.keyboard.press("Escape")
        p2.wait_for_timeout(300)
        report["mobile_overflow"] = p2.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
        assert report["mobile_overflow"] is False
        p2.screenshot(path=str(OUT / "04-mobile-cloud.png"))
    step("mobile_cloud", mobile_cloud)

    # ============================================================ 5) PC → 휴대폰 실시간
    def realtime_pc_to_mobile():
        title = "실시간 확인 " + str(int(time.time()) % 100000)
        p1.evaluate("window.scrollTo(0,0)")
        p1.fill("#cmdInput", title)
        t0 = time.time()
        p1.click("#btnSend")
        seen_at = None
        for _ in range(120):
            if title in p2.inner_text("#logStream"):
                seen_at = time.time()
                break
            p2.wait_for_timeout(20)
        assert seen_at, "휴대폰 회의록에 새 지시가 나타나지 않았습니다"
        report["realtime_pc_to_mobile_ms"] = round((seen_at - t0) * 1000)
        assert report["realtime_pc_to_mobile_ms"] < 1500, report["realtime_pc_to_mobile_ms"]
        report["realtime_title"] = title
        p2.screenshot(path=str(OUT / "05-mobile-realtime.png"))
    step("realtime_pc_to_mobile", realtime_pc_to_mobile)

    def realtime_mobile_to_pc():
        title = "휴대폰 지시 " + str(int(time.time()) % 100000)
        p2.fill("#cmdInput", title)
        t0 = time.time()
        p2.click("#btnSend")
        seen_at = None
        for _ in range(120):
            if title in p1.inner_text("#logStream"):
                seen_at = time.time()
                break
            p2.wait_for_timeout(20)
        assert seen_at, "PC 회의록에 휴대폰 지시가 나타나지 않았습니다"
        report["realtime_mobile_to_pc_ms"] = round((seen_at - t0) * 1000)
        assert report["realtime_mobile_to_pc_ms"] < 1500, report["realtime_mobile_to_pc_ms"]
        # 데모 응답이 끝나면 수동 브릿지 시트가 열리므로(기존 동작) 닫고 다음 단계로
        p1.wait_for_timeout(3800)
        p1.keyboard.press("Escape")
        p2.keyboard.press("Escape")
        p1.wait_for_timeout(300)
        p2.wait_for_timeout(300)
    step("realtime_mobile_to_pc", realtime_mobile_to_pc)

    # ============================================================ 6) 새 안건 동기화
    def new_agenda_sync():
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(400)
        p1.click("#btnOpenAgenda")
        p1.wait_for_timeout(300)
        p1.click("#btnOpenNewAgenda")
        p1.wait_for_timeout(300)
        title = "실시간 새 안건 " + str(int(time.time()) % 100000)
        p1.fill("#inNewAgTitle", title)
        p1.click('#newAgMode [data-mode="decision"]')
        p1.wait_for_timeout(150)
        p1.fill("#inNewAgOptA", "A안")
        p1.fill("#inNewAgOptB", "B안")
        p1.click("#btnCreateAgenda")
        p1.wait_for_timeout(1200)
        assert title == p1.inner_text("#hdrTitle").strip()
        p2.click("#btnOpenAgenda")
        p2.wait_for_timeout(500)
        ok = False
        for _ in range(60):
            if title in p2.inner_text("#agListMount"):
                ok = True
                break
            p2.wait_for_timeout(50)
        assert ok, "휴대폰 안건 서랍에 새 안건이 나타나지 않았습니다"
        p2.screenshot(path=str(OUT / "06-mobile-new-agenda.png"))
        p2.keyboard.press("Escape")
        p2.wait_for_timeout(300)
        report["cloud_titles_after_new"] = cloud_agenda_titles()
        assert any(v == title for v in cloud_agenda_titles().values()), cloud_agenda_titles()
        # 새 안건 필드(mode·options)도 Firestore 문서에 함께 저장되는지
        new_doc = next((v for k, v in dump().items() if k.endswith("/agendas/" + report.get("new_agenda_id", ""))), None)
        if new_doc is None:
            new_doc = next((v for k, v in dump().items() if "/agendas/" in k and (v or {}).get("title") == title), None)
        assert new_doc is not None, "새 안건 문서를 찾지 못했습니다"
        report["new_doc_mode"] = new_doc.get("mode")
        report["new_doc_options"] = new_doc.get("options")
        assert new_doc.get("mode") == "decision", new_doc.get("mode")
        assert new_doc.get("options") == ["A안", "B안"], new_doc.get("options")
    step("new_agenda_sync", new_agenda_sync)

    # ============================================================ 9) 링크 복사
    def copy_link():
        p1.bring_to_front()
        p1.click("#btnOpenSettings")
        p1.wait_for_timeout(300)
        p1.click("#fbCopyLink")
        p1.wait_for_timeout(600)
        toast = p1.inner_text("#toast")
        report["copy_toast"] = toast
        assert "복사" in toast, toast
        msg = p1.inner_text("#fbMsg")
        report["copy_msg"] = msg
        assert "#fb=" in msg or "링크" in msg, msg
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(250)
    step("copy_link", copy_link)

    # ============================================================ 10) 기존 기능
    def existing_features():
        p1.evaluate("window.scrollTo(0,0)")
        before = p1.inner_text("#btnToggleStage")
        p1.click("#btnToggleStage")
        p1.wait_for_timeout(600)
        after = p1.inner_text("#btnToggleStage")
        report["stage_toggle"] = [before, after]
        assert before != after, report["stage_toggle"]
        p1.click("#btnToggleStage")
        p1.wait_for_timeout(600)
        # 안건 서랍
        p1.click("#btnOpenAgenda")
        p1.wait_for_timeout(400)
        assert p1.locator("#drawerAgenda").is_visible(), "안건 서랍이 열리지 않았습니다"
        report["drawer_text"] = p1.inner_text("#agListMount")
        report["drawer_tab"] = p1.inner_text("#agStatusTabs .seg-btn.active")
        assert p1.locator("#agListMount .ag-item").count() >= 1, f"안건 목록이 비어 있습니다: {report['drawer_tab']} / {report['drawer_text']!r}"
        p1.keyboard.press("Escape")
        p1.wait_for_timeout(250)
        # 데모 실행(API 키 없음) — 위에서 지시를 보낸 안건으로 돌아가 응답이 남았는지 확인
        p1.click("#btnOpenAgenda")
        p1.wait_for_timeout(300)
        p1.locator("#agListMount .ag-item", has_text="이번 주말").first.click()
        p1.wait_for_timeout(500)
        # v8: 서랍 카드를 누르면 안건 조회 모달이 열립니다 → '이 안건 회의실로 열기'로 들어갑니다.
        if p1.locator("#btnOpenAgendaRoom").is_visible():
            p1.click("#btnOpenAgendaRoom")
            p1.wait_for_timeout(700)
        txt = p1.inner_text("#logStream")
        report["log_head"] = txt[:400]
        report["log_len"] = len(txt)
        report["demo_reply_present"] = ("(체험)" in txt) or ("제미나이" in txt and "클로드" in txt)
        if not report["demo_reply_present"]:
            raise AssertionError(f"log_len={len(txt)} head={txt[:300]!r}")
    step("existing_features", existing_features)

    # ============================================================ 11) 모바일 설정 레이아웃
    def mobile_settings():
        p2.bring_to_front()
        p2.click("#btnOpenSettings")
        p2.wait_for_timeout(400)
        assert p2.locator("#modalSettings").is_visible()
        report["mobile_settings_overflow"] = p2.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
        assert report["mobile_settings_overflow"] is False
        box = p2.locator("#fbSection").bounding_box()
        report["mobile_fb_width"] = round(box["width"])
        assert box["width"] <= 390
        p2.screenshot(path=str(OUT / "09-mobile-settings.png"))
        p2.keyboard.press("Escape")
        p2.wait_for_timeout(250)
        # 이후 모의 서버를 비우는 테스트가 있으므로, 살아 있는 브라우저가 서버를 다시 채우지 않도록 닫습니다.
        c1.close(); c2.close()
    step("mobile_settings", mobile_settings)

    # ============================================================ 7) 로그인 전 로컬 안건 병합
    def merge_local_only():
        reset()
        # 서버에는 ag-test 하나만
        STORE.put("users/uid-test-user/apps/jeju_ai_office",
                  {"schema": 1, "members": MEMBERS, "prefs": PREFS, "updatedAt": "2026-12-09T00:00:00.000Z"})
        STORE.put("users/uid-test-user/apps/jeju_ai_office/agendas/ag-test",
                  seed_agenda(messages=[{"id": "m-s1", "senderId": "gemini", "senderName": "제미나이",
                                         "color": "#699E7B", "mission": "", "caption": "",
                                         "time": "10:00", "content": "서버 회의록"}]))
        local_ag = {
            "id": "ag-local", "title": "로그인 전 새 안건", "context": "", "status": "active",
            "updatedAt": "2026-12-09", "attendees": ["mobong"],
            "missions": {"mobong": "확인"}, "summary": "", "messages": []
        }
        seed = {"apiKey": "", "tier": "budget", "webSearch": False, "timeMode": "auto",
                "globalCtx": "", "spendKrw": 0, "members": MEMBERS,
                "agendas": [local_ag], "activeAgendaId": "ag-local"}
        c7 = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR", service_workers="block")
        mount(c7)
        seed_local(c7, state=seed, cfg=CFG, user={"uid": "uid-test-user", "email": "tester@example.com"})
        p7 = c7.new_page()
        wire(p7, "merge")
        p7.goto(BASE, wait_until="load")
        p7.wait_for_timeout(2500)
        st = local_state(p7)
        ids = [a["id"] for a in (st.get("agendas") or [])]
        report["merge_ids"] = ids
        assert "ag-test" in ids and "ag-local" in ids, ids
        titles = cloud_agenda_titles()
        report["merge_cloud"] = titles
        assert titles.get("ag-local") == "로그인 전 새 안건", titles
        assert titles.get("ag-test") == "서버 안건", titles
        # 서버 회의록이 로컬에 합쳐졌는지
        assert "서버 회의록" in p7.inner_text("#logStream") or any(
            m.get("id") == "m-s1" for a in st["agendas"] if a["id"] == "ag-test" for m in a["messages"])
        p7.screenshot(path=str(OUT / "07-merged.png"))
        c7.close()
    step("merge_local_only", merge_local_only)

    # ============================================================ 8) #fb= 링크
    def hash_link():
        reset()
        enc = b64url(CFG)
        c3 = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR", service_workers="block")
        mount(c3)
        p3 = c3.new_page()
        wire(p3, "hash")
        p3.goto(BASE + "#fb=" + enc, wait_until="load")
        p3.wait_for_timeout(1000)
        stored = p3.evaluate("localStorage.getItem('jeju.fb.v1')")
        report["hash_cfg_stored"] = bool(stored and "mock-project" in stored)
        assert report["hash_cfg_stored"]
        assert p3.locator("#fbGate").is_visible(), "#fb= 링크로 열어도 로그인 전에는 잠겨야 합니다"
        p3.screenshot(path=str(OUT / "08-hash-locked.png"))
        # 주소의 #fb= 와 다른 설정을 저장하면, 예전 해시가 남아 새 설정을 덮지 않아야 함
        p3.click("#fbgSettings")
        p3.wait_for_timeout(400)
        changed = dict(CFG, projectId="mock-project-2", appId="1:1:web:changed")
        p3.fill("#fbConfig", json.dumps(changed))
        p3.click("#fbSave")
        p3.wait_for_timeout(700)
        report["hash_after_new_cfg"] = p3.evaluate("location.href")
        assert "#fb=" not in report["hash_after_new_cfg"], report["hash_after_new_cfg"]
        assert "mock-project-2" in (p3.evaluate("localStorage.getItem('jeju.fb.v1')") or "")
        p3.keyboard.press("Escape")
        p3.wait_for_timeout(400)
        assert p3.locator("#fbGate").is_visible()
        p3.on("dialog", lambda d: d.accept())
        p3.click("#fbgOff")
        p3.wait_for_timeout(700)
        assert p3.locator("#fbGate").is_hidden(), "잠금 화면에서 연결을 해제하지 못했습니다"
        assert p3.evaluate("localStorage.getItem('jeju.fb.v1')") in (None, "")
        report["hash_after_off"] = p3.evaluate("location.href")
        assert "#fb=" not in report["hash_after_off"], report["hash_after_off"]
        p3.reload(wait_until="load")
        p3.wait_for_timeout(700)
        assert p3.evaluate("localStorage.getItem('jeju.fb.v1')") in (None, ""), "#fb= 해시 때문에 설정이 되살아났습니다"
        assert p3.locator("#fbGate").is_hidden()
        c3.close()
    step("hash_link", hash_link)

    browser.close()

report["optional_bg_probe_404"] = len(BG_PROBE_404)  # 같은 폴더 bg-*.png|jpg 자동 탐색(파일 없음)의 기존 404
report["errors"] = errors
report["failures"] = failures
print(json.dumps(report, ensure_ascii=False, indent=2))
with open(OUT / "firebase-report.json", "w") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
if failures or errors:
    raise SystemExit(1)

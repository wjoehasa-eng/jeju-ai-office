/**
 * [제주 AI 비서실] 피클 회의 브릿지 — Google Apps Script 웹앱
 * ==========================================================================
 * 앱(https://wjoehasa-eng.github.io/jeju-ai-office/)이 피클 그룹(희희파워·모봉·꿈동감동)을
 * 부를 때, 복사·붙여넣기 창 대신 이 웹앱에 [pending] 요청을 보냅니다.
 *
 * 시트: pickle_queue
 *   id | created_at | agenda_id | agenda_title | mode | target_id | target_name
 *   | directive | prompt | status | reply | replied_at
 *
 * 동작
 *   GET  ?status=pending&agenda_id=...   → { ok:true, rows:[ … ] }
 *   POST { action:"enqueue", … }         → 대기 행 추가 (status=pending)
 *   POST { action:"reply", id, reply }   → 해당 행에 답변 기록 (status=done)
 *   POST { action:"ack", id }            → 앱이 회의록에 합친 뒤 status=ingested
 *   POST { action:"ping" }               → { ok:true, now }
 *
 * 설치
 *   1) 이 시트에서 확장 프로그램 → Apps Script 를 엽니다.
 *   2) 기본 Code.gs 내용을 지우고 이 파일 전체를 붙여넣습니다.
 *   3) 저장(Ctrl+S) 후 오른쪽 위 [배포] → [새 배포]
 *        · 유형: 웹 앱
 *        · 실행 계정: 나
 *        · 액세스 권한: 모든 사용자
 *      → 배포 → 웹 앱 URL(.../exec)을 복사합니다.
 *   4) 비서실 앱 → 설정 → 🧩 피클 시트 브릿지 에 URL을 붙여넣고 [저장]합니다.
 *
 * 피클이 답을 쓰는 방법 (둘 중 하나)
 *   · 앱이 보낸 행의 reply 열에 답을 쓰고 status 를 done 으로 바꿉니다.
 *   · 또는 웹앱에 POST { action:"reply", id:"…", reply:"…" } 를 보냅니다.
 *   비서실 앱은 대기 중인 요청이 있으면 5초마다 이 시트를 확인해
 *   답변이 채워진 행을 회의록에 합치고 상태를 ingested 로 바꿉니다.
 */

var SHEET_NAME = 'pickle_queue';
/* 시트에 묶인(bound) 스크립트가 아니어도 동작하도록 스프레드시트 ID를 스크립트 속성에서 읽습니다.
   공개 저장소에 시트 ID를 적지 않기 위해 기본값은 비워 둡니다.
   설정: 편집기 왼쪽 '프로젝트 설정' → '스크립트 속성' → 이름 SPREADSHEET_ID, 값 <시트 주소의 /d/ 와 /edit 사이 값> */
var SPREADSHEET_ID = '';
var HEADERS = [
  'id', 'created_at', 'agenda_id', 'agenda_title', 'mode', 'target_id',
  'target_name', 'directive', 'prompt', 'status', 'reply', 'replied_at'
];

/* ------------------------------------------------------------------ 웹앱 진입 */

function doGet(e) {
  try {
    var sheet = ensureSheet_();
    var params = (e && e.parameter) || {};
    var rows = readRows_(sheet);
    if (params.id) rows = rows.filter(function (r) { return r.id === String(params.id); });
    if (params.agenda_id) rows = rows.filter(function (r) { return r.agenda_id === String(params.agenda_id); });
    if (params.status) {
      var want = String(params.status).toLowerCase();
      rows = rows.filter(function (r) { return String(r.status).toLowerCase() === want; });
    }
    return jsonOut_({ ok: true, count: rows.length, rows: rows, now: new Date().toISOString() });
  } catch (err) {
    return jsonOut_({ ok: false, error: String(err && err.message || err) });
  }
}

function doPost(e) {
  try {
    var body = parseBody_(e);
    var action = String(body.action || (e && e.parameter && e.parameter.action) || '').toLowerCase();
    var lock = LockService.getScriptLock();
    lock.waitLock(15000);
    try {
      var sheet = ensureSheet_(body);
      if (action === 'enqueue' || action === 'request') return jsonOut_(enqueue_(sheet, body));
      if (action === 'reply' || action === 'answer') return jsonOut_(reply_(sheet, body));
      if (action === 'ack' || action === 'ingest') return jsonOut_(ack_(sheet, body));
      if (action === 'ping' || !action) return jsonOut_({ ok: true, now: new Date().toISOString() });
      return jsonOut_({ ok: false, error: 'unknown action: ' + action });
    } finally {
      try { lock.releaseLock(); } catch (e2) {}
    }
  } catch (err) {
    return jsonOut_({ ok: false, error: String(err && err.message || err) });
  }
}

/* ------------------------------------------------------------------ 동작 */

function enqueue_(sheet, body) {
  var id = String(body.id || ('pickle-' + Date.now() + '-' + Math.floor(Math.random() * 1e6)));
  var now = String(body.created_at || new Date().toISOString());
  var values = [
    id,
    now,
    String(body.agenda_id || ''),
    String(body.agenda_title || ''),
    String(body.mode || 'meeting'),
    String(body.target_id || ''),
    String(body.target_name || ''),
    String(body.directive || ''),
    String(body.prompt || ''),
    'pending',
    '',
    ''
  ];
  var row = findRow_(sheet, id);
  if (row > 0) {
    // 같은 id 가 이미 있으면 새로 만들지 않고 대기 상태로 되돌립니다.
    sheet.getRange(row, 10, 1, 3).setValues([['pending', '', '']]);
    return { ok: true, id: id, row: row, duplicated: true };
  }
  sheet.appendRow(values);
  return { ok: true, id: id, row: sheet.getLastRow() };
}

function reply_(sheet, body) {
  var id = String(body.id || '');
  if (!id) return { ok: false, error: 'id is required' };
  var row = findRow_(sheet, id);
  if (row < 1) return { ok: false, error: 'row not found: ' + id };
  var reply = String(body.reply || body.answer || '');
  var status = String(body.status || 'done');
  var at = String(body.replied_at || new Date().toISOString());
  sheet.getRange(row, 10, 1, 3).setValues([[status, reply, at]]);
  return { ok: true, id: id, row: row, status: status };
}

function ack_(sheet, body) {
  var id = String(body.id || '');
  if (!id) return { ok: false, error: 'id is required' };
  var row = findRow_(sheet, id);
  if (row < 1) return { ok: false, error: 'row not found: ' + id };
  sheet.getRange(row, 10).setValue(String(body.status || 'ingested'));
  return { ok: true, id: id, row: row };
}

/* ------------------------------------------------------------------ 도우미 */

function ensureSheet_(body) {
  var ss = null;
  try {
    ss = SpreadsheetApp.getActiveSpreadsheet();
  } catch (e) {}
  if (!ss) {
    var sid = (body && body.spreadsheet_id) || SPREADSHEET_ID;
    if (!sid) {
      try { sid = PropertiesService.getScriptProperties().getProperty('SPREADSHEET_ID') || ''; } catch (e2) { sid = ''; }
    }
    if (sid) ss = SpreadsheetApp.openById(String(sid));
  }
  if (!ss) throw new Error('스프레드시트를 찾지 못했습니다. 시트에 연결된 스크립트인지, 스크립트 속성 SPREADSHEET_ID 가 있는지 확인하세요.');
  var sheet = ss.getSheetByName(SHEET_NAME);
  if (!sheet) sheet = ss.insertSheet(SHEET_NAME);
  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]);
    sheet.setFrozenRows(1);
  } else {
    var head = sheet.getRange(1, 1, 1, HEADERS.length).getValues()[0];
    var empty = HEADERS.every(function (h, i) { return !String(head[i] || '').trim(); });
    if (empty) sheet.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]);
  }
  return sheet;
}

function readRows_(sheet) {
  var last = sheet.getLastRow();
  if (last < 2) return [];
  var values = sheet.getRange(2, 1, last - 1, HEADERS.length).getValues();
  var out = [];
  values.forEach(function (r, i) {
    var id = String(r[0] || '').trim();
    if (!id) return;
    var obj = { row: i + 2 };
    HEADERS.forEach(function (h, c) {
      var v = r[c];
      if (v instanceof Date) v = v.toISOString();
      obj[h] = v === null || v === undefined ? '' : String(v);
    });
    out.push(obj);
  });
  return out;
}

function findRow_(sheet, id) {
  var last = sheet.getLastRow();
  if (last < 2) return 0;
  var ids = sheet.getRange(2, 1, last - 1, 1).getValues();
  for (var i = 0; i < ids.length; i++) {
    if (String(ids[i][0] || '').trim() === id) return i + 2;
  }
  return 0;
}

function parseBody_(e) {
  var raw = (e && e.postData && e.postData.contents) || '';
  if (!raw) return {};
  try { return JSON.parse(raw); } catch (err) {}
  // Content-Type: text/plain 으로 보낸 경우에도 JSON 을 그대로 읽습니다.
  try {
    var s = raw.trim();
    if (s.charAt(0) === '{') return JSON.parse(s);
  } catch (err2) {}
  // form-urlencoded 폴백
  try {
    var out = {};
    raw.split('&').forEach(function (pair) {
      if (!pair) return;
      var idx = pair.indexOf('=');
      var k = decodeURIComponent((idx < 0 ? pair : pair.slice(0, idx)).replace(/\+/g, ' '));
      var v = idx < 0 ? '' : decodeURIComponent(pair.slice(idx + 1).replace(/\+/g, ' '));
      if (k) out[k] = v;
    });
    return out;
  } catch (err3) {
    return {};
  }
}

function jsonOut_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

/**
 * 시트를 처음 준비할 때 한 번 실행해도 됩니다(헤더 생성).
 */
function setup() {
  var sheet = ensureSheet_();
  var n = sheet.getMaxRows() - sheet.getLastRow();
  if (n > 500) sheet.insertRowsAfter(sheet.getLastRow(), 500);
  return 'ready: ' + SHEET_NAME + ' (' + HEADERS.length + ' columns)';
}

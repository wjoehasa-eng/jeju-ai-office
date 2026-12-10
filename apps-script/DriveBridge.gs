/**
 * 제주 AI 비서실 — ☁️ 구글 드라이브 대용량 첨부 브리지 (Apps Script 웹 앱)
 * ==========================================================================
 * 앱(index.html)이 사진·PDF를 Firestore 문서(1MB 한도)에 직접 넣지 않고,
 * 사용자 본인 구글 드라이브의 「제주AI비서실_첨부파일」 폴더에 올려 두고
 * 파일 ID만 안건 문서에 남기기 위한 서버입니다.
 *
 *  · POST { action: "upload", name, mimeType, base64, agendaId }
 *      → 내 드라이브 「제주AI비서실_첨부파일」 폴더(없으면 자동 생성)에 저장
 *      → { ok: true, fileId, name, mimeType, size, viewUrl }
 *
 *  · POST { action: "delete", fileId }
 *      → 이 브리지 폴더 안의 파일만 휴지통으로 (다른 파일은 건드리지 않음)
 *      → { ok: true, fileId, trashed: true }
 *
 *  · POST { action: "ping" } 또는 GET ?action=ping
 *      → 연결 테스트 { ok: true, version, folder, count }
 *
 *  · GET ?id=<fileId>
 *      → { ok: true, base64, mimeType, name, size }  (미리보기·AI 멀티모달 전송용)
 *
 * 개인정보 보호
 *  · 폴더 ID·이메일·웹 앱 주소는 이 파일에 적지 않습니다(공개 저장소 파일).
 *  · 파일은 사용자 드라이브에 비공개로 저장되며, 이 웹 앱을 통해서만 읽습니다.
 *  · 읽기·삭제는 이 브리지가 만든 폴더 안의 파일로만 제한합니다.
 *    (웹 앱을 아무나 열 수 있어도 다른 드라이브 파일 ID로는 접근할 수 없습니다.)
 *
 * 배포 (처음 한 번)
 *  1. https://script.google.com → 새 프로젝트 → 이 파일 전체를 붙여넣고 저장
 *  2. 배포 → 새 배포 → 유형「웹 앱」 · 실행 계정「나」 · 액세스 권한「모든 사용자」
 *  3. 나온 웹 앱 URL(…/exec)을 앱 ⚙️ 설정 → ☁️ 드라이브 첨부 저장소에 붙여넣고 [연결 테스트]
 * ==========================================================================
 */

var DRIVE_BRIDGE_VERSION = 1;
var FOLDER_NAME = '제주AI비서실_첨부파일';   // 내 드라이브에 만들어지는 폴더 이름
var MAX_BYTES = 20 * 1024 * 1024;           // 파일 한 개 한도 (20MB)
var NAME_MAX = 120;

/* ---------------------------------------------------------------- 응답 도우미 */
function jsonOut_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function errText_(err) {
  return String((err && err.message) || err || '알 수 없는 오류');
}

/* ---------------------------------------------------------------- 폴더 */
function ensureFolder_() {
  var it = DriveApp.getFoldersByName(FOLDER_NAME);
  if (it.hasNext()) return it.next();
  return DriveApp.createFolder(FOLDER_NAME);
}

function folderFileCount_(folder) {
  try {
    var files = folder.getFiles();
    var n = 0;
    while (files.hasNext() && n < 1000) { files.next(); n++; }
    return n;
  } catch (e) { return -1; }
}

/* 이 브리지 폴더 안의 파일인지 확인 — 다른 드라이브 파일을 읽거나 지우지 못하게 합니다. */
function assertInFolder_(file) {
  var parents = file.getParents();
  while (parents.hasNext()) {
    if (parents.next().getName() === FOLDER_NAME) return true;
  }
  throw new Error('이 브리지 폴더의 파일이 아니라 처리하지 않습니다');
}

function safeName_(raw) {
  var name = String(raw || '').replace(/[\\\/:*?"<>|\r\n\t]/g, ' ').replace(/\s+/g, ' ').trim();
  if (!name) name = '첨부파일';
  return name.length > NAME_MAX ? name.slice(0, NAME_MAX) : name;
}

function stripDataUrl_(s) {
  var v = String(s || '');
  var i = v.indexOf(',');
  if (v.slice(0, 5) === 'data:' && i > 0) return v.slice(i + 1);
  return v;
}

/* ---------------------------------------------------------------- 업로드 */
function uploadFile_(body) {
  var base64 = stripDataUrl_(body.base64);
  if (!base64) throw new Error('파일 내용(base64)이 비어 있습니다');

  var approx = Math.round(base64.replace(/\s/g, '').length * 0.75);
  if (approx > MAX_BYTES) {
    throw new Error('파일이 너무 큽니다 (' + (Math.round(approx / 1048576 * 10) / 10) + 'MB · 한도 ' + (MAX_BYTES / 1048576) + 'MB)');
  }

  var name = safeName_(body.name);
  var mime = String(body.mimeType || 'application/octet-stream');
  var blob = Utilities.newBlob(Utilities.base64Decode(base64), mime, name);
  var folder = ensureFolder_();
  var file = folder.createFile(blob);

  /* 안건 ID만 설명에 남깁니다(개인정보 없음) — 나중에 정리할 때 참고용. */
  try {
    if (body.agendaId) file.setDescription('jeju-ai-office agenda: ' + String(body.agendaId).slice(0, 60));
  } catch (e) {}

  return {
    ok: true,
    fileId: file.getId(),
    name: file.getName(),
    mimeType: file.getMimeType() || mime,
    size: file.getSize(),
    viewUrl: file.getUrl()
  };
}

/* ---------------------------------------------------------------- 삭제 */
function deleteFile_(body) {
  var id = String(body.fileId || '').replace(/\s/g, '');
  if (!id) throw new Error('fileId가 없습니다');
  var file;
  try { file = DriveApp.getFileById(id); }
  catch (e) { throw new Error('그 파일을 찾지 못했습니다 (이미 지웠거나 다른 계정의 파일)'); }

  assertInFolder_(file);
  file.setTrashed(true);
  return { ok: true, fileId: id, trashed: true };
}

/* ---------------------------------------------------------------- 읽기 */
function readFile_(fileId) {
  var id = String(fileId || '').replace(/\s/g, '');
  if (!id) throw new Error('id가 없습니다');
  var file;
  try { file = DriveApp.getFileById(id); }
  catch (e) { throw new Error('그 파일을 찾지 못했습니다'); }

  assertInFolder_(file);
  var size = file.getSize();
  if (size > MAX_BYTES) {
    throw new Error('파일이 너무 큽니다 (' + (Math.round(size / 1048576 * 10) / 10) + 'MB · 한도 ' + (MAX_BYTES / 1048576) + 'MB)');
  }

  var blob = file.getBlob();
  return {
    ok: true,
    fileId: id,
    name: file.getName(),
    mimeType: blob.getContentType() || 'application/octet-stream',
    size: size,
    base64: Utilities.base64Encode(blob.getBytes())
  };
}

/* ---------------------------------------------------------------- 진입점 */
function doPost(e) {
  try {
    var body = {};
    try { body = JSON.parse((e && e.postData && e.postData.contents) || '{}') || {}; }
    catch (parseErr) { return jsonOut_({ ok: false, error: 'JSON 형식이 아닙니다' }); }

    var action = String(body.action || 'upload');
    if (action === 'upload') return jsonOut_(uploadFile_(body));
    if (action === 'delete') return jsonOut_(deleteFile_(body));
    if (action === 'ping') return jsonOut_(ping_());
    return jsonOut_({ ok: false, error: '알 수 없는 action: ' + action });
  } catch (err) {
    return jsonOut_({ ok: false, error: errText_(err) });
  }
}

function doGet(e) {
  try {
    var p = (e && e.parameter) || {};
    if (String(p.action || '') === 'ping') return jsonOut_(ping_());
    return jsonOut_(readFile_(p.id));
  } catch (err) {
    return jsonOut_({ ok: false, error: errText_(err) });
  }
}

function ping_() {
  var folder = ensureFolder_();
  return {
    ok: true,
    version: DRIVE_BRIDGE_VERSION,
    folder: folder.getName(),
    count: folderFileCount_(folder),
    maxMb: Math.round(MAX_BYTES / 1048576)
  };
}

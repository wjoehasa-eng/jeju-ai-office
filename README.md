# 제주 AI 비서실

염색 한지 공예 무대 위에서 비서들이 안건을 논의하는 개인용 PWA.
토스 스타일의 3계층 UI(헤더 · 무대/회의록 · 바텀 커맨드바) 위에 안건 회의실이 얹혀 있습니다.

## 화면 (3계층)

- **Layer 1 — 미니멀 헤더(56px)**: 안건 선택 버튼(상태 점 + 제목), 참석 인원/참석자 시트 버튼, 설정 버튼.
- **Layer 1 — 메인**: 16:9 한지 공예 무대(canvas, 1280×720). 비서 캐릭터가 원탁 회의석과 라운지 자리를 오가고
  말풍선으로 짧게 대화합니다. 무대는 `▲ 무대 접기`로 접을 수 있고, `🖼️ 배경 이미지 적용`으로 배경을 바로 바꿉니다.
  무대 아래에는 안건 요약 아코디언과 회의록 스트림이 이어집니다.
- **Layer 1 — 스티키 바텀 커맨드바**: 대상(참석자 전원/개별)과 지시 프리셋(의견·자료조사·비판검토·최종정리) 선택,
  지시문 입력 후 `↑` 전송.
- **Layer 2 — 안건 서랍(왼쪽)**: 진행 중·보류·완료 탭, 안건 선택, 새 안건 열기, 종결.
- **Layer 2 — 참석자·역할 시트**: 참석 소집/휴식 토글, 역할(미션) 지정, 비서 영입, `🗜️ 중간 요약 압축`.
- **Layer 2 — 수동 브릿지 시트**: 수동 모드 비서에게 보낼 프롬프트 복사 → 외부 앱 답변 붙여넣기 → 회의록 기록(0원).
- **Layer 3 — 설정 모달**: AI 화력 등급(⚡ 초가성비 / 🧠 주력 실무급 / ⚙️ 개별 설정), OpenRouter API 키,
  웹 검색(`:online`) 토글, 누적 예상 사용 금액, 한지 배경 이미지(낮/노을/밤, IndexedDB 저장),
  기본 배경지식, JSON 백업/복원, 다른 앱 바로가기.

## 비용·API

- API 키를 넣지 않으면 **무료 데모 모드**로 동작합니다(정해진 예시 응답 + 캐릭터 말풍선 연출).
- `⚙️ 설정`에 OpenRouter 키를 넣으면 외부 AI 비서가 실제로 답합니다.
  키는 이 브라우저의 `localStorage`(`jeju-ai-office/hanji-toss-v2`)에만 저장되고 서버로 전송되지 않습니다.
- 화력 등급에 따라 호출 모델이 달라집니다.
  - ⚡ 초가성비: `google/gemini-3.8-flash`, `anthropic/claude-haiku-5.5`, `openai/gpt-6-luna`
  - 🧠 주력 실무급: `google/gemini-4-neon`, `anthropic/claude-sonnet-5.5`, `openai/gpt-6.2-sol`
  - ⚙️ 개별 설정: 비서마다 모델 ID 직접 지정
- 답변마다 토큰 사용량으로 예상 금액(원)을 계산해 회의록 캡션과 누적 금액에 반영합니다(환율 1,400원 기준).

## 저장

- 앱 상태(비서·안건·회의록·API 키·설정)는 `localStorage` 키 `jeju-ai-office/hanji-toss-v2`.
  이전 한지 라이브 스테이지 버전의 키는 `jeju-hanji-stage/v1`이라 저장 데이터는 이어지지 않습니다.
- 배경 이미지는 IndexedDB(`jejuHanjiBgDB`)에 저장되고, 같은 폴더에 `bg-day.png`·`bg-sunset.png`·`bg-night.png`를
  두면 자동으로 적용됩니다.

## 🔥 Firebase 실시간 동기화 (선택)

`⚙️ 설정 → 🔥 Firebase 실시간 동기화`에 Firebase 콘솔의 `firebaseConfig`를 그대로 붙여넣고
**[저장하고 연결] → [Google 로그인]** 하면, 같은 Google 계정으로 연 PC와 휴대폰 사이에
안건·회의록·비서 목록·요약 메모리·내 배경지식·화력 등급이 **새로고침 없이** 이어집니다.

- **동기화**: 안건(`missions`·회의록/응답), 비서 목록, 요약 메모리, 내 배경지식, 화력 등급·수동 모드·웹 검색·누적 금액 등 앱 상태.
- **이 기기에만**: OpenRouter API 키(`localStorage`), 한지 배경 이미지(IndexedDB), Firebase 설정 자체.
- **경로**: `users/{uid}/apps/jeju_ai_office`(설정·비서) + `.../apps/jeju_ai_office/agendas/{id}`(안건별 문서).
  `내 캘린더(personal-calendar)`의 `users/{uid}/events…`와 겹치지 않아, **같은 Firebase 프로젝트와 같은 `firestore.rules`를 그대로 쓸 수 있습니다**
  (`match /users/{uid}/{document=**} { allow read, write: if isOwner(uid); }`). 보안 규칙을 고칠 필요가 없습니다.
- **`#fb=` 링크**: 설정의 **[이 페이지 링크 복사(#fb=)]** 로 만든 링크를 열면 Firebase 설정을 다시 치지 않아도 됩니다
  (로그인은 그 기기에서 따로). `내 캘린더`에서 쓰던 `#fb=` 링크의 `#fb=...` 부분을 이 앱 주소 뒤에 그대로 붙여도 됩니다.
- 로그인 전에는 클라우드를 읽지 않으며, 로그인 잠금 화면에서 **[이 기기에서만 쓰기]** 를 누르면 설정과 URL의 `#fb=`가 함께 지워져
  새로고침해도 되살아나지 않습니다. 서버가 비어 있을 때만 이 기기 상태를 처음 올리고, 서버에 데이터가 있으면 먼저 불러와
  id·수정 시각 기준으로 안전하게 합칩니다(회의록은 id 기준 합집합).

## 구성

| 파일 | 설명 |
| --- | --- |
| `index.html` | 앱 전체 (단일 파일, 빌드 없음) — 3계층 UI + 무대 캔버스 |
| `manifest.webmanifest` | PWA 설치 정보 (이름 `AI 비서실`, 테마 `#0F141B`) |
| `sw.js` | 서비스 워커 오프라인 캐시 (`jeju-ai-office-v6`, Firebase/Google 도메인은 캐시 제외) |
| `icon-192.png`, `icon-512.png` | 홈 화면 아이콘 |
| `jeju-ai-office-team.jpg` | 공유 미리보기(og:image) · 원본 일러스트 |
| `empty-desk.jpg` | 이전 버전에서 쓰던 빈 책상 이미지(현재 미사용, 보존) |

## 실행

정적 파일이므로 아무 정적 서버로 열면 됩니다.

```sh
python3 -m http.server 8000
```

배포: `https://wjoehasa-eng.github.io/jeju-ai-office/` (GitHub Pages, `main` 브랜치 루트).

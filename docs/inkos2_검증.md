# InkOS 2.0 런타임 검증 (통합설계 P2)

작성: 2026-12-02 · 결과: **성공** — 한국어 장 1개 생성, 지정 분량 준수, 비용 $0.74.
단, 고정 커밋의 CLI `write next` 가 그대로는 동작하지 않아 **로컬 패치 1줄**을 넣었다(§1.3).

## 1. 빌드

### 1.1 고정 커밋

| 항목 | 값 |
|---|---|
| 저장소 | https://github.com/Narcooo/inkos |
| 커밋 | `21bc2d2a9cde9cdbb31a40b970cd96229d35cf71` (2026-11-30 11:25 +0800, "Apply and validate the same normalized interactive-film edit") |
| 버전 | 루트·core·cli `package.json` 모두 `2.0.0` |
| 위치 | `vendor/inkos2/` (git 클론, detached HEAD) |
| 최신 여부 | 2026-12-02 GitHub master 를 다시 fetch 했다. 21bc2d2 이후 커밋은 없다. |

### 1.2 빌드 명령 (재현 절차)

Git Bash 에서 실행한다.

```bash
cd ~/claude/world-builder
# novel_pipeline 클론의 origin/master 를 재사용한다 (원래 클론의 체크아웃은 바꾸지 않는다)
git clone --no-checkout ~/claude/novel_pipeline/vendor/inkos vendor/inkos2
cd vendor/inkos2
git fetch origin "+refs/remotes/origin/master:refs/remotes/upstream/master"
git checkout 21bc2d2a9cde9cdbb31a40b970cd96229d35cf71
# pnpm 9 로 설치한다 (이유는 아래)
npx -y pnpm@9.15.9 install --frozen-lockfile
npx -y pnpm@9.15.9 --filter "@actalk/inkos-core" --filter "@actalk/inkos" build
node packages/cli/dist/index.js --version   # → 2.0.0
```

- **pnpm 11(설치본 11.18)을 쓰면 안 된다.** pnpm 11 은 `package.json` 의 `pnpm.overrides`
  (`@mariozechner/pi-ai`·`pi-agent-core` 를 0.67.1 로 고정)를 읽지 않는다. 그래서
  `--frozen-lockfile` 이 `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH` 로 멈춘다. `--no-frozen-lockfile` 로
  우회하면 pi-ai 버전 고정이 풀린다. 업스트림 CI(`.github/workflows/ci.yml`)도 pnpm 9 를 쓴다.
- 설치 1분 26초, 의존성 1,015개. pnpm 9 는 postinstall(esbuild·protobufjs·msw)을 실행한다(업스트림 CI 와 동일).
- Studio 패키지는 빌드하지 않았다. 통합 서버는 CLI 만 쓴다.
- 실행 파일: `vendor/inkos2/packages/cli/dist/index.js` (`node <경로> ...`).
- 전역 npm `@actalk/inkos@1.7.0` 과 `~/claude/novel_pipeline` 은 바꾸지 않았다.

### 1.3 로컬 패치 1건 (필수)

**문제:** 21bc2d2 의 `inkos write next` 는 LLM 호출 전에
`Unable to decode value as it does not match the expected schema` 로 실패한다.

- 원인: `write_chapters` 액션 스키마(`packages/core/src/harness/tools/longform-production.ts:40-46`)는
  `startChapterNumber` 를 **필수**로 요구한다.
- CLI 3곳이 이 값을 넘기지 않는다: `packages/cli/src/commands/write.ts:69`(write next),
  `write.ts:~236`(write rewrite), `auto.ts:~84`(auto).
- 실패 지점은 `capability-registry.ts:107` 의 `Value.Decode` 다. 비용은 0 이다.
- GitHub master 최신(= 21bc2d2)에도 그대로 있다. 업스트림 버그다.

**패치:** `write next` 만 고쳤다. `rewrite`·`auto` 는 이번 검증에 필요 없어 그대로 두었다
(통합 서버가 쓰려면 같은 방식으로 고친다).

```diff
--- a/packages/cli/src/commands/write.ts
+++ b/packages/cli/src/commands/write.ts
@@ parameters: {
           bookId,
+          // world-builder P2 local patch: 21bc2d2 omits the schema-required startChapterNumber (Value.Decode fails before any LLM call)
+          startChapterNumber: await state.getNextChapterNumber(bookId),
           chapterCount: count,
```

패치 후 CLI 재빌드: `npx -y pnpm@9.15.9 --filter "@actalk/inkos" exec tsc`.
변경 확인: `git -C vendor/inkos2 status --short` → `M packages/cli/src/commands/write.ts` 1건.

## 2. 한국어 장 생성

### 2.1 실행

임시 프로젝트: `vendor/inkos2/_verify/proj/` (기획서 `_verify/brief.md`, 실행 기록 `_verify/*.json|*.err`).

LLM 옵션(모든 LLM 명령 공통). 키는 `~/claude/key.env` 의 `ANTHROPIC_API_KEY` 를 그 프로세스 환경에만 넣었다.
`.env`·`~/.inkos` 에는 아무것도 쓰지 않았다.

```
--service custom --base-url https://api.anthropic.com --api-format anthropic
--model claude-sonnet-5-5 --api-key-env ANTHROPIC_API_KEY
```

| 순서 | 명령 | 결과 |
|---|---|---|
| 1 | `inkos init proj --lang zh` | 성공 |
| 2 | `inkos book create --title "등대지기의 딸" --genre mystery --platform other --target-chapters 3 --chapter-words 1500 --brief ../brief.md --lang zh --json` | 성공, 3분. 설정 문서 전부 한국어 |
| 3 | `book.json` 에 `"minChapterLength":1200, "maxChapterLength":1800` 직접 추가 | CLI 에 이 값을 넣는 옵션이 없다(§4.3) |
| 4 | `inkos write next book-mx4vr4n3 --context "1장: …" --json` | 패치 전 실패(§1.3), 패치 후 성공, 약 3분 |

### 2.2 결과

| 항목 | 값 |
|---|---|
| 장 파일 | `vendor/inkos2/_verify/proj/works/book-mx4vr4n3/source/chapters/0001_텅_빈_등대.md` |
| InkOS 집계 | `wordCount` 1604, `lengthTelemetry.countingMode` `zh_chars` |
| 독립 집계 | 제목 줄 제외, 공백 제외 **1,604자** (한글 1,440자, 한자 0자) — InkOS 값과 일치 |
| 지정 분량 | 목표 1,500, 범위 1,200~1,800 (`lengthSpec` 에 그대로 기록됨) |
| 준수 | **준수.** `repairApplied:false` — 보정 없이 첫 초고가 범위 안에 들어왔다 |
| 검토(observations) | 0건. 검토 단계("生成章节审查观察")는 실행됐다 |
| 언어 | 본문·제목·인물 파일 모두 한국어. 장 제목 앞 `第1章`, 폴더명 `主要角色` 등 **틀 문자열은 중국어**로 남는다 |

- **미검증:** 초고가 범위를 벗어났을 때 2.0 이 실제로 고쳐 쓰는지(`assertChapterLength` → 수정 루프)는 확인하지 못했다. 이번 초고가 처음부터 범위 안이었다.

## 3. novel_pipeline 패치 6종 판정

근거: `~/claude/novel_pipeline/scripts/make-runtime.ps1` 9~20행, 1.7 클론의 작업 트리 diff, 21bc2d2 소스.

| # | 패치 | 판정 | 근거 |
|---|---|---|---|
| 1 | 한글 분량 집계 (`utils/length-metrics`) | **불필요** | 패치는 `en_words` 모드에서 한글을 세는 것이다. 2.0 도 `en_words` 는 라틴 단어만 센다(`length-metrics.ts:20-23`). 그러나 `--lang zh` 면 `zh_chars` 로 공백 제외 전체 글자를 센다(`:26`). 실측 1,604 = 독립 집계 1,604. 조건: **책 언어를 반드시 `zh` 로 둔다** |
| 2 | 감사 점수 스키마 (`models/chapter`) | **대상 코드 없어짐** | `ChapterMetaSchema`(`models/chapter.ts`)에 `auditIssues`·점수 필드가 없다. `observations` 배열(`models/observation.ts`: code·summary·evidence·category·assessment·sourceRefs)로 바뀌었다. 저장소 전체에 `overallScore` 가 없다 |
| 3 | 감사 점수 영속 (`pipeline/chapter-persistence`·`runner`) | **대상 코드 없어짐** | 2번과 같다. 감사(audit) 개념 자체가 삭제됐다. 검토 결과는 `chapters/index.json` 의 장별 `observations` 로 이미 영속된다 |
| 4 | usage 원본 계측 (`llm/provider`, `INKOS_USAGE_LOG`) | **불필요** | 2.0 은 호출마다 usage 원본을 `.inkos/harness.sqlite` 의 `creative_episode_events`(`model-call-completed` → `response.usage`: input·output·cacheRead·cacheWrite)에 남긴다. 장별 `tokenUsage` 도 index.json 에 남고, 입력 토큰은 캐시 포함으로 센다(`provider.ts:311 piPromptTokens`). 이 문서의 비용도 이 표로 계산했다 |
| 5 | 프롬프트 캐시 off (pi-ai `PI_CACHE_RETENTION=none`) | **필요 (선택적)** | CLI 경로는 `service custom + api-format anthropic` 이어도 에이전트 호출이 pi-ai 를 거친다(이벤트의 응답 형식이 pi-ai 형식). pi-ai 0.67.1 은 여전히 `"long"` 만 env 로 받고 기본값이 `"short"`(캐시 쓰기)다. InkOS 는 `cacheRetention` 을 넘기지 않는다. 실측: 집필 1장에서 캐시 쓰기 121,236 토큰, 캐시 읽기 **0** — 캐시 할증(1.25배)만 냈다(약 $0.06, 그 에피소드의 14%). 여러 장을 연속으로 쓸 때 읽기가 생기는지는 **미검증**. 다만 패치 위치는 그대로라 기존 스크립트의 문자열 치환이 그대로 들어맞는다(`anthropic.js:14-22`) |
| 6 | 접속어 지침 교정 (`agents/writer-prompts`) | **대상 코드 없어짐** | `buildWritingCraftCard` 와 "전환어 대신 인물 반응" 문구가 사라졌다. 집필 지침은 `packages/core/skills/inkos-long-writing/` 스킬로 옮겨졌고, 거기에 접속어를 줄이라는 지시가 없다. 오히려 `inkos-story-deslop/references/semantic-cleanup.md:13` 이 "전환어를 기계적으로 지우지 말라" 고 한다. 참고 실측: 이번 장의 접속어 2.49/천자(목록 17개 단순 계수 — novel_pipeline 측정과 같은 목록인지 미확인) |

**결론:** 2.0 에서 다시 필요한 것은 5번(비용 선택)뿐이다. 그 대신 §1.3 의 `startChapterNumber` 패치가 새로 필요하다.

## 4. 통합 서버용 CLI 명령·JSON 형식

공통:
- 실행: `node vendor/inkos2/packages/cli/dist/index.js <LLM 옵션> <명령>`. 작업 디렉터리는 프로젝트 루트(`inkos.json` 있는 곳)다.
- 진행 로그는 **stderr**, `--json` 결과는 **stdout** 이다.
- 실패 시 stdout 에 `{"error": "..."}` 를 쓰고 종료 코드 1 이다.
  예외: `book create`·`write next` 실패도 같은 형식이다(`book.ts:133`, `write.ts:125`).
- 작품 위치는 `works/<id>/` 다. 원고·설정은 `source/`, 판(revision) 사본은 `revisions/`, 판 목록은 `work.json` 이다.

| 용도 | 명령 | stdout JSON | 근거 |
|---|---|---|---|
| work 생성 | `book create --title T --genre G --platform P --target-chapters N --chapter-words W --brief <파일> --lang zh --json` | `{bookId, title, genre, platform, location:"works/<id>/source/", nextStep}` — **주의: `bookId` 가 실제 id 와 다르다**(아래) | `cli/src/commands/book.ts:95-130` |
| work 목록 | `work list --json` / `book list --json` | `{works:[{id,title,profileId,language,status,artifacts,updatedAt}]}` / `{books:[{id,title,genre,platform,status,chapters}]}` | `commands/work.ts`, `book.ts:238` |
| work 상세 | `work show <id> --json` | work.json 과 같은 구조(artifacts·revisions·episodes) | `commands/work.ts` |
| 분량 지정 | CLI 옵션 없음. `works/<id>/source/book.json` 에 `minChapterLength`·`maxChapterLength` 를 쓴다 | — | `core/src/models/book.ts:28-29`, `pipeline/runner.ts:916` |
| 장 계획·집필 | `write next <id> [--count N] [--words W] [--context T \| --context-file F] --json` (§1.3 패치 필요). 계획(chapter memo)은 같은 명령 안에서 만들어진다. 2.0 에 별도 `plan`·`compose` 명령은 없다 | `[{chapterNumber, title, wordCount, observations:[Observation], contextTrace:{tracePath, selectedSources, protectedSources, compressibleSources, tokenBudget, retrieval}}]` | `commands/write.ts:60-97` |
| 장 메타 | 파일 직접 읽기: `works/<id>/source/chapters/index.json` | `[{number,title,wordCount,createdAt,updatedAt,observations,provenance,lengthTelemetry,lengthSpec,tokenUsage}]` | `core/src/models/chapter.ts` |
| 검토(observations) | `review <id> --json` — 저장된 검토 결과를 읽기만 한다. 검토 자체는 `write next`·`revise` 안에서 돈다. 단독 검토 명령(`review_chapter` 액션)은 CLI 에 없다 | `{observations:[{bookId, chapter, title, wordCount, observations:[{code, summary, reviewQuestion?, evidence[], category?: execution\|quality\|scope, assessment?: issue\|resolved\|unavailable\|observation, scope?, target?, sourceRefs?:[{sourceId, quote}]}]}]}` | `commands/review.ts:20-37`, `core/src/models/observation.ts` |
| 상태 | `status <id> --chapters --json` | `{project, books:[{id,title,status,chapters,chapterFiles,targetChapters,totalWords,avgWordsPerChapter,observationCount,chaptersWithObservations,chapterList:[{number,title,wordCount,provenance,observations}]}]}` | `commands/status.ts` |
| 수정 | `revise <id> [장번호] --mode spot-fix\|polish\|rewrite\|rework\|anti-detect [--brief T] --json` | `{chapterNumber, wordCount, changed, observations}` | `commands/revise.ts:50-78` |
| 자료 연결 | **CLI 명령 없음.** 두 가지 길: ① `interact --book <id> --json "<지시>"` → 에이전트가 `ingest_material`·`manage_book_reference` 도구를 부른다(LLM 비용, 미실측). ② core export 를 Node 로 직접 호출: `ingestMaterial(root,{sourceKind:"file", filePath:<프로젝트 안 상대경로>, title, purpose})` → `bindBookReference(root, id, {materialId, uses:[...], note})` (LLM 없음, **실측 성공**: `_verify/bind-test.mjs`) | `ingestMaterial` 반환 `{id,title,kind,purpose,source,mimeType,markdownPath,manifestPath,charCount}`. 연결 목록은 `works/<id>/source/story/reference_bindings.json` = `{version:1, bookId, bindings:[{materialId, uses[], note?, createdAt, updatedAt}]}` | `core/src/materials/ingest.ts:45`, `core/src/references/book-references.ts:45-97`, `agent/agent-tools.ts:842-1040` |
| 내보내기 | `export <id> --format txt\|md\|epub [--output P] --json` | `{bookId, chaptersExported, totalWords, format, outputPath}` | `commands/export.ts:24-31` |

주의 사항:
- **`book create --json` 의 `bookId` 버그:** 출력은 `book-mx4vr4js`, 실제 생성은 `book-mx4vr4n3` 이었다.
  CLI 가 미리 만든 id 를 출력하지만 액션은 id 를 새로 만든다. 서버는 생성 직후 `book list --json` 으로
  실제 id 를 확인해야 한다(제목으로 대조). 미패치.
- **`book create` 가 분량 경계를 넘기지 않는다:** 액션 스키마는 `minChapterLength`·`maxChapterLength` 를 받지만
  (`longform-production.ts:32-33`) CLI 가 넘기지 않는다(`book.ts:108-115`). 기획서에 "1,200~1,800자"를 써도
  `book.json` 에 들어가지 않았다. 그래서 §2.1 의 3번처럼 파일에 직접 쓴다.
- **자료 연결의 파일 위치:** `ingestMaterial` 은 프로젝트 루트 밖 파일을 거부한다(`Path traversal blocked`).
  서버가 프로젝트 안(예: `inbox/`)에 복사한 뒤 부른다.
- **미검증:** 연결한 자료가 다음 장 집필 때 실제로 주입되는지(`references/reference-context.ts` → composer).
  P3 에서 2장째를 쓸 때 `contextTrace.selectedSources` 로 확인한다.
- 폐기된 명령: `audit`·`plan`·`compose` 는 없다(`--help` 실측).

## 5. 비용

계산 근거: `.inkos/harness.sqlite` 의 `model-call-completed` 이벤트 `response.usage` 합계.
단가: Claude Sonnet 5.5 입력 $2 / 출력 $10 / 캐시 쓰기 $2.5 / 캐시 읽기 $0.1 (백만 토큰당, 캐시 쓰기는 입력의 1.25배로 계산).

| 단계 | 호출 | 입력(비캐시) | 캐시 쓰기 | 캐시 읽기 | 출력 | 비용 |
|---|---|---|---|---|---|---|
| book create | 5 (1회 오류 후 재시도) | 20 | 33,754 | 5,024 | 21,066 | $0.296 |
| write next (1장) | 6 | 22 | 121,236 | 0 | 14,504 | $0.448 |
| 실패한 write next (패치 전) | 0 | — | — | — | — | $0 |
| 자료 연결(core 직접) | 0 | — | — | — | — | $0 |
| **합계** | 11 | | | | | **$0.74** (한도 $1 이내) |

- 장 메타의 `tokenUsage`(입력 95,953 / 출력 11,021)는 위 표보다 작다. 길이 판정·검토 등 보조 호출이 빠진 값이다.
  서버의 비용 표시는 harness.sqlite 기준을 쓴다.
- 장당 약 $0.45 는 1.7 대비 비교하지 않았다(미측정).

## 6. 정리할 것 / 다음 단계(P3)

- `vendor/inkos2/_verify/` 는 검증용이다. P3 에서 쓸 일이 없으면 지운다(안에 프로젝트·원고·기록만 있고 키는 없다).
- P3 어댑터는 `write.ts` 패치를 전제로 한다. InkOS 커밋을 올릴 때는 업스트림이 `startChapterNumber` 를 고쳤는지 먼저 본다.
- `write rewrite`·`auto` 를 쓰려면 같은 패치가 필요하다.

# 설정 증식 엔진 (worldbuild-expander)

가공 세계관(TRPG·소설) 설정을 불리고, 시나리오 아이디어를 대량으로 브레인스토밍하는 엔진.
명세: 2026-11-10 통합 구축 명세 (Part A 기존 스킬 + Part B 브레인스토밍 모드).

| 쓰는 방법 | 과금 | 용도 |
|---|---|---|
| **스킬** — Claude Code 에서 이 폴더를 열고 "worldbuild-expander 로 …" | 구독 | 기본 사용 방식. 하위 에이전트(haiku·sonnet)로 발산·검토 |
| **대시보드 · 구독 모드** — `claude -p` 하위 프로세스 | 구독 | 버튼으로 모든 기능 실행 |
| **대시보드 · API 모드** — anthropic SDK | API 키 | 구독 한도와 무관하게 실행. 프롬프트 캐시(1h) + Batch API(50%) |

세 방법 모두 같은 볼트 파일 구조를 쓴다. 섞어 써도 된다.

**설명서:** [사용자설명서](docs/사용자설명서.html) (엔진별 사용법·그림) · [기술설명서](docs/기술설명서.md) (구성·설치·점검·고장 탐구)
InkOS 는 서브모듈(`vendor/inkos2`, Narcooo/inkos @ 21bc2d2a, AGPL-3.0)이고, 로컬 수정분은 `vendor/inkos2-ko.patch` 다. 받는 법은 기술설명서 §20.

## 설치 (PowerShell)

```powershell
cd ~/claude/world-builder
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

구독 모드를 쓰려면 Claude Code CLI 에 로그인한다: `claude auth login`
API 모드는 `~/claude/key.env` 의 `ANTHROPIC_API_KEY` 를 읽는다 (프로젝트 `key.env` → 환경변수 순으로 덮어씀). 키는 서버 프로세스 안에서만 쓰고 환경변수로 퍼뜨리지 않는다.

## 통합 스튜디오 (2026-12-02~, 진행 중)

네 도구(설정증식·시나리오회의·자동집필·편집)를 이 서버 하나, 화면 하나로 다시 짜는 중이다. 설계와 단계: [docs/통합설계_초안.md](docs/통합설계_초안.md).
- **P0 완료**: 통합 화면(단계 막대·한 화면/2분할), 작품 등록부, 설정증식 영역 이전. 
- **P1 완료**: 시나리오회의 영역 — topdown_scenario_creator 엔진을 하위 프로세스로 그대로 돌린다(CLI 와 결과 동일, `test_scenario_engine_parity`). 질문·modify_plan·씬 행 표를 폼으로 편집하고 저장 시 원형(줄바꿈 포함)을 보존한다. LLM 명령(plan draft·flow)은 통합 백엔드(구독/API)·비용 상한을 따른다. 엔진 위치는 설정 `scenario_engine`(기본 `~/claude/topdown_scenario_creator/scenario-graph`).
- **P3 완료**: 자동집필 영역 — `draft/draft_engine.py` 가 InkOS 2.0 CLI(`vendor/inkos2`)를 하위 프로세스로 돌린다. 책 생성(실제 id 확인·분량 범위 기록)·집필·수정·내보내기, 장 본문과 검토 결과(observation) 화면. 비용은 `.inkos/harness.sqlite` 로 센다. InkOS 는 항상 API 키로 과금된다(구독 불가). 실측: 책 생성 $0.19, 1장 1,313자(범위 1,200~1,800) 104초 $0.41. 이어서 2·3장 230초 $1.02(캐시 읽기 30,848 발생), 누적 3장 4,129자 $1.61. 3장에 검토 결과 1건(issue·quality, 시간·물 계산 모순)이 화면에 표시됨. 검토 문장은 중국어로 나온다(책 언어 zh 의 부작용).
- **P4 완료**: 편집 영역 — writing_with_ai(StoryDeck) 이식. `editing/editing_nwreader.py`(원본 파서 그대로)·`editing/editing_engine.py`(산출물 md·스냅샷 git·회의·기획·초안 시안·5인 합평·일관성 점검·변화 요약)·프롬프트 14종(`editing/prompts/`). novelWriter 원고는 읽기 전용(스냅샷 git 커밋만). LLM 은 통합 백엔드의 `editing` 역할(Gemini 배정 제거). StoryDeck 결정적 테스트 24건을 `tests/test_editing.py` 로 옮겨 통과. 실측: 일부러 심은 설정 오류 2건(눈 색·흉터)을 일관성 점검이 구독 모드로 모두 검출(11초, API 환산 $0.02). 미검증(실호출): 회의·기획·초안·합평·변화 요약.
- **P5 완료**: 영역 연계 `common/bridges.py` — ① 설정→시나리오: 볼트 개체를 `input/기획서.md` 의 표시된 블록(등장인물·절대 규칙·세계관 노트)으로 넣는다(사람 줄·CRLF 보존, 백업 `state/기획서.before-bridge.md`, 엔진은 체크한 후보만 반영) ② 설정→집필: 정전 요약을 InkOS 자료로 연결(`draft/draft_inkos_bind.mjs`, LLM 없음) ③ 시나리오→집필: Q-시트를 장 지시 칸에 불러오기 ④ 집필→편집: 장 사본을 편집 `imports/` 로, 합평·점검 때 설정 노트 = 정전 요약 ⑤ 편집→설정·시나리오: 점검 결과(고른 부분)를 각 영역 `feedback/` 함으로. 정전 0개인 볼트는 "미확정 포함"으로 넘기고 "(미확정)" 표시가 붙는다.
- **InkOS 한국어화 도구**: `draft/draft_i18n.py` — InkOS 안 중국어(1,023행)를 CSV 로 뽑아 구글 시트에서 번역하고, 검증·백업·반영·재빌드·되돌리기까지 한다. 절차: [draft/i18n/README.md](draft/i18n/README.md).
- 집필·편집 영역은 자리만 있다 (P2~P4).
- 상단에서 작품을 고르면 그 작품의 볼트로 바뀐다. 작업이 도는 중에는 작품을 바꿀 수 없다.

## 대시보드

```powershell
.venv\Scripts\python.exe server.py
```

- 작업 대시보드: http://127.0.0.1:8740 — 개요 · 생성(대화형/배치/브레인스토밍/모순) · 개체(승격·폐기·편집) · 모순(화해/이설 유지) · 브레인스토밍 결과(검토·뼈대·씨앗 후보 → 배치) · 설정 파일(scenario.md·lenses·anchors·스키마) · 설정(볼트·역할별 모델·effort)
- 그래프: http://127.0.0.1:8740/graph — 관계도(힘 기반, 아이디어 겹쳐 보기) / 가로 트리(분류 · 계보 · 브레인스토밍)
- 상단 `구독 | API` 로 실행 백엔드를 고른다. 개요 › "그래프 단일 파일로 내보내기" 는 `<vault>/graph.html` 을 서버 없이 열리는 한 파일로 쓴다.
- 서버는 `127.0.0.1` 에만 바인딩한다.

## CLI

```powershell
.venv\Scripts\python.exe -m premise --vault <볼트> init
.venv\Scripts\python.exe -m premise --vault <볼트> --backend api expand --type place --name "케스트렐 요새" --given "현재 인구=412"
.venv\Scripts\python.exe -m premise --vault <볼트> --backend cli batch seeds.txt --rounds 3
.venv\Scripts\python.exe -m premise --vault <볼트> --backend api brainstorm --config run.yaml --batch
.venv\Scripts\python.exe -m premise --vault <볼트> rebuild-index
.venv\Scripts\python.exe -m premise --vault <볼트> verify
.venv\Scripts\python.exe -m premise --vault <볼트> promote <id> [--yes]
```

- `--max-usd <달러>`: 누적 비용(API 환산)이 상한에 닿으면 새 호출을 멈춘다. 대시보드는 설정 › "작업당 비용 상한"이 같은 일을 한다. 이미 나간 병렬 호출은 끝까지 돈다.
- `verify`: LLM 없이 md·색인 id 불일치, 깨진 links, 이름·id 중복, 스키마 대비 필드 수, 없는 개체를 가리키는 모순을 검사한다. 오류가 있으면 종료 코드 1. 같은 연료 키의 다른 값은 "참고(대조 후보)"로만 보고한다. 파일은 고치지 않는다.
- `promote`: 미해결 모순·정전 충돌·생성 결함(`defect`)이 있으면 경고하고 멈춘다(종료 코드 2). 확인했으면 `--yes`.
- 생성 결과의 필드 수가 스키마와 다르거나 회피어(미정·TBD 등)가 있으면 1회 재생성한다. 그래도 틀리면 프론트매터에 `defect` 를 붙여 저장한다.

`run.yaml` 키: `cats`(부문 목록), `lenses`("부문:렌즈" 목록), `per_lens`, `batch`. 스킬 단계 도구(`prepare`·`validate`·`review-fix`·`tops`·`render-skeletons`·`report`)는 `-h` 참조.

## 파일

코드는 팀별 폴더에 두고 이름에 팀 접두사를 붙인다: 설정팀 `premise` · 시나리오팀 `scenario` · 집필팀 `draft` · 편집팀 `editing`. 명칭 규정은 [기술설명서](docs/기술설명서.md) §00-2-1.

| 경로 | 내용 |
|---|---|
| `server.py` | 통합 서버 (표준 라이브러리, 작업 큐 직렬 실행) |
| `common/` | 네 팀 공통: `base.py`(경로·파일·설정·로그) · `llm.py`(`CliBackend`/`ApiBackend`) · `llm_engine.py`(역할별 모델·비용 상한) · `works.py`(작품 등록부) · `bridges.py`(팀 사이 연계) |
| `premise/` | 설정팀: `premise_engine.py`(볼트·색인·기법 A/B/C·배치·브레인스토밍·그래프 데이터·CLI) · `defaults/`(스키마 6종·`lenses.yaml`·`anchors.yaml`·`scenario.md`) |
| `scenario/` | 시나리오팀: `scenario_engine.py` · `scenario_runner.py` |
| `draft/` | 집필팀: `draft_engine.py` · `draft_inkos_bind.mjs` · `draft_i18n.py` · `i18n/` |
| `editing/` | 편집팀: `editing_engine.py` · `editing_nwreader.py` · `prompts/` |
| `web/` | `studio.html`(통합 화면) · `core.js`(공통) · `premise.js`·`scenario.js`·`draft.js`·`editing.js`(팀별 화면) · `premise_graph.html` · `theme.css` · `theme.js` |
| `works/` | 작품 등록부 데이터 — 작품 하나를 네 팀의 저장 위치(볼트·시나리오 폴더·InkOS 프로젝트·novelWriter)로 잇는다 |
| `.claude/skills/worldbuild-expander/SKILL.md` | 통합 스킬 (Part A 원문 + §8 브레인스토밍) |
| `.claude/agents/` | `wb-brainstormer`(haiku, low) · `wb-reviewer`(sonnet) |
| `settings.json` | 대시보드 설정 (볼트 경로·백엔드·역할별 모델) |
| `tests/` | LLM 없이 검사: `.venv\Scripts\python.exe -m pytest -q` |
| `vault-demo/` | 검증용 데모 볼트 (API 모드 실측 결과) |

## 볼트 백업과 모순 기록

- `init` 은 볼트를 `git init` 한다 (커밋은 사람이 한다. `.trash/` 는 제외).
- 모순 기록은 `index.json` 과 `tensions.md` 에 함께 쓴다. 둘 중 나중에 고친 쪽이 정본이다(스킬은 index.json 을, 사람은 tensions.md 를 고친다). `index.json` 이 지워지거나 망가져도 `rebuild-index` 가 개체는 md 에서, 모순은 `tensions.md` 에서 복원한다.

## 검증 기록

| 날짜 | 대상 | 방법 | 결과 |
|---|---|---|---|
| 2026-11-10 | API 모드: 대화형·배치·모순 화해 | vault-demo 실호출 | 통과. T-001 화해 → 세력 2개 파생 |
| 2026-11-10 | API 모드: 브레인스토밍 B0~B5 | 4부문 × 1렌즈 × 8 | 통과. 32개 → 군집 21(66%) → 뼈대 5, $0.42. 캐시 읽기 확인 |
| 2026-11-10 | 스킬 모드 발산 | 하위 에이전트(haiku, effort low 지정) | JSONL 5/5 검증 통과. effort low 실제 적용은 지정값으로만 확인 |
| 2026-11-13 | verify · --max-usd · 재생성/결함 · 승격 경고 · tensions.md 복원 | `pytest tests/test_premise.py` (Fake 백엔드) | 6 통과 |
| 2026-11-13 | tensions.md 복원 | vault-demo 의 index.json 삭제 후 rebuild-index | 모순 1건 그대로 복원, verify 오류 0 |
| — | 구독 모드(`claude -p`) 실호출 | — | **미검증**: CLI 로그인 필요(`claude auth login`) |

// 설정증식 모듈 — 통합 스튜디오의 "설정" 영역. 원래 dashboard.html 의 화면 코드를 옮겼다.
// 화면 뿌리: #wb-nav (하위 탭), #wb-app (본문). 공통 함수는 core.js.
const TABS = [["overview", "개요"], ["create", "생성"], ["entities", "개체"], ["tensions", "모순"], ["brainstorm", "브레인스토밍"], ["files", "설정 파일"], ["settings", "설정"]];
const TYPE_KO = { place: "장소", person: "인물", faction: "세력", object: "사물", practice: "관습·제도", event: "사건" };
const ST_KO = { canon: "정전", draft: "미확정", apocrypha: "이설" };
const T_KO = { open: "미해결", resolved: "화해됨", kept: "유지" };
let tab = "overview", sel = {};
try { tab = localStorage.getItem("wb-tab") || "overview"; } catch (e) {}

function wbNav() {
  $("#wb-nav").innerHTML = TABS.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${n}</button>`).join("");
  $("#wb-nav").onclick = (e) => { const t = e.target.dataset.t; if (t) { tab = t; try { localStorage.setItem("wb-tab", t); } catch (e) {} wbNav(); render(); } };
}

// ───────── 개요 ─────────
function dots(n, max) { const k = 14; let s = ""; for (let i = 0; i < k; i++) { const h = max ? Math.max(8, Math.round((Math.sin(i * 1.7 + n) * .35 + .65) * Math.min(1, n / max) * 100)) : 8; s += `<i style="height:${h}%"></i>`; } return `<div class="dotfield">${s}</div>`; }
async function vOverview() {
  if (!S.vault_ready) return `<div class="grid"><section class="card c12"><header><h2>볼트가 없다</h2></header>
    <p class="muted">볼트 경로: <span class="mono">${esc(S.settings.vault)}</span></p>
    <div class="row"><button class="btn primary" onclick="guard(async()=>{S=await api('/api/init',{});render()})">이 경로에 볼트 만들기</button>
    <button class="btn" onclick="tab='settings';wbNav();render()">경로 바꾸기</button></div></section></div>`;
  const c = S.counts, t = S.tensions, tot = c.canon + c.draft + c.apocrypha || 1;
  const au = await api("/api/auth").catch(() => ({}));
  const stat = (lab, n, col, sub) => `<section class="card c3" style="color:var(--${col})"><header><h3>${lab}</h3><span class="chip">${sub}</span></header><div class="dotnum" style="color:var(--ink)">${String(n).padStart(2, "0")}</div>${dots(n, tot)}</section>`;
  const runs = S.runs.map((r) => `<tr class="hover" onclick="sel.run='${r.id}';tab='brainstorm';wbNav();render()"><td class="mono">${r.id}</td><td>${r.ideas}</td><td>${r.reviewed}</td><td>${r.skeletons ? "✓" : "—"}</td><td class="faint">${esc(r.backend)}</td></tr>`).join("");
  const cli = au.cli || {};
  return `<div class="grid">
    ${stat("정전", c.canon, "t", "canon")}${stat("미확정", c.draft, "o", "draft")}${stat("이설", c.apocrypha, "b", "apocrypha")}${stat("미해결 모순", t.open, "r", `화해 ${t.resolved} · 유지 ${t.kept}`)}
    <section class="card c7"><header><h2>최근 브레인스토밍</h2><button class="btn sm" onclick="tab='create';wbNav();render()">새로 실행</button></header>
      ${runs ? `<table><tr><th>실행</th><th>아이디어</th><th>검토 부문</th><th>뼈대</th><th>백엔드</th></tr>${runs}</table>` : '<div class="empty">아직 없다</div>'}</section>
    <section class="card c5"><header><h2>실행 백엔드</h2><span class="chip ${S.settings.backend === "cli" ? "t" : "o"}">${S.settings.backend === "cli" ? "구독" : "API"}</span></header>
      <dl class="kv"><dt>구독 (claude -p)</dt><dd>${cli.loggedIn ? `<span class="st-canon">로그인됨</span> <span class="faint">${esc(cli.authMethod || "")}</span>` : `<span class="st-draft">로그인 필요</span> <span class="faint">PowerShell: claude auth login</span>`}</dd>
      <dt>API 키</dt><dd>${au.api_key ? '<span class="st-canon">있음</span> <span class="faint">key.env</span>' : '<span class="faint">없음</span>'}</dd>
      <dt>볼트</dt><dd class="mono" style="word-break:break-all">${esc(S.settings.vault)}</dd></dl>
      <p class="modeinfo">구독 모드는 추가 금액 없이 구독 사용량을 쓴다. API 모드는 1회 브레인스토밍(720개)에 약 $1.4, 캐시+Batch 로 약 $0.6.</p></section>
    <section class="card c12"><header><h2>빠른 작업</h2></header><div class="row">
      <button class="btn" onclick="tab='create';wbNav();render()">개체 생성</button>
      <button class="btn" onclick="guard(async()=>{await runJob('contradict',{max:3})})">모순 대조 실행</button>
      <button class="btn" onclick="guard(async()=>{await api('/api/rebuild',{});await refresh();render();toast('색인을 마크다운에서 다시 만들었다')})">색인 재생성</button>
      <button class="btn" onclick="guard(async()=>{const r=await api('/api/export-graph',{});toast('저장: '+r.path)})">그래프 단일 파일로 내보내기</button>
      <button class="btn" onclick="guard(runVerify)">정합성 검사 (LLM 없음)</button>
    </div>${sel.verify ? `<div class="grid" style="margin-top:12px"><div class="c6"><h3>오류 ${sel.verify.errors.length}</h3><ul>${sel.verify.errors.map((x) => `<li class="st-draft">${esc(x)}</li>`).join("") || "<li>없음</li>"}</ul></div>
      <div class="c6"><h3>참고 — 연료 대조 후보 ${sel.verify.notes.length}</h3><div class="scroll" style="max-height:220px"><ul>${sel.verify.notes.map((x) => `<li class="muted">${esc(x)}</li>`).join("") || "<li>없음</li>"}</ul></div></div></div>` : ""}</section></div>`;
}

// ───────── 생성 ─────────
function typeOpts(v) { return S.types.map((t) => `<option value="${t}" ${t === v ? "selected" : ""}>${TYPE_KO[t] || t} (${t})</option>`).join(""); }
function parseGiven(s) { const o = {}; s.split("\n").forEach((l) => { const i = l.indexOf("="); if (i > 0) o[l.slice(0, i).trim()] = l.slice(i + 1).trim(); }); return o; }
async function vCreate() {
  const L = S.lenses || {}, cats = (L.categories || []);
  const api_ = S.settings.backend === "api";
  const single = activeJob && activeJob.kind === "single" && activeJob.result ? activeJob.result : null;
  return `<div class="grid">
  <section class="card c6"><header><h2>대화형 (single)</h2><span class="chip">A → B → C</span></header>
    <p class="modeinfo">개체 1개를 깊게. 스키마를 전부 채우고(A) 실존 앵커를 이식한 뒤(B) 모순을 대조한다(C). 결과를 보고 정전 승격을 판단한다.</p>
    <div class="split2"><div><label>유형</label><select id="sType">${typeOpts("place")}</select></div><div><label>이름 (비우면 생성)</label><input id="sName" placeholder="케스트렐 요새"></div></div>
    <label>사용자가 준 값 (한 줄에 하나, 키=값 → given)</label><textarea id="sGiven" style="min-height:70px" placeholder="현재 인구=412"></textarea>
    <div class="split2"><div><label>메모</label><input id="sNotes" placeholder="북쪽 국경의 요새"></div><div><label>앵커 지정 (선택)</label><input id="sAnchor" placeholder="13세기 발트 십자군 성채"></div></div>
    <div class="row" style="margin-top:12px"><button class="btn primary" id="sRun">생성</button></div></section>
  <section class="card c6"><header><h2>배치 (batch)</h2><span class="chip">최대 3라운드</span></header>
    <p class="modeinfo">씨앗 N개를 던지면 라운드마다 A+B → 색인 → C → 파생 개체를 반복한다. 전부 미확정으로 쌓인다. 관습·사건 씨앗을 먼저 돌린다.</p>
    <label>씨앗 (한 줄에 하나: 이름 | 유형 | 메모)</label><textarea id="bSeeds" placeholder="채무 상속 의례 | practice | 빚을 물려받는 성년식&#10;긴 해빙 | event&#10;케스트렐 요새 | place">${esc(sel.seedText || "")}</textarea>
    <div class="row" style="margin-top:10px"><label style="margin:0">라운드</label><select id="bRounds" style="width:90px"><option>1</option><option>2</option><option selected>3</option></select>
      <button class="btn primary" id="bRun">배치 실행</button></div></section>
  ${single ? singleResult(single) : ""}
  <section class="card c12"><header><h2>브레인스토밍 (brainstorm)</h2><span class="chip">발산 → 수렴 → 조합</span></header>
    <p class="modeinfo">scenario.md 와 정전을 압축한 context.md 를 읽고, 부문×렌즈별로 아이디어를 뽑는다(${esc(S.settings.roles.brainstorm.model)}/${esc(S.settings.roles.brainstorm.effort || "기본")}) → 부문별 검토(${esc(S.settings.roles.review.model)}) → 시나리오 뼈대 조합(${esc(S.settings.roles.combine.model)}).</p>
    <label>부문 (렌즈는 설정 파일 › lenses.yaml)</label>
    <div class="catgrid">${cats.map((c) => `<label><input type="checkbox" class="bsCat" value="${esc(c.name)}" checked> ${esc(c.name)} <span class="faint">${c.lenses.length}렌즈</span></label>`).join("")}</div>
    <div class="row" style="margin-top:12px">
      <label style="margin:0">렌즈당</label><input id="bsN" type="number" min="1" max="40" value="${L.per_lens || 20}" style="width:80px">
      <label style="margin:0">단계</label><select id="bsStage" style="width:160px"><option value="all">전체 (B0~B5)</option><option value="diverge">발산·검증만</option></select>
      <label style="margin:0;display:flex;gap:6px;align-items:center;${api_ ? "" : "opacity:.45"}"><input type="checkbox" id="bsBatch" ${api_ ? "" : "disabled"}> Batch API (50% 할인, 최대 24시간)</label>
      <span class="faint" id="bsEst"></span>
      <button class="btn primary" id="bsRun">브레인스토밍 실행</button></div>
    <label>검증용 렌즈 지정 (선택, 한 줄에 하나 "부문:렌즈" — 비우면 선택한 부문 전체)</label><input id="bsLenses" placeholder="관계:채무·은혜">
  </section>
  <section class="card c12"><header><h2>모순 화해 (contradiction)</h2></header>
    <p class="modeinfo">연료 필드를 대조해 충돌 쌍을 찾고(없으면 만들고), 둘 다 사실로 두는 중간 계층을 발명해 새 개체를 파생한다. 정전과 충돌하면 미확정이 진다.</p>
    <div class="row"><label style="margin:0">최대</label><input id="cMax" type="number" min="1" max="10" value="3" style="width:80px"><button class="btn primary" id="cRun">모순 대조 실행</button></div></section>
  </div>`;
}
function singleResult(r) {
  return `<section class="card c12"><header><h2>대화형 결과 — ${esc(r.meta.name)} <span class="faint mono">${esc(r.id)}</span></h2>
    <div class="row"><button class="btn primary" onclick="promote('${r.id}')">정전 승격</button><button class="btn r" onclick="discard('${r.id}')">폐기</button>
    <button class="btn" onclick="sel.ent='${r.id}';tab='entities';wbNav();render()">개체 보기</button></div></header>
    <div class="grid"><div class="c7"><div class="scroll">${fieldTable(r.fields)}</div></div>
    <div class="c5"><h3>앵커</h3><p>${esc(r.meta.anchor)}</p><h3>모순</h3><p>${r.tensions.length ? r.tensions.map((t) => `<span class="chip r">${t}</span>`).join(" ") : "없음"}</p>
    <h3>화해에서 파생된 개체</h3><p>${r.spawned.map((s) => `<span class="chip">${s}</span>`).join(" ") || "없음"}</p>
    <h3>파생 개체 후보</h3><ul>${r.derived.map((d) => `<li>${esc(d.name)} <span class="faint">(${esc(d.type)})</span> — ${esc(d.why)}</li>`).join("")}</ul>
    <button class="btn sm" onclick="useDerived()">후보를 배치 씨앗으로</button></div></div></section>`;
}
function useDerived() { const r = activeJob.result; sel.seedText = r.derived.map((d) => `${d.name} | ${d.type} | ${d.why}`).join("\n"); render(); toast("배치 씨앗 칸에 넣었다"); }
function bindCreate() {
  $("#sRun").onclick = () => guard(() => runJob("single", { type: $("#sType").value, name: $("#sName").value, notes: $("#sNotes").value, anchor: $("#sAnchor").value, given: parseGiven($("#sGiven").value) }));
  $("#bRun").onclick = () => guard(() => runJob("batch", { seeds_text: $("#bSeeds").value, rounds: +$("#bRounds").value }));
  $("#cRun").onclick = () => guard(() => runJob("contradict", { max: +$("#cMax").value }));
  const est = () => { const cs = [...document.querySelectorAll(".bsCat:checked")].map((x) => x.value); const n = (S.lenses.categories || []).filter((c) => cs.includes(c.name)).reduce((a, c) => a + c.lenses.length, 0); $("#bsEst").textContent = `≈ ${n * (+$("#bsN").value || 0)}개`; };
  document.querySelectorAll(".bsCat").forEach((x) => (x.onchange = est)); $("#bsN").oninput = est; est();
  $("#bsRun").onclick = () => guard(() => {
    const lenses = $("#bsLenses").value.split(/\n|,/).map((s) => s.trim()).filter(Boolean);
    return runJob("brainstorm", { cats: [...document.querySelectorAll(".bsCat:checked")].map((x) => x.value), per_lens: +$("#bsN").value, stages: $("#bsStage").value, batch: $("#bsBatch").checked, lenses: lenses.length ? lenses : null });
  });
}

// ───────── 개체 ─────────
function fieldTable(fs) { return `<table><tr><th>필드</th><th>값</th><th>태그</th><th>출처</th></tr>${fs.map((f) => `<tr><td>${esc(f.key)}</td><td>${esc(f.value)}</td><td class="tag-${esc(f.tag)}">${esc(f.tag)}</td><td class="faint">${esc(f.source)}</td></tr>`).join("")}</table>`; }
async function promote(id) {
  if (!confirm(`${id} 를 정전으로 승격한다. 이후 모든 생성 프롬프트에 고정 블록으로 들어간다.`)) return;
  await guard(async () => {
    try { await api("/api/promote", { id }); }
    catch (e) {  // 미해결 모순·정전 충돌·생성 결함이 있으면 서버가 한 번 더 확인을 요구한다
      if (!e.message.startsWith("확인 필요")) throw e;
      if (!confirm(e.message + "\n\n그래도 승격할까?")) return;
      await api("/api/promote", { id, confirm: true });
    }
    await refresh(); render(); toast("정전 승격: " + id);
  });
}
async function runVerify() {
  const r = await api("/api/verify", {});
  sel.verify = r; render();
  toast(`정합성 검사: 오류 ${r.errors.length} / 참고 ${r.notes.length}`);
}
async function discard(id) { if (!confirm(`${id} 를 .trash/ 로 옮긴다.`)) return; await guard(async () => { await api("/api/discard", { id }); sel.ent = null; await refresh(); render(); toast("폐기: " + id); }); }
async function vEntities() {
  const idx = await api("/api/index");
  const f = sel.filter || { st: "", ty: "", q: "" };
  const list = idx.entities.filter((e) => (!f.st || e.status === f.st) && (!f.ty || e.type === f.ty) && (!f.q || (e.name + e.id).toLowerCase().includes(f.q.toLowerCase())));
  let det = '<div class="empty">개체를 고른다</div>';
  if (sel.ent) {
    const e = await api("/api/entity?id=" + encodeURIComponent(sel.ent)).catch(() => null);
    if (e) {
      const m = e.meta;
      det = `<header><div><h2>${esc(m.name)}</h2><span class="faint mono">${esc(m.id)} · ${esc(TYPE_KO[m.type] || m.type)} · tier ${esc(m.tier)}</span></div>
        <div class="row">${e.status === "draft" ? `<button class="btn primary sm" onclick="promote('${m.id}')">정전 승격</button>` : ""}${e.status !== "canon" ? `<button class="btn r sm" onclick="discard('${m.id}')">폐기</button>` : ""}
        <button class="btn sm" onclick="sel.file='${e.path}';tab='files';wbNav();render()">원본 편집</button></div></header>
        <dl class="kv"><dt>상태</dt><dd class="st-${e.status}">${ST_KO[e.status]}</dd><dt>앵커</dt><dd>${esc(m.anchor)}</dd><dt>생성</dt><dd>${esc(m.by)} · ${esc(m.generated)} · ${esc(m.confidence || "")}</dd>
        <dt>연결</dt><dd>${(m.links || []).map((l) => `<a href="#" onclick="sel.ent='${l}';render();return false" class="chip">${esc(l)}</a>`).join(" ") || "—"}</dd>
        ${m.defect ? `<dt>생성 결함</dt><dd class="st-draft">${m.defect.map(esc).join(" / ")}</dd>` : ""}<dt>모순</dt><dd>${(m.tension || []).map((t) => `<span class="chip r">${esc(t)}</span>`).join(" ") || "—"}</dd>${m.origin ? `<dt>기원</dt><dd>${esc(m.origin)}</dd>` : ""}</dl>
        <h3 style="margin-top:14px">구조화 필드</h3>${fieldTable(e.fields)}
        <h3 style="margin-top:14px">서술</h3><div class="prose">${e.narrative.split(/\n\s*\n/).map((p) => `<p>${esc(p)}</p>`).join("")}</div>
        ${Object.entries(e.extra || {}).map(([k, v]) => `<h3>${esc(k)}</h3><pre>${esc(v)}</pre>`).join("")}
        ${e.unresolved.length ? `<h3>미해결</h3><ul>${e.unresolved.map((u) => `<li>${esc(u)}</li>`).join("")}</ul>` : ""}`;
    }
  }
  return `<div class="grid"><section class="card c5"><header><h2>개체 ${list.length}</h2><button class="btn sm" onclick="guard(async()=>{await api('/api/rebuild',{});render()})">색인 재생성</button></header>
    <div class="row" style="margin-bottom:10px"><select id="fSt" style="width:110px"><option value="">전체 상태</option>${Object.entries(ST_KO).map(([k, v]) => `<option value="${k}" ${f.st === k ? "selected" : ""}>${v}</option>`).join("")}</select>
    <select id="fTy" style="width:130px"><option value="">전체 유형</option>${S.types.map((t) => `<option value="${t}" ${f.ty === t ? "selected" : ""}>${TYPE_KO[t] || t}</option>`).join("")}</select>
    <input id="fQ" placeholder="검색" value="${esc(f.q)}" style="flex:1;min-width:100px"></div>
    <div class="scroll" style="max-height:70vh"><table>${list.map((e) => `<tr class="hover" data-id="${esc(e.id)}"><td><b>${esc(e.name)}</b><div class="faint mono" style="font-size:11px">${esc(e.id)}</div></td><td class="faint">${esc(TYPE_KO[e.type] || e.type)}</td><td class="st-${e.status}">${ST_KO[e.status]}</td><td>${e.tension.length ? `<span class="chip r">${e.tension.length}</span>` : ""}</td></tr>`).join("") || '<tr><td class="empty">없음</td></tr>'}</table></div></section>
    <section class="card c7">${det}</section></div>`;
}
function bindEntities() {
  const upd = () => { sel.filter = { st: $("#fSt").value, ty: $("#fTy").value, q: $("#fQ").value }; render(); };
  $("#fSt").onchange = upd; $("#fTy").onchange = upd; $("#fQ").onchange = upd;
  document.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => { sel.ent = tr.dataset.id; render(); }));
}

// ───────── 모순 ─────────
async function vTensions() {
  const idx = await api("/api/index");
  const name = Object.fromEntries(idx.entities.map((e) => [e.id, e.name]));
  const rows = idx.tensions.slice().reverse().map((t) => `<section class="card c6"><header><div class="row"><h2 class="mono">${t.id}</h2><span class="chip ${t.status === "open" ? "r" : t.status === "kept" ? "b" : "t"}">${T_KO[t.status] || t.status}</span>${t.kind ? `<span class="chip">${esc(t.kind)}</span>` : ""}${t.canon_conflict ? '<span class="chip o">정전 충돌</span>' : ""}</div></header>
    <p><b>${esc(t.claims[0])}</b> ↔ <b>${esc(t.claims[1] || "")}</b></p>
    <p class="muted">${t.entities.map((e) => `<a href="#" onclick="sel.ent='${e}';tab='entities';wbNav();render();return false" class="chip">${esc(name[e] || e)}</a>`).join(" ")}</p>
    ${t.device ? `<p><span class="faint">화해 장치</span> ${esc(t.device)}</p>` : ""}${t.explanation ? `<p class="muted">${esc(t.explanation)}</p>` : ""}
    ${t.spawned && t.spawned.length ? `<p><span class="faint">파생</span> ${t.spawned.map((s) => `<span class="chip t">${esc(name[s] || s)}</span>`).join(" ")}</p>` : ""}
    <div class="row">${t.status !== "resolved" ? `<button class="btn sm" onclick="guard(()=>runJob('contradict',{refs:['${t.id}'],force:'reconcile'}))">LLM 화해 + 파생</button>` : ""}
      ${t.status !== "kept" ? `<button class="btn sm" onclick="guard(()=>runJob('contradict',{refs:['${t.id}'],force:'keep'}))">두 판본으로 유지 (apocrypha)</button>` : ""}
      ${t.status !== "open" ? `<button class="btn sm" onclick="setT('${t.id}','open')">다시 열기</button>` : `<button class="btn sm" onclick="setT('${t.id}','kept')">유지로 표시만</button>`}</div></section>`).join("");
  return `<div class="grid">${rows || '<section class="card c12"><div class="empty">기록된 모순이 없다. 생성 › 모순 대조를 실행한다.</div></section>'}</div>`;
}
async function setT(id, status) { await guard(async () => { await api("/api/tension", { id, status }); await refresh(); render(); }); }

// ───────── 브레인스토밍 결과 ─────────
async function vBrainstorm() {
  const runs = await api("/api/runs");
  if (!runs.length) return `<section class="card"><div class="empty">실행 기록이 없다. 생성 › 브레인스토밍을 실행한다.</div></section>`;
  sel.run = sel.run && runs.some((r) => r.id === sel.run) ? sel.run : runs[0].id;
  const d = await api("/api/run?id=" + sel.run);
  const cats = d.config.categories.map((c) => c.name);
  sel.cat = cats.includes(sel.cat) ? sel.cat : cats[0];
  const rv = d.reviews[sel.cat];
  const by = Object.fromEntries(d.ideas.map((i) => [i.id, i]));
  const bad = d.validation.filter((v) => !v.ok);
  let reviewHtml = '<div class="empty">이 부문은 아직 검토되지 않았다</div>';
  if (rv) {
    const sc = Object.fromEntries(rv.scored.map((s) => [s.id, s]));
    reviewHtml = `<table><tr><th>#</th><th>아이디어</th><th>참신</th><th>결속</th><th>플레이</th><th>파생</th><th>합계</th></tr>${rv.top.concat(rv.wild || []).map((id, i) => { const s = sc[id] || {}, x = by[id] || {}; return `<tr><td class="mono faint">${i < rv.top.length ? i + 1 : "★"}</td><td><b>${esc(x.title)}</b><div class="muted">${esc(x.pitch)}</div><div class="faint" style="font-size:12px">PC: ${esc(x.pc_hook)} · ${(x.involves || []).map(esc).join(", ")}</div></td>${["novel", "bind", "play", "spawn"].map((k) => `<td class="mono">${s[k] ?? ""}</td>`).join("")}<td><div class="row"><span class="mono">${s.total ?? ""}</span><div class="bar"><i style="width:${(s.total || 0) * 5}%"></i></div></div></td></tr>`; }).join("")}</table>
      <div class="grid" style="margin-top:14px"><div class="c6"><h3>군집 ${rv.clusters.length}</h3><ul>${rv.clusters.map((c) => `<li>${esc(c.label)} <span class="faint">(${c.members.length})</span></li>`).join("")}</ul></div>
      <div class="c6"><h3>탈락 ${rv.rejected.length}</h3><ul>${rv.rejected.map((x) => `<li>${esc((by[x.id] || {}).title || x.id)} — <span class="muted">${esc(x.reason)}</span></li>`).join("") || "<li>없음</li>"}</ul>
      <h3>모순 후보 ${rv.tension_candidates.length}</h3><ul>${rv.tension_candidates.map((x) => `<li>${esc(x.claims.join(" ↔ "))} <span class="faint">(${esc(x.entities.join(", "))})</span></li>`).join("") || "<li>없음</li>"}</ul>
      <p class="faint" style="font-size:12px">모순 후보는 색인에 자동으로 넣지 않는다. 채택하면 모순 대조를 실행한다.</p></div></div>`;
  }
  const seeds = d.seeds.map((s, i) => `<label style="display:flex;gap:6px;color:var(--ink)"><input type="checkbox" class="seedC" data-i="${i}" checked> ${esc(s.name)} <span class="faint">(${esc(s.type)}) ${esc(s.why)}</span></label>`).join("");
  const resume = !d.skeletons.length ? `<div class="row" style="margin-top:8px"><button class="btn sm" onclick="guard(()=>runJob('bs_resume',{run:'${d.id}',from:'${bad.length ? "diverge" : Object.keys(d.reviews).length < cats.length ? "review" : "combine"}'}))">남은 단계 이어서 실행</button></div>` : "";
  return `<div class="grid">
    <section class="card c4"><header><h2>실행</h2></header><table>${runs.map((r) => `<tr class="hover" data-run="${r.id}"><td class="mono ${r.id === sel.run ? "" : "faint"}">${r.id === sel.run ? "● " : ""}${r.id}</td><td>${r.ideas}</td><td>${r.skeletons ? "뼈대 ✓" : ""}</td></tr>`).join("")}</table>
      <h3 style="margin-top:14px">보고</h3><pre class="log">${esc((d.report || "보고서 없음").replace(/^# .*\n+|```/gm, ""))}</pre>
      ${bad.length ? `<h3 style="margin-top:10px" class="st-draft">검증 실패 렌즈 ${bad.length}</h3><ul>${bad.map((b) => `<li>${esc(b.cat)}›${esc(b.lens)} (${b.valid}) <span class="faint">${esc(b.errors.slice(0, 2).join("; "))}</span></li>`).join("")}</ul>` : ""}${resume}</section>
    <section class="card c8"><header><h2>부문별 검토</h2><div class="seg" id="catSeg">${cats.map((c) => `<button data-c="${esc(c)}" class="${c === sel.cat ? "on" : ""}">${esc(c)}</button>`).join("")}</div></header><div class="scroll">${reviewHtml}</div></section>
    <section class="card c8"><header><h2>시나리오 뼈대 ${d.skeletons.length}</h2></header>${d.skeletons.map((s, n) => `<div class="sk"><h2>${n + 1}. ${esc(s.title)}</h2><p class="muted">${esc(s.logline)}</p>
      <p><b>도입 훅</b> ${esc(s.hook)}</p><p><b>중심 갈등</b> ${esc(s.conflict)}</p><p><b>중반 반전</b> ${esc(s.twist)}</p><p><b>클라이맥스 딜레마</b> ${esc(s.dilemma)}</p>
      <p class="faint">아이디어: ${s.ideas.map((i) => esc((by[i] || {}).title || i)).join(" · ")}</p>${s.canon_tensions.length ? `<p class="faint">걸리는 정전·모순: ${s.canon_tensions.map(esc).join(" / ")}</p>` : ""}</div>`).join("") || '<div class="empty">조합 전</div>'}</section>
    <section class="card c4"><header><h2>배치 씨앗 후보 ${d.seeds.length}</h2></header>${seeds || '<div class="empty">없음</div>'}
      ${d.seeds.length ? `<div class="row" style="margin-top:12px"><button class="btn primary sm" id="toBatch">선택 후보를 배치 모드로</button></div>` : ""}
      ${d.usage ? `<h3 style="margin-top:14px">사용량</h3><pre class="log">${esc(Object.entries(d.usage.by_model || {}).map(([m, u]) => `${m}: ${u.calls}회 · 입력 ${u.input} · 출력 ${u.output} · 캐시읽기 ${u.cache_read}${u.cost_usd ? ` · $${u.cost_usd}` : ""}`).join("\n"))}</pre>` : ""}</section>
  </div>`;
}
function bindBrainstorm() {
  document.querySelectorAll("tr[data-run]").forEach((tr) => (tr.onclick = () => { sel.run = tr.dataset.run; render(); }));
  const cs = $("#catSeg"); if (cs) cs.onclick = (e) => { if (e.target.dataset.c) { sel.cat = e.target.dataset.c; render(); } };
  const tb = $("#toBatch");
  if (tb) tb.onclick = async () => { const d = await api("/api/run?id=" + sel.run); sel.seedText = [...document.querySelectorAll(".seedC:checked")].map((x) => d.seeds[+x.dataset.i]).map((s) => `${s.name} | ${s.type} | ${s.why}`).join("\n"); tab = "create"; wbNav(); render(); toast("배치 씨앗 칸에 넣었다. 확인 후 실행한다."); };
}

// ───────── 설정 파일 ─────────
async function vFiles() {
  const fl = await api("/api/files");
  sel.file = sel.file || fl[0];
  const f = await api("/api/file?path=" + encodeURIComponent(sel.file)).catch((e) => ({ path: sel.file, text: "", err: e.message }));
  const canon = sel.file.startsWith("canon/");
  return `<div class="grid"><section class="card c3"><header><h2>파일</h2></header><div class="filelist">${[...new Set([...fl, sel.file])].map((p) => `<button class="btn sm ${p === sel.file ? "on" : ""}" data-f="${esc(p)}">${esc(p)}</button>`).join("")}</div>
    <h3 style="margin-top:14px">새 스키마 유형</h3><input id="nsType" placeholder="ritual-site"><label>복사할 기존 유형</label><select id="nsFrom">${typeOpts("place")}</select>
    <div class="row" style="margin-top:8px"><button class="btn sm" id="nsMake">만들기</button></div><p class="faint" style="font-size:12px">세 태그(연료 30 / 파생 30 / 질감 40) 비율을 맞추고, 필드는 24~40개.</p></section>
    <section class="card c9" style="grid-column:span 9"><header><h2 class="mono">${esc(f.path)}</h2><div class="row">${canon ? '<span class="chip o">정전 — 저장 시 확인</span>' : ""}<button class="btn primary sm" id="fSave">저장</button></div></header>
    ${f.err ? `<p class="st-draft">${esc(f.err)}</p>` : ""}<textarea id="editor" spellcheck="false">${esc(f.text)}</textarea></section></div>`;
}
function bindFiles() {
  document.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => { sel.file = b.dataset.f; render(); }));
  $("#fSave").onclick = () => guard(async () => {
    const canon = sel.file.startsWith("canon/");
    if (canon && !confirm("정전 파일을 고친다. 정전은 이후 모든 생성의 고정 컨텍스트다. 저장할까?")) return;
    await api("/api/file", { path: sel.file, text: $("#editor").value, confirm_canon: canon }); await refresh(); toast("저장했다");
  });
  $("#nsMake").onclick = () => guard(async () => { const r = await api("/api/schema/new", { type: $("#nsType").value, from: $("#nsFrom").value }); await refresh(); sel.file = r.path; render(); });
}

// ───────── 설정 ─────────
async function vSettings() {
  const s = S.settings, au = await api("/api/auth").catch(() => ({ cli: {} }));
  const role = (k, lab) => `<tr><td>${lab}<div class="faint mono" style="font-size:11px">${k}</div></td><td><select data-rm="${k}">${["haiku", "sonnet", "opus"].map((m) => `<option ${s.roles[k].model === m ? "selected" : ""}>${m}</option>`).join("")}</select></td>
    <td><select data-re="${k}">${["", "low", "medium", "high", "xhigh", "max"].map((e) => `<option value="${e}" ${(s.roles[k].effort || "") === e ? "selected" : ""}>${e || "기본값"}</option>`).join("")}</select></td></tr>`;
  return `<div class="grid"><section class="card c6"><header><h2>볼트</h2></header><label>볼트 경로</label><input id="stVault" value="${esc(s.vault)}">
    <div class="row" style="margin-top:10px"><button class="btn primary" id="stSaveV">경로 저장</button><button class="btn" onclick="guard(async()=>{S=await api('/api/init',{});toast('볼트 구조를 만들었다 (기존 파일은 그대로)')})">볼트 구조 만들기</button></div>
    <h2 style="margin-top:22px">구독 모드 (claude -p)</h2><dl class="kv" style="margin-top:8px"><dt>실행 파일</dt><dd class="mono" style="word-break:break-all">${esc(au.cli.path || "-")}</dd><dt>로그인</dt><dd>${au.cli.loggedIn ? `<span class="st-canon">됨</span> (${esc(au.cli.authMethod)})` : '<span class="st-draft">안 됨</span> — PowerShell 에서 <span class="mono">claude auth login</span>'}</dd></dl>
    <label>claude 경로 직접 지정 (비우면 자동)</label><input id="stClaude" value="${esc(s.claude_path || "")}">
    <p class="modeinfo">구독 모드는 하위 프로세스에서 ANTHROPIC_API_KEY 를 지우고 실행한다. 키가 남아 있으면 과금이 API 로 조용히 넘어가기 때문이다.</p>
    <h2 style="margin-top:22px">API 모드</h2><dl class="kv" style="margin-top:8px"><dt>API 키</dt><dd>${au.api_key ? '<span class="st-canon">있음</span>' : '<span class="faint">없음</span>'} <span class="faint">~/claude/key.env → 프로젝트 key.env → 환경변수</span></dd></dl>
    <p class="modeinfo">프롬프트 캐시(context.md, 1시간)와 Batch API(50%)를 쓴다. Opus·Sonnet 호출은 거절 시 서버 측 대체 모델로 다시 시도한다.</p></section>
    <section class="card c6"><header><h2>역할별 모델 · effort</h2></header><table><tr><th>역할</th><th>모델</th><th>effort</th></tr>
      ${role("expand", "개체 생성 (A+B)")}${role("contradict", "모순 화해 (C)")}${role("brainstorm", "발산")}${role("review", "부문 검토")}${role("combine", "조합")}${role("scenario", "시나리오 엔진")}${role("editing", "편집 (회의·기획·합평·점검)")}${role("drafting", "자동집필 (InkOS · effort 무시)")}</table>
      <div class="split2"><div><label>동시 실행 (구독)</label><input id="stCc" type="number" min="1" max="12" value="${s.concurrency.cli}"></div><div><label>동시 실행 (API)</label><input id="stCa" type="number" min="1" max="16" value="${s.concurrency.api}"></div></div>
      <label>작업당 비용 상한 ($, API 환산 — 비우면 무제한)</label><input id="stMax" type="number" min="0" step="0.1" value="${s.max_usd ?? ""}" placeholder="예: 2">
      <p class="modeinfo">누적 비용이 상한에 닿으면 새 호출을 내지 않는다. 구독 모드에서는 토큰을 API 가격으로 환산해 센다.</p>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="stSaveR">저장</button></div></section></div>`;
}
function bindSettings() {
  $("#stSaveV").onclick = () => guard(async () => { S = await api("/api/settings", { vault: $("#stVault").value, claude_path: $("#stClaude").value }); toast("저장했다"); render(); });
  $("#stSaveR").onclick = () => guard(async () => {
    const roles = {}; Object.keys(S.settings.roles).forEach((k) => (roles[k] = { model: $(`[data-rm="${k}"]`).value, effort: $(`[data-re="${k}"]`).value }));
    S = await api("/api/settings", { roles, concurrency: { cli: +$("#stCc").value, api: +$("#stCa").value }, claude_path: $("#stClaude").value, max_usd: $("#stMax").value ? +$("#stMax").value : null }); toast("저장했다");
  });
}

async function render() {
  const v = { overview: vOverview, create: vCreate, entities: vEntities, tensions: vTensions, brainstorm: vBrainstorm, files: vFiles, settings: vSettings }[tab];
  const needVault = tab !== "settings" && tab !== "overview" && !S.vault_ready;
  if (needVault) { $("#wb-app").innerHTML = `<section class="card"><div class="empty">볼트가 없다. 개요에서 볼트를 만든다.</div></section>`; return; }
  let ok = true;
  $("#wb-app").style.opacity = .55;
  $("#wb-app").innerHTML = await v().catch((e) => { ok = false; return `<section class="card"><p class="st-draft">${esc(e.message)}</p></section>`; });
  $("#wb-app").style.opacity = "";
  if (ok) ({ create: bindCreate, entities: bindEntities, brainstorm: bindBrainstorm, files: bindFiles, settings: bindSettings }[tab] || (() => {}))();
}

document.addEventListener("studio:job", (e) => {
  const j = e.detail;
  if (["overview", "entities", "tensions", "brainstorm"].includes(tab) || (tab === "create" && j.kind === "single")) render();
});
document.addEventListener("studio:backend", () => { if (tab === "create") render(); });
function wbInit() { wbNav(); return render(); }

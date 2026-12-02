// 시나리오회의 모듈 — topdown_scenario_creator 엔진. 화면 뿌리: #sc-nav, #sc-app.
// 사람이 쓰는 md(답 블록 ```답 … ```, 체크박스 - [ ])는 엔진 계약이다. 폼으로 보여 주되 저장할 때 원형을 그대로 되살린다.
const SC = (() => {
  const TABS = [["progress", "진행"], ["docs", "문서"], ["graph", "그래프"]];
  const CMD = {
    run: ["인터뷰 진행", "답을 수거하고 게이트를 판정한 뒤 다음 질문을 낸다 (D0~D4)", false],
    draft: ["기획서 → start_plan 초안", "기획서 전체를 읽고 start_plan 초안을 쓴다", true],
    dump: ["그래프 → modify_plan", "지금 그래프 전체를 고칠 수 있는 문서로 뽑는다", false],
    flow: ["시퀀스·장면 골격 제안", "scenario_flow 에서 골격을 제안한다 (flow_proposals.md)", true],
    rows_dump: ["씬 행 표 뽑기", "state/scene_rows.md 로 씬 조건을 표로 뽑는다", false],
    rows_apply: ["씬 행 표 반영", "[x] 표시한 행만 scenes_*.json 에 반영한다", false],
    validate: ["검증", "θ·연대·생사 같은 규칙 위반을 찾는다", false],
    qsheet: ["Q-시트 생성", "씬별 집필 지시서를 qsheets/ 에 만든다 (편집 금지 파생물)", false],
  };
  let tab = "progress", st = null, file = null, model = null;
  try { tab = localStorage.getItem("sc-tab") || "progress"; } catch (e) {}
  const app = () => $("#sc-app");

  // ── md 폼: 파싱 → 화면 → 원문 그대로 직렬화 ──
  function parse(text) {
    const lines = text.split("\n"), segs = [];
    for (let i = 0; i < lines.length; i++) {
      const l = lines[i];
      if (l.trim() === "```답") {
        let j = i + 1; const body = [];
        while (j < lines.length && lines[j].trim() !== "```") body.push(lines[j++]);
        segs.push({ t: "fence", open: l, body: body.join("\n"), close: j < lines.length ? lines[j] : null });
        i = j; continue;
      }
      const m = l.match(/^(\s*)- \[([ xX])\] (.*)$/);
      if (m) { segs.push({ t: "check", ind: m[1], on: m[2] !== " ", label: m[3] }); continue; }
      segs.push({ t: "line", l });
    }
    return segs;
  }
  function serialize(segs) {
    const out = [];
    for (const s of segs) {
      if (s.t === "fence") { out.push(s.open, ...s.body.split("\n")); if (s.close !== null) out.push(s.close); }
      else if (s.t === "check") out.push(`${s.ind}- [${s.on ? "x" : " "}] ${s.label}`);
      else out.push(s.l);
    }
    return out.join("\n");
  }
  function formHtml(segs) {
    let html = "", inComment = false;
    segs.forEach((s, i) => {
      if (s.t === "fence") { html += `<textarea class="scf" data-i="${i}" rows="${Math.max(2, s.body.split("\n").length + 1)}" style="min-height:0;margin:6px 0 12px">${esc(s.body)}</textarea>`; return; }
      if (s.t === "check") { html += `<label class="sccheck" style="margin-left:${s.ind.length * 8}px"><input type="checkbox" data-i="${i}" ${s.on ? "checked" : ""}> <span>${esc(s.label)}</span></label>`; return; }
      const l = s.l;
      if (inComment || l.trim().startsWith("<!--")) { inComment = !l.includes("-->"); if (l.includes("field:")) html += `<div class="faint mono" style="font-size:10.5px">${esc((l.match(/field:\s*([^\s>]+)/) || [])[1] || "")}</div>`; return; }
      if (/^#{1,6} /.test(l)) { const lv = l.match(/^#+/)[0].length; html += `<div class="schead h${lv}">${esc(l.replace(/^#+\s*/, "").replace(/<!--.*?-->/g, ""))}</div>`; return; }
      if (l.startsWith(">")) { html += `<div class="muted" style="font-size:12.5px">${esc(l.replace(/^>\s?/, ""))}</div>`; return; }
      html += l.trim() ? `<div style="white-space:pre-wrap">${esc(l)}</div>` : `<div style="height:6px"></div>`;
    });
    return html;
  }
  function collect() {
    document.querySelectorAll("#sc-app textarea.scf").forEach((t) => (model[+t.dataset.i].body = t.value));
    document.querySelectorAll("#sc-app .sccheck input").forEach((c) => (model[+c.dataset.i].on = c.checked));
    return serialize(model);
  }

  // ── 화면 ──
  function nextStep() {
    if (!st.exists) return "";
    const p = st.progress, f = st.files;
    if (st.pending) return ["질문에 답한다", "문서 › " + st.pending + " 에 답을 쓰고 저장한 뒤 '인터뷰 진행'", st.pending];
    const sp = f.plan.find((x) => x.includes("start_plan"));
    if (!p && !sp) return ["기획서를 채운다", "문서 › input/기획서.md 를 쓰고 '인터뷰 진행'(인테이크) 또는 '초안(LLM)'", f.input[0]];
    if (p && p.stage === "D0" && sp) return ["start_plan 을 확인한다", "A섹션은 체크, B섹션(로그라인·결말·문체 앵커)은 직접 쓰고 '인터뷰 진행'", sp];
    if (p && p.stage > "D4") return ["Q-시트를 만든다", "인터뷰가 끝났다 (G0~G4). 'Q-시트 생성'으로 집필 지시서를 만든다", null];
    return ["인터뷰를 진행한다", "'인터뷰 진행'을 누른다. 막히면 출력에 남은 결손이 나온다", null];
  }
  function vSetup() {
    return `<div class="grid"><section class="card c7"><header><h2>이 작품에 시나리오 프로젝트가 없다</h2></header>
      <p class="muted">새 프로젝트를 만들면 <span class="mono">works/${esc(W.current)}/scenario/input/기획서.md</span> 가 엔진의 기획서 양식으로 생긴다.</p>
      <div class="row"><button class="btn primary" onclick="SC.create()">새 프로젝트 만들기</button></div></section>
      <section class="card c5"><header><h2>기존 프로젝트 연결</h2></header><label>프로젝트 폴더 (예: ~/claude/topdown_scenario_creator/output/scythia)</label>
      <input id="scLink" placeholder="C:\\...\\output\\<약칭>"><div class="row" style="margin-top:10px"><button class="btn" onclick="SC.create($('#scLink').value.trim())">연결</button></div></section></div>`;
  }
  function vProgress() {
    const p = st.progress || {}, gates = Object.keys(p.gates || {});
    const stages = ["D0", "D1", "D2", "D3", "D4"].map((d, i) => { const g = "G" + i, done = gates.includes(g), cur = p.stage === d;
      return `<div class="scstage ${done ? "done" : ""} ${cur ? "cur" : ""}"><b>${d}</b><span>${["인테이크", "작품 축", "부", "시퀀스·인물", "씬 배치"][i]}</span><i>${done ? g + " ✓" : cur ? "진행 중" : ""}</i></div>`; }).join("");
    const ns = nextStep();
    const cmds = Object.entries(CMD).map(([k, [n, d, llm]]) => `<div class="sccmd"><button class="btn ${k === "run" ? "primary" : ""} sm" onclick="SC.cmd('${k}')">${n}</button><span class="faint">${esc(d)}${llm ? ` <span class="chip o">LLM · ${S.settings.backend === "cli" ? "구독" : "API"}</span>` : ""}</span></div>`).join("");
    const sd = st.seed;
    return `<div class="grid">
      <section class="card c12"><header><h2>단계</h2><span class="chip">라운드 ${p.round ?? 0}</span></header><div class="scstages">${stages}</div>
        ${p.stale && p.stale.length ? `<p class="st-draft" style="margin-top:10px">stale: ${esc(p.stale.join(", "))} — 하위 산출물 재검토 필요</p>` : ""}</section>
      ${ns ? `<section class="card c12" style="border-color:var(--o)"><header><h2>다음 할 일 — ${esc(ns[0])}</h2>${ns[2] ? `<button class="btn sm" onclick="SC.open('${esc(ns[2])}')">문서 열기</button>` : ""}</header><p class="muted">${esc(ns[1])}</p></section>` : ""}
      <section class="card c7"><header><h2>엔진 명령</h2></header>${cmds}<p class="modeinfo">LLM 명령은 통합 백엔드(상단 구독/API)와 비용 상한을 따른다. 그 밖의 명령은 원래 CLI 와 같은 결과를 낸다.</p></section>
      <section class="card c5"><header><h2>그래프 요약</h2></header><dl class="kv">
        <dt>세계 규칙</dt><dd>${sd.world_rules ?? 0}</dd><dt>부</dt><dd>${sd.parts ?? 0}</dd><dt>시퀀스</dt><dd>${sd.sequences ?? 0}</dd><dt>씬</dt><dd>${st.scenes.length}</dd>
        <dt>인물</dt><dd>${sd.characters ?? 0}</dd><dt>사건</dt><dd>${sd.events ?? 0}</dd><dt>Belief</dt><dd>${sd.beliefs ?? 0}</dd><dt>복선</dt><dd>${sd.setup_payoff ?? 0}</dd>
        <dt>Q-시트</dt><dd>${st.files.qsheets.length}</dd><dt>폴더</dt><dd class="mono" style="word-break:break-all;font-size:11.5px">${esc(st.root)}</dd></dl></section>
      <section class="card c12"><header><h2>연계 — 설정증식에서 가져오기</h2><span class="chip t">설정 → 시나리오</span></header>
        <p class="muted">볼트의 인물은 '등장인물', 해결된 모순의 장치는 '절대 규칙', 그 밖의 개체는 '세계관 노트'에 표시된 블록으로 들어간다. 사람이 쓴 줄은 그대로 두고, 다시 보내면 블록만 바뀐다. 엔진은 start_plan 에서 <b>체크한 후보만</b> 반영한다.</p>
        <div class="row"><label class="sccheck" style="margin:0"><input type="checkbox" id="scInc"> 미확정 개체도 (미확정 표시)</label><button class="btn" onclick="SC.fromWorld()">기획서에 넣기</button></div></section></div>`;
  }
  async function vDocs() {
    const f = st.files;
    const groups = [["입력", f.input], ["계획", f.plan], ["상태", [st.pending, st.scene_rows].filter(Boolean)], ["Q-시트 (읽기 전용)", f.qsheets]];
    if (!file) file = st.pending || f.plan[0] || f.input[0];
    let body = '<div class="empty">문서를 고른다</div>';
    if (file) {
      const d = await api("/api/scenario/file?path=" + encodeURIComponent(file)).catch((e) => ({ text: "", err: e.message }));
      const ro = file.startsWith("qsheets/"), form = /(^plan\/|questions_pending|scene_rows)/.test(file) && !ro;
      model = form ? parse(d.text) : null;
      body = `<header><h2 class="mono" style="font-size:13px">${esc(file)}</h2><div class="row">
          ${form ? `<div class="seg" id="scMode"><button data-v="form" class="on">폼</button><button data-v="raw">원문</button></div>` : ""}
          ${ro ? '<span class="chip">파생물 — 고치지 말고 다시 생성</span>' : `<button class="btn primary sm" onclick="SC.save()">저장</button><button class="btn sm" onclick="SC.save(true)">저장 후 인터뷰 진행</button>`}</div></header>
        ${d.err ? `<p class="st-draft">${esc(d.err)}</p>` : ""}
        ${form ? `<div id="scForm" class="scform">${formHtml(model)}</div>` : ""}
        <textarea id="scRaw" spellcheck="false" ${ro ? "readonly" : ""} style="min-height:560px;${form ? "display:none" : ""}">${esc(d.text)}</textarea>`;
    }
    const list = (xs) => `<div class="filelist">${xs.map((x) => `<button class="btn sm ${x === file ? "on" : ""}" onclick="SC.open('${esc(x)}')">${esc(x.split("/").pop())}</button>`).join("")}</div>`;
    return `<div class="grid"><section class="card c3"><header><h2>문서</h2></header>${groups.map(([g, xs]) => !xs.length ? "" : g.startsWith("Q-시트")
        ? `<details ${file && file.startsWith("qsheets/") ? "open" : ""}><summary><h3 style="display:inline;margin:10px 0 4px">${g} ${xs.length}</h3></summary><div class="scroll" style="max-height:40vh">${list(xs)}</div></details>`
        : `<h3 style="margin:10px 0 4px">${g}</h3>${list(xs)}`).join("")}</section>
      <section class="card c9">${body}</section></div>`;
  }
  function vGraph() {
    if (!st.parts.length && !st.scenes.length) return `<section class="card"><div class="empty">그래프가 아직 없다 (graph/seed.json)</div></section>`;
    const seqs = (pid) => st.sequences.filter((s) => s.part === pid);
    const scn = (qid) => st.scenes.filter((s) => s.sequence === qid);
    const loose = st.scenes.filter((s) => !st.sequences.some((q) => q.id === s.sequence));
    return `<section class="card">${st.parts.map((p) => `<details open><summary><b>${esc(p.id)}</b> ${esc(p.title || "")} <span class="faint">시퀀스 ${seqs(p.id).length}</span></summary>
      ${seqs(p.id).map((q) => `<details style="margin-left:16px"><summary class="mono">${esc(q.id)} <span style="font-family:var(--sans)">${esc(q.title || "")}</span> <span class="faint">씬 ${scn(q.id).length}</span></summary>
        <table style="margin:4px 0 10px 16px;width:calc(100% - 16px)"><tr><th>씬</th><th>장소</th><th>들어갈 때</th><th>나갈 때</th></tr>${scn(q.id).map((s) => `<tr><td class="mono">${esc(s.id)}</td><td>${esc(s.place || "")}</td><td>${esc(s.entry || "")}</td><td>${esc(s.exit || "")}</td></tr>`).join("")}</table></details>`).join("")}</details>`).join("")}
      ${loose.length ? `<p class="faint">시퀀스 미배정 씬 ${loose.length}개</p>` : ""}</section>`;
  }

  async function render() {
    $("#sc-nav").innerHTML = TABS.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${n}</button>`).join("");
    $("#sc-nav").onclick = (e) => { const t = e.target.dataset.t; if (t) { tab = t; try { localStorage.setItem("sc-tab", t); } catch (er) {} render(); } };
    $("#sc-nav").style.display = st && st.exists ? "" : "none";
    if (!st || !st.exists) { app().innerHTML = vSetup(); return; }
    app().style.opacity = .55;
    app().innerHTML = tab === "docs" ? await vDocs() : tab === "graph" ? vGraph() : vProgress();
    app().style.opacity = "";
    const mode = $("#scMode");
    if (mode) mode.onclick = (e) => { const v = e.target.dataset.v; if (!v) return;
      if (v === "raw") { $("#scRaw").value = collect(); $("#scForm").style.display = "none"; $("#scRaw").style.display = ""; }
      else { model = parse($("#scRaw").value); $("#scForm").innerHTML = formHtml(model); $("#scForm").style.display = ""; $("#scRaw").style.display = "none"; }
      mode.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === v)); };
  }
  async function reload() { st = SC_STATUS = await api("/api/scenario/status"); drawStages(); if (st.exists && file && !Object.values(st.files).flat().concat([st.pending, st.scene_rows]).includes(file)) file = null; return render(); }

  document.addEventListener("studio:job", (e) => { if (e.detail.kind === "scenario") reload(); });
  document.addEventListener("studio:work", () => { file = null; reload(); });
  return {
    init: reload, reload,
    parse, serialize,
    create: (path) => guard(async () => { st = SC_STATUS = await api("/api/scenario/create", path ? { path } : {}); await refresh(); render(); toast("시나리오 프로젝트를 연결했다"); }),
    cmd: (k, fresh) => guard(() => runJob("scenario", { cmd: k, fresh: !!fresh })),
    open: (f) => { file = f; tab = "docs"; render(); },
    fromWorld: () => guard(async () => { const r = await api("/api/bridge", { kind: "to_scenario", include_draft: $("#scInc").checked });
      toast(`기획서에 넣었다: 인물 ${r.people} · 세계관 ${r.others} · 규칙 ${r.rules}`); file = "input/기획서.md"; tab = "docs"; reload(); }),
    save: (thenRun) => guard(async () => {
      const raw = $("#scRaw"), formShown = $("#scForm") && $("#scForm").style.display !== "none";
      await api("/api/scenario/file", { path: file, text: formShown ? collect() : raw.value });
      toast("저장했다");
      if (thenRun) await runJob("scenario", { cmd: "run" }); else reload();
    }),
  };
})();

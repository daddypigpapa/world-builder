// 편집 모듈 — StoryDeck(writing_with_ai) 이식. 화면 뿌리: #ed-nav, #ed-app.
// novelWriter 프로젝트는 읽기 전용(스냅샷 git 커밋만). 본문은 작가가 novelWriter 에서 쓰고, 여기선 회의·기획·시안·합평·점검만 한다.
const ED = (() => {
  const TABS = [["ms", "원고"], ["room", "작업실"], ["revise", "퇴고"], ["out", "산출물"]];
  const PLAN = { synopsis: "시놉시스", characters: "인물", worldbuilding: "세계관", structure: "구성안", scene_card: "장면 카드" };
  const KIND = { meeting: "회의록", plan: "기획", draft: "초안 시안", "review-report": "합평·점검" };
  let tab = "ms", st = null, handle = null, outPath = null, diffSel = { from: "", to: "" };
  try { tab = localStorage.getItem("ed-tab") || "ms"; } catch (e) {}
  const app = () => $("#ed-app");
  const llmChip = () => `<span class="chip o">LLM · ${S.settings.backend === "cli" ? "구독" : "API"} · ${esc(S.settings.roles.editing.model)}</span>`;

  function vSetup() {
    return `<div class="grid"><section class="card c8"><header><h2>novelWriter 프로젝트를 연결한다</h2></header>
      <p class="muted">원고의 정본은 novelWriter 다. 이 영역은 프로젝트를 <b>읽기만</b> 하고, 스냅샷 때 그 폴더에 git 커밋만 남긴다.</p>
      <label>프로젝트 폴더 (nwProject.nwx 가 있는 곳)</label><input id="edLink" placeholder="C:\\Writing\\novels\\작품">
      <div class="row" style="margin-top:10px"><button class="btn primary" onclick="ED.link($('#edLink').value.trim())">연결</button></div>
      <p class="modeinfo">연결 없이도 '작업실'(회의·기획·초안 시안)은 쓸 수 있다.</p>
      <div class="row" style="margin-top:6px"><button class="btn sm" onclick="ED.go('room')">작업실 열기</button></div></section></div>`;
  }
  const flat = (nodes, d = 0) => nodes.flatMap((n) => [{ ...n, d }, ...flat(n.children || [], d + 1)]);
  function vFromDraft() {
    const fs = st.imports.filter((f) => f.name.startsWith("inkos-"));
    if (!fs.length) return "";
    return `<section class="card c12"><header><h2>집필에서 온 원고</h2><span class="chip o">집필 → 편집</span></header>
      <p class="muted">자동집필 영역에서 보낸 장 사본이다. 합평·점검 때 설정 노트 자리에 볼트 정전 요약이 들어간다.</p>
      <label class="sccheck" style="margin:0 0 6px"><input type="checkbox" id="edInc"> 미확정 개체도 설정 노트에</label>
      ${fs.map((f) => `<div class="sccmd"><span class="mono" style="flex:1">${esc(f.name)}</span><button class="btn sm" onclick="ED.fileJob('review','imports/${esc(f.name)}')">합평 (5인)</button><button class="btn sm" onclick="ED.fileJob('consistency','imports/${esc(f.name)}')">일관성 점검</button></div>`).join("")}</section>`;
  }
  async function vMs() {
    if (!st.tree) return `<div class="grid">${vFromDraft()}</div>` + vSetup();
    const items = flat(st.tree.roots), s = st.stats;
    let reader = '<div class="empty">문서를 고른다</div>';
    if (handle) {
      const d = await api("/api/editing/doc?handle=" + encodeURIComponent(handle)).catch((e) => ({ text: "", err: e.message, meta: {} }));
      const tags = Object.entries(d.meta || {}).filter(([k, v]) => v && v.length && k !== "synopsis").map(([k, v]) => `<span class="chip">@${esc(k)}: ${esc([].concat(v).join(", "))}</span>`).join(" ");
      reader = `<header><h2>${esc(d.name || handle)}</h2><div class="row"><button class="btn sm" onclick="ED.review('${handle}')">합평 (5인)</button><button class="btn sm" onclick="ED.check('${handle}')">일관성 점검</button></div></header>
        <div class="row" style="margin-bottom:8px">${tags}</div>${d.err ? `<p class="st-draft">${esc(d.err)}</p>` : ""}
        <div class="scroll" style="max-height:62vh;white-space:pre-wrap;font-size:14px;line-height:1.8">${esc(d.text)}</div>`;
    }
    return `<div class="grid"><section class="card c4"><header><h2>${esc(st.tree.title)}</h2><span class="chip">읽기 전용</span></header>
        <dl class="kv"><dt>원고 문서</dt><dd>${s.counts.novelFiles}</dd><dt>노트</dt><dd>${s.counts.noteFiles}</dd><dt>원고 단어</dt><dd>${s.totals.novelWords}</dd></dl>
        <div class="scroll" style="max-height:52vh;margin-top:10px">${items.map((n) => `<div class="edtree ${n.handle === handle ? "on" : ""}" style="padding-left:${n.d * 14 + 6}px" ${n.type === "FILE" || n.type === "FOLDER" ? `onclick="ED.open('${n.handle}')"` : ""}>
          <span class="faint mono" style="font-size:10.5px">${n.type === "ROOT" ? n.class : n.layout === "NOTE" ? "노트" : n.type === "FOLDER" ? "폴더" : "원고"}</span> ${esc(n.name)}${n.wordCount ? ` <span class="faint">${n.wordCount}</span>` : ""}</div>`).join("")}</div>
        <div class="row" style="margin-top:12px"><button class="btn sm" onclick="ED.check('')">작품 전체 일관성 점검</button></div>
        <p class="modeinfo mono" style="word-break:break-all">${esc(st.nw)}</p></section>
      <section class="card c8">${reader}</section>${vFromDraft()}</div>`;
  }
  function vRoom() {
    const imps = st.imports.map((f) => `<label class="sccheck"><input type="checkbox" data-ref="imports/${esc(f.name)}"> ${esc(f.name)} <span class="faint">${f.size}B</span></label>`).join("") || '<p class="faint">imports/ 에 파일이 없다</p>';
    return `<div class="grid">
      <section class="card c6"><header><h2>아이디어 회의</h2>${llmChip()}</header><p class="muted">발상가·비판자·독자 대변인이 독립 제안 → 교차 반박 → 사회자 종합 (7회 호출).</p>
        <label>안건</label><textarea id="mtTopic" style="min-height:80px"></textarea><div class="row" style="margin-top:10px"><button class="btn primary" onclick="ED.meeting()">회의 시작</button></div></section>
      <section class="card c6"><header><h2>기획</h2>${llmChip()}</header>
        <label>종류</label><select id="plKind">${Object.entries(PLAN).map(([k, n]) => `<option value="${k}">${n}</option>`).join("")}</select>
        <label>지시</label><textarea id="plIns" style="min-height:80px"></textarea>
        <details style="margin-top:8px"><summary>맥락 파일 (works/${esc(W.current)}/editing/imports)</summary>${imps}</details>
        <div class="row" style="margin-top:10px"><button class="btn primary" onclick="ED.plan()">기획 생성</button><span class="faint">novelWriter 마크업으로 나온다 — 붙여 넣어 쓴다</span></div></section>
      <section class="card c12"><header><h2>초안 시안</h2>${llmChip()}</header><p class="muted">장면 카드 하나로 문체가 다른 시안을 2~4개 만든다. 참고용이다 — 본문은 작가가 novelWriter 에서 쓴다.</p>
        <label>장면 카드</label><textarea id="dfCard" style="min-height:90px"></textarea>
        <div class="row" style="margin-top:10px"><select id="dfN" style="width:auto">${[2, 3, 4].map((n) => `<option>${n}</option>`).join("")}</select><button class="btn primary" onclick="ED.drafts()">시안 만들기</button></div></section></div>`;
  }
  async function vRevise() {
    if (!st.tree) return vSetup();
    const snaps = st.snapshots, reps = st.outputs.filter((o) => o.kind === "review-report");
    const opt = (sel) => snaps.map((s) => `<option value="${s.git_hash}" ${s.git_hash === sel ? "selected" : ""}>${esc(s.label)} · ${s.git_hash.slice(0, 8)}</option>`).join("");
    if (!diffSel.from && snaps.length > 1) diffSel = { from: snaps[1].git_hash, to: snaps[0].git_hash };
    let diffHtml = "";
    if (diffSel.from && diffSel.to && diffSel.from !== diffSel.to) {
      const d = await api(`/api/editing/diff?from=${diffSel.from}&to=${diffSel.to}`).catch((e) => ({ files: [], err: e.message }));
      diffHtml = d.err ? `<p class="st-draft">${esc(d.err)}</p>` : d.files.length ? d.files.map((f) => `<details><summary class="mono">${esc(f.change)} · ${esc(f.path)}</summary><pre class="log" style="max-height:40vh">${f.patch.split("\n").map((l) => `<span style="color:${l.startsWith("+") && !l.startsWith("+++") ? "var(--g)" : l.startsWith("-") && !l.startsWith("---") ? "var(--r)" : "inherit"}">${esc(l)}</span>`).join("\n")}</pre></details>`).join("") : '<p class="faint">변경 없음</p>';
    }
    return `<div class="grid">
      <section class="card c5"><header><h2>스냅샷</h2><span class="chip">git 커밋 ${snaps.length}</span></header>
        <label>이름</label><input id="snLabel" placeholder="예: 3장 퇴고 1차">
        <label>반영한 합평 리포트 (선택)</label><select id="snRep"><option value="">없음</option>${reps.map((o) => `<option value="${esc(o.path)}">${esc(o.name)}</option>`).join("")}</select>
        <div class="row" style="margin-top:10px"><button class="btn primary" onclick="ED.snap()">스냅샷 찍기</button></div>
        <table style="margin-top:12px"><tr><th>이름</th><th>커밋</th><th>단어</th></tr>${snaps.map((s) => `<tr><td>${esc(s.label)}${s.report ? ' <span class="chip t">합평 연결</span>' : ""}</td><td class="mono">${s.git_hash.slice(0, 8)}</td><td class="mono">${(s.stats.totals || {}).novelWords ?? ""}</td></tr>`).join("") || '<tr><td colspan="3" class="faint">없음</td></tr>'}</table></section>
      <section class="card c7"><header><h2>비교</h2>${llmChip()}</header>
        <div class="split2"><div><label>이전</label><select id="dfFrom">${opt(diffSel.from)}</select></div><div><label>이후</label><select id="dfTo">${opt(diffSel.to)}</select></div></div>
        <div class="row" style="margin-top:10px"><button class="btn" onclick="ED.cmp()">비교</button><button class="btn" onclick="ED.summary()">변화 요약 (LLM)</button></div>
        <div style="margin-top:12px">${diffHtml}</div></section></div>`;
  }
  async function vOut() {
    const os = st.outputs;
    if (!outPath && os.length) outPath = os[0].path;
    let body = '<div class="empty">산출물이 없다</div>';
    if (outPath) {
      const d = await api("/api/editing/output?path=" + encodeURIComponent(outPath)).catch((e) => ({ text: e.message }));
      body = `<header><h2 class="mono" style="font-size:13px">${esc(outPath)}</h2>${outPath.startsWith("30_reviews/") ? `<div class="row"><span class="faint" style="font-size:12px">고른 부분(없으면 전체)을 되먹임 →</span><button class="btn sm" onclick="ED.feed('worldbuild')">설정</button><button class="btn sm" onclick="ED.feed('scenario')">시나리오</button></div>` : ""}</header><div class="scroll" style="max-height:66vh;white-space:pre-wrap;font-size:13.5px;line-height:1.7">${esc(d.text.replace(/^---\n[\s\S]*?\n---\n/, ""))}</div>`;
    }
    return `<div class="grid"><section class="card c4"><header><h2>산출물</h2><span class="chip">${os.length}</span></header><div class="scroll" style="max-height:66vh">
      ${os.map((o) => `<div class="edtree ${o.path === outPath ? "on" : ""}" onclick="ED.show('${esc(o.path)}')"><span class="chip">${KIND[o.kind]}</span> ${esc(o.name)}<div class="faint mono" style="font-size:10.5px">${esc(o.created_at)}</div></div>`).join("")}</div></section>
      <section class="card c8">${body}</section></div>`;
  }

  async function render() {
    $("#ed-nav").innerHTML = TABS.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${n}</button>`).join("");
    $("#ed-nav").onclick = (e) => { const t = e.target.dataset.t; if (t) ED.go(t); };
    if (!st) return;
    app().innerHTML = st.error ? `<section class="card"><p class="st-draft">${esc(st.error)}</p></section>${vSetup()}`
      : tab === "room" ? vRoom() : tab === "revise" ? await vRevise() : tab === "out" ? await vOut() : await vMs();
  }
  async function reload() { st = ED_STATUS = await api("/api/editing/status"); drawStages(); return render(); }
  const job = (params) => guard(() => runJob("editing", params));
  const need = (v, m) => { if (!v) toast(m); return !!v; };

  document.addEventListener("studio:job", (e) => {
    if (e.detail.kind !== "editing") return;
    const r = e.detail.result;
    if (r && r.paths && r.paths.length) { outPath = r.paths[0]; tab = "out"; }
    reload();
  });
  document.addEventListener("studio:work", () => { handle = outPath = null; diffSel = { from: "", to: "" }; reload(); });
  return {
    init: reload, reload,
    go: (t) => { tab = t; try { localStorage.setItem("ed-tab", t); } catch (er) {} render(); },
    link: (path) => guard(async () => { st = ED_STATUS = await api("/api/editing/link", { path }); await refresh(); render(); toast("novelWriter 프로젝트를 연결했다"); }),
    open: (h) => { handle = h; render(); },
    show: (p) => { outPath = p; render(); },
    review: (h) => job({ cmd: "review", handle: h }),
    fileJob: (cmd, file) => job({ cmd, file, include_draft: !!($("#edInc") || {}).checked }),
    feed: (target) => guard(async () => { const r = await api("/api/bridge", { kind: "feedback", target, report: outPath, excerpt: String(window.getSelection() || "").trim() });
      toast("되먹임 함에 넣었다: " + r.file.split(/[\\/]/).slice(-2).join("/")); }),
    check: (h) => job({ cmd: "consistency", scope: h }),
    meeting: () => { const t = $("#mtTopic").value.trim(); if (need(t, "안건을 쓴다")) job({ cmd: "meeting", topic: t }); },
    plan: () => { const i = $("#plIns").value.trim(); if (need(i, "지시를 쓴다")) job({ cmd: "plan", kind: $("#plKind").value, instruction: i, refs: [...document.querySelectorAll("[data-ref]:checked")].map((c) => c.dataset.ref) }); },
    drafts: () => { const c = $("#dfCard").value.trim(); if (need(c, "장면 카드를 쓴다")) job({ cmd: "drafts", card: c, n: +$("#dfN").value }); },
    snap: () => guard(async () => { const s = await api("/api/editing/snapshot", { label: $("#snLabel").value.trim(), report: $("#snRep").value }); toast("스냅샷 " + s.git_hash.slice(0, 8)); diffSel = { from: "", to: "" }; reload(); }),
    cmp: () => { diffSel = { from: $("#dfFrom").value, to: $("#dfTo").value }; render(); },
    summary: () => { const a = $("#dfFrom").value, b = $("#dfTo").value; if (need(a && b && a !== b, "서로 다른 두 스냅샷을 고른다")) job({ cmd: "diff_summary", from: a, to: b }); },
  };
})();

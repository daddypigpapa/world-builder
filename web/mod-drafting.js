// 자동집필 모듈 — InkOS 2.0 (vendor/inkos2). 화면 뿌리: #dr-nav, #dr-app.
// InkOS 는 자기 LLM 클라이언트를 쓰므로 상단 구독/API 와 관계없이 항상 API 키로 과금된다.
const DR = (() => {
  const TABS = [["book", "원고"], ["new", "새 책"]];
  const MODE_KO = { "spot-fix": "부분 고침", polish: "다듬기", rewrite: "다시 쓰기", rework: "구조 고침", "anti-detect": "AI 티 지우기" };
  let tab = "book", st = null, bookId = null, chap = null;
  try { tab = localStorage.getItem("dr-tab") || "book"; bookId = localStorage.getItem("dr-book"); } catch (e) {}
  const app = () => $("#dr-app");
  const book = () => (st.books || []).find((b) => b.id === bookId) || (st.books || [])[0];
  const apiChip = () => `<span class="chip o">LLM · API 과금 · ${esc(st.model)}</span>`;

  function vSetup() {
    return `<div class="grid"><section class="card c7"><header><h2>이 작품에 집필 프로젝트가 없다</h2></header>
      <p class="muted">새 프로젝트를 만들면 <span class="mono">works/${esc(W.current)}/inkos/</span> 에 InkOS 2.0 프로젝트가 생긴다 (한국어 분량 집계를 위해 언어는 zh).</p>
      <div class="row"><button class="btn primary" onclick="DR.create()">새 프로젝트 만들기</button></div></section>
      <section class="card c5"><header><h2>기존 InkOS 2.0 프로젝트 연결</h2></header><label>프로젝트 폴더 (inkos.json 이 있는 곳)</label>
      <input id="drLink" placeholder="C:\\...\\proj"><div class="row" style="margin-top:10px"><button class="btn" onclick="DR.create($('#drLink').value.trim())">연결</button></div></section></div>`;
  }
  function vNew() {
    return `<div class="grid"><section class="card c8"><header><h2>새 책</h2>${apiChip()}</header>
      <div class="split2"><div><label>제목</label><input id="nbTitle"></div><div><label>장르 (InkOS 장르 id, 모르면 other)</label><input id="nbGenre" value="other"></div></div>
      <div class="split2"><div><label>목표 장 수</label><input id="nbCh" type="number" min="1" value="3"></div><div><label>장당 목표 글자 수</label><input id="nbW" type="number" min="100" value="1500"></div></div>
      <div class="split2"><div><label>최소 글자 수</label><input id="nbMin" type="number" value="1200"></div><div><label>최대 글자 수</label><input id="nbMax" type="number" value="1800"></div></div>
      <label>기획 (brief) — 줄거리·인물·문체. InkOS 가 이걸로 설정 문서와 장 지도를 만든다</label><textarea id="nbBrief" style="min-height:260px"></textarea>
      <div class="row" style="margin-top:10px"><button class="btn primary" onclick="DR.newBook()">책 만들기</button><span class="faint">약 3분 · 실측 $0.30 (Sonnet)</span></div></section>
      <section class="card c4"><header><h2>참고</h2></header><ul class="muted" style="padding-left:18px;margin:0">
      <li>분량 범위는 CLI 가 넘기지 않아 만든 뒤 book.json 에 직접 적는다.</li><li>글자 수는 공백 제외(zh_chars)로 센다.</li>
      <li>장 제목 앞 <span class="mono">第N章</span> 같은 틀 문자열은 중국어로 남는다.</li></ul></section></div>`;
  }
  function obsHtml(obs) {
    if (!obs || !obs.length) return '<p class="faint">검토 결과(observation) 없음</p>';
    return obs.map((o) => `<div style="border-top:1px solid var(--line);padding:8px 0"><div class="row"><span class="chip ${o.assessment === "issue" ? "r" : o.assessment === "resolved" ? "t" : ""}">${esc(o.assessment || "observation")}</span>
      ${o.category ? `<span class="chip">${esc(o.category)}</span>` : ""}<span class="mono faint" style="font-size:11px">${esc(o.code || "")}</span></div>
      <div style="margin-top:4px">${esc(o.summary)}</div>${o.reviewQuestion ? `<div class="muted" style="font-size:12.5px">질문: ${esc(o.reviewQuestion)}</div>` : ""}
      ${(o.evidence || []).map((e) => `<div class="faint" style="font-size:12px;border-left:2px solid var(--line);padding-left:8px;margin-top:4px">${esc(typeof e === "string" ? e : JSON.stringify(e))}</div>`).join("")}</div>`).join("");
  }
  async function vBook() {
    const b = book();
    if (!b) return `<section class="card"><div class="empty">책이 없다. '새 책' 탭에서 만든다.</div></section>`;
    const chs = b.chapters, words = chs.reduce((a, c) => a + (c.wordCount || 0), 0);
    const inRange = (c) => !b.minChapterLength || (c.wordCount >= b.minChapterLength && c.wordCount <= b.maxChapterLength);
    if (chap && !chs.some((c) => c.number === chap)) chap = null;
    let reader = '<div class="empty">장을 고른다</div>';
    if (chap) {
      const d = await api(`/api/drafting/chapter?book=${encodeURIComponent(b.id)}&n=${chap}`).catch((e) => ({ text: "", err: e.message }));
      const c = chs.find((x) => x.number === chap);
      reader = `<header><h2>${chap}장 ${esc(c.title || "")}</h2><div class="row"><span class="chip ${inRange(c) ? "t" : "r"}">${c.wordCount}자</span><button class="btn sm" onclick="DR.toEditing(${chap})">편집으로 보내기</button></div></header>
        ${d.err ? `<p class="st-draft">${esc(d.err)}</p>` : ""}<div class="split2" style="grid-template-columns:3fr 2fr">
        <div class="scroll" style="max-height:64vh;white-space:pre-wrap;font-size:14px;line-height:1.8">${esc(d.text)}</div>
        <div class="scroll" style="max-height:64vh"><h3>검토 결과 ${c.observations.length}</h3>${obsHtml(c.observations)}</div></div>`;
    }
    const next = chs.length + 1, done = chs.length >= (b.targetChapters || 0);
    return `<div class="grid">
      <section class="card c4"><header><h2>${esc(b.title)}</h2>${(st.books || []).length > 1 ? `<select id="drBook" style="width:auto">${st.books.map((x) => `<option value="${x.id}" ${x.id === b.id ? "selected" : ""}>${esc(x.title)}</option>`).join("")}</select>` : `<span class="chip">${esc(b.id)}</span>`}</header>
        <dl class="kv"><dt>장</dt><dd>${chs.length} / ${b.targetChapters}</dd><dt>글자</dt><dd>${words.toLocaleString()}</dd>
        <dt>분량 범위</dt><dd>${b.minChapterLength ? `${b.minChapterLength}~${b.maxChapterLength}` : `목표 ${b.chapterWordCount}`}</dd>
        <dt>누적 비용</dt><dd>$${st.usage.usd} <span class="faint">(${st.usage.calls}회)</span></dd></dl>
        <table style="margin-top:10px"><tr><th>장</th><th>제목</th><th>글자</th><th>검토</th></tr>${chs.map((c) => `<tr class="hover" onclick="DR.open(${c.number})" style="${c.number === chap ? "background:color-mix(in srgb,var(--o) 10%,transparent)" : ""}">
          <td class="mono">${c.number}</td><td>${esc(c.title || "")}</td><td class="mono ${inRange(c) ? "" : "st-draft"}">${c.wordCount}</td>
          <td>${c.observations.length ? `<span class="chip ${c.observations.some((o) => o.assessment === "issue") ? "r" : ""}">${c.observations.length}</span>` : '<span class="faint">0</span>'}</td></tr>`).join("") || '<tr><td colspan="4" class="faint">아직 장이 없다</td></tr>'}</table></section>
      <section class="card c8"><header><h2>${done ? "목표 장 수를 채웠다" : `다음: ${next}장 집필`}</h2>${apiChip()}</header>
        <div class="split2"><div><label>쓸 장 수</label><input id="drCount" type="number" min="1" value="1"></div><div><label>장당 글자 수 (비우면 책 설정)</label><input id="drWords" type="number" placeholder="${b.chapterWordCount}"></div></div>
        <label>이번 장 지시 (context) — 시나리오 Q-시트나 원하는 전개를 붙여 넣는다</label>
        ${SC_STATUS && SC_STATUS.exists && SC_STATUS.files.qsheets.length ? `<div class="row" style="margin-bottom:6px"><select id="drQs" multiple size="3" style="flex:1">${SC_STATUS.files.qsheets.map((f) => `<option value="${esc(f)}">${esc(f.split("/").pop().replace(".md", ""))}</option>`).join("")}</select>
          <button class="btn sm" onclick="DR.loadQs()">Q-시트 → 지시</button></div>` : ""}
        <textarea id="drCtx" style="min-height:90px"></textarea>
        <div class="row" style="margin-top:10px"><button class="btn primary" onclick="DR.write()">집필</button><span class="faint">장당 약 3분 · 실측 $0.45 (Sonnet)</span></div>
        <details style="margin-top:14px"><summary><b>장 수정 · 내보내기</b></summary>
          <div class="split2"><div><label>장 번호 (비우면 마지막 장)</label><input id="rvCh" type="number" min="1" value="${chap || ""}"></div>
          <div><label>방식</label><select id="rvMode">${Object.entries(MODE_KO).map(([k, n]) => `<option value="${k}">${n} (${k})</option>`).join("")}</select></div></div>
          <label>수정 지시 (비우면 저장된 검토 결과로 고친다)</label><input id="rvBrief">
          <div class="row" style="margin-top:10px"><button class="btn" onclick="DR.revise()">수정</button><button class="btn" onclick="DR.exportMd()">md 로 내보내기</button></div></details>
        <details style="margin-top:10px"><summary><b>연계 — 설정 정전을 자료로 연결</b></summary>
          <p class="muted">볼트의 정전 요약을 InkOS 자료로 넣고 이 책에 연결한다(LLM 없음). 다음 장부터 집필 맥락에 들어간다.</p>
          <div class="row"><label class="sccheck" style="margin:0"><input type="checkbox" id="drInc"> 미확정 개체도</label><button class="btn" onclick="DR.bindCanon()">정전 연결</button></div></details></section>
      <section class="card c12">${reader}</section></div>`;
  }

  async function render() {
    $("#dr-nav").innerHTML = TABS.map(([k, n]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${n}</button>`).join("");
    $("#dr-nav").onclick = (e) => { const t = e.target.dataset.t; if (t) { tab = t; try { localStorage.setItem("dr-tab", t); } catch (er) {} render(); } };
    $("#dr-nav").style.display = st && st.exists ? "" : "none";
    if (!st || !st.exists) { app().innerHTML = vSetup(); return; }
    app().innerHTML = tab === "new" ? vNew() : await vBook();
    const bs = $("#drBook");
    if (bs) bs.onchange = () => { bookId = bs.value; chap = null; try { localStorage.setItem("dr-book", bookId); } catch (e) {} render(); };
  }
  async function reload() { st = DR_STATUS = await api("/api/drafting/status"); drawStages(); return render(); }
  const val = (id) => $(id).value.trim();
  const job = (params) => guard(() => runJob("drafting", { book: book() && book().id, ...params }));

  document.addEventListener("studio:job", (e) => {
    if (e.detail.kind !== "drafting") return;
    const r = e.detail.result;
    if (r && r.bookId) { bookId = r.bookId; tab = "book"; try { localStorage.setItem("dr-book", bookId); localStorage.setItem("dr-tab", "book"); } catch (er) {} }
    if (Array.isArray(r) && r.length) chap = r[r.length - 1].chapterNumber;
    if (r && r.chapterNumber) chap = r.chapterNumber;
    reload();
  });
  document.addEventListener("studio:work", () => { chap = null; bookId = null; reload(); });
  return {
    init: reload, reload,
    create: (path) => guard(async () => { st = DR_STATUS = await api("/api/drafting/create", path ? { path } : {}); await refresh(); render(); toast("집필 프로젝트를 연결했다"); }),
    open: (n) => { chap = n; render(); },
    newBook: () => {
      if (!val("#nbTitle") || !val("#nbBrief")) return toast("제목과 기획을 쓴다");
      job({ cmd: "book_create", title: val("#nbTitle"), genre: val("#nbGenre"), chapters: +val("#nbCh"), words: +val("#nbW"),
            min: +val("#nbMin") || null, max: +val("#nbMax") || null, brief: $("#nbBrief").value });
    },
    write: () => job({ cmd: "write", count: +val("#drCount") || 1, words: +val("#drWords") || null, context: $("#drCtx").value }),
    revise: () => job({ cmd: "revise", chapter: +val("#rvCh") || null, mode: $("#rvMode").value, brief: val("#rvBrief") }),
    exportMd: () => job({ cmd: "export", format: "md" }),
    loadQs: () => guard(async () => {
      const fs = [...$("#drQs").selectedOptions].map((o) => o.value); if (!fs.length) return toast("Q-시트를 고른다");
      const ts = await Promise.all(fs.map((f) => api("/api/scenario/file?path=" + encodeURIComponent(f))));
      $("#drCtx").value = ts.map((d) => d.text.replace(/^<!--[\s\S]*?-->\s*/, "").trim()).join("\n\n---\n\n"); toast(`Q-시트 ${fs.length}개를 지시로 넣었다`);
    }),
    bindCanon: () => guard(async () => { const r = await api("/api/bridge", { kind: "to_drafting", book: book().id, include_draft: $("#drInc").checked });
      toast(`정전 ${r.entities}개를 자료로 연결했다 (연결 ${r.bindings}건)`); }),
    toEditing: (n) => guard(async () => { const r = await api("/api/bridge", { kind: "to_editing", book: book().id, number: n });
      toast("편집 영역으로 보냈다: " + r.file); if (window.ED) ED.reload(); }),
  };
})();

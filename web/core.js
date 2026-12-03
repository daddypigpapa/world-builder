// 통합 스튜디오 공통: API 호출, 알림, 백엔드 선택, 작업 큐 표시, 작품 선택.
// 모듈 스크립트(premise.js·scenario.js·draft.js·editing.js)는 이 파일 뒤에 읽힌다. 작업이 끝나면 "studio:job" 이벤트를 보낸다.
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let S = null, W = null, activeJob = null;  // S: /api/state, W: /api/works

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function toast(m) { const t = document.createElement("div"); t.className = "toast"; t.textContent = m; document.body.append(t); setTimeout(() => t.remove(), 3200); }
async function guard(fn) { try { return await fn(); } catch (e) { toast("오류: " + e.message); } }

function backendSeg() {
  const seg = $("#backendSeg");
  seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.b === S.settings.backend));
  seg.onclick = (e) => { const b = e.target.dataset.b; if (b) guard(async () => { S = await api("/api/settings", { backend: b }); backendSeg(); toast(b === "cli" ? "구독 모드 (claude -p)" : "API 모드 (API 키 과금)"); document.dispatchEvent(new CustomEvent("studio:backend")); }); };
}
async function refresh() {
  [S, W] = await Promise.all([api("/api/state"), api("/api/works")]);
  backendSeg();
  document.dispatchEvent(new CustomEvent("studio:state"));
}

// ───────── 작업 ─────────
const JOB_KO = { single: "대화형", batch: "배치", contradict: "모순 화해", brainstorm: "브레인스토밍", bs_resume: "브레인스토밍 이어서", scenario: "시나리오 엔진", drafting: "집필 (InkOS)", editing: "편집" };
async function runJob(kind, params) {
  if (activeJob && activeJob.status !== "done" && activeJob.status !== "error") return toast("이미 실행 중인 작업이 있다");
  const { id } = await api("/api/jobs", { kind, params: { backend: S.settings.backend, ...params } });
  activeJob = { id, kind, status: "queued", log: [] };
  pollJob();
}
async function pollJob() {
  const j = activeJob; if (!j) return;
  let d;
  try { d = await api(`/api/job?id=${j.id}&from=${j.log.length}`); } catch (e) { setTimeout(pollJob, 4000); return; }  // 일시 오류면 다시 묻는다
  j.log.push(...d.log); j.status = d.status; j.result = d.result; j.error = d.error;
  drawDock();
  if (d.status === "done" || d.status === "error") { await refresh(); document.dispatchEvent(new CustomEvent("studio:job", { detail: j })); return; }
  setTimeout(pollJob, 1500);
}
function drawDock() {
  const j = activeJob, dock = $("#jobdock"); if (!j) return;
  dock.hidden = false;
  dock.innerHTML = `<div class="card"><header><div class="row"><span class="pulse ${j.status}"></span><h2>${JOB_KO[j.kind] || j.kind}</h2><span class="chip">${{ queued: "대기", running: "실행 중", done: "완료", error: "오류" }[j.status]}</span></div>
    <div class="row"><button class="btn sm" id="dockMin">접기</button>${j.status === "done" || j.status === "error" ? '<button class="btn sm" id="dockClose">닫기</button>' : ""}</div></header>
    <pre class="log" id="dockLog">${esc(j.log.join("\n"))}</pre></div>`;
  const lg = $("#dockLog"); lg.scrollTop = lg.scrollHeight;
  $("#dockMin").onclick = () => dock.classList.toggle("min");
  const c = $("#dockClose"); if (c) c.onclick = () => { dock.hidden = true; activeJob = null; };
}
async function resumeRunningJob() {
  const jobs = await api("/api/jobs").catch(() => []);
  const running = jobs.find((j) => j.status === "running" || j.status === "queued");
  if (running) { activeJob = { id: running.id, kind: running.kind, status: running.status, log: [] }; pollJob(); }
}

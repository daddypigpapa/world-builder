// 해·달 스위치: 새 테마가 스위치에서 가는 잉크 줄기로 흘러내려 바닥에서 튀고, 물결치며 차오른다.
(function () {
  const root = document.documentElement;
  const KEY = "wb-theme";
  const sys = () => (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  root.dataset.theme = saved || sys();
  const set = (t) => { root.dataset.theme = t; try { localStorage.setItem(KEY, t); } catch (e) {} };

  // 다각형 꼭짓점 수를 모든 프레임에서 같게 유지해야 clip-path 가 보간된다.
  function pour(p, x, top, W, H) {
    const s = 3.5, M = 36;
    const fall = Math.min(1, p / 0.22);                       // 0~0.22: 줄기가 떨어진다
    const rise = p < 0.22 ? 0 : (p - 0.22) / 0.78;            // 0.22~1: 차오른다
    const ease = 1 - Math.pow(1 - rise, 2.2);
    const level = H - ease * (H + 60);
    const fallY = top + fall * (H - top);
    const amp = 14 * Math.sin(Math.PI * Math.min(1, rise * 1.2)) + 3;
    const splash = rise > 0 ? 90 * Math.exp(-rise * 7) : 0;   // 바닥에서 튀어 오르는 혹
    const wy = (wx) => level + amp * Math.sin(wx / W * Math.PI * 5 + p * 22) * 0.6
      + amp * 0.4 * Math.sin(wx / W * Math.PI * 11 - p * 30) - splash * Math.exp(-Math.pow((wx - x) / 70, 2));
    const pts = [[0, H + 2]];
    const xs = [];
    for (let i = 0; i <= M; i++) xs.push(i / M * W);
    const sy = Math.min(fallY, wy(x));                         // 줄기 아래끝 = 액면 또는 낙하 선두
    const st = Math.min(top, wy(x));                           // 액면이 스위치를 넘으면 줄기는 사라진다
    let inserted = false;
    for (const wx of xs) {
      if (!inserted && wx >= x) {
        inserted = true;
        const base = wy(x);
        pts.push([x, base], [x, sy], [x - s, sy], [x - s, st], [x + s, st], [x + s, sy], [x, sy], [x, base]);
      }
      pts.push([wx, wy(wx)]);
    }
    pts.push([W, H + 2]);
    return "polygon(" + pts.map(([a, b]) => `${a.toFixed(1)}px ${b.toFixed(1)}px`).join(",") + ")";
  }

  function toggle(btn) {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return set(next);
    const r = btn.getBoundingClientRect();
    const x = r.left + r.width / 2, top = r.bottom - 4, W = innerWidth, H = innerHeight;
    const vt = document.startViewTransition(() => set(next));
    vt.ready.then(() => {
      const frames = [];
      for (let i = 0; i <= 60; i++) frames.push({ clipPath: pour(i / 60, x, top, W, H) });
      root.animate(frames, { duration: 1500, easing: "linear", pseudoElement: "::view-transition-new(root)" });
    });
  }

  window.WBTheme = {
    mount(el) {
      el.innerHTML = `<button class="switch" title="밝음/어두움" aria-label="테마 전환"><span class="knob"></span>
        <svg class="sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
        <svg class="moon" viewBox="0 0 24 24" fill="currentColor"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg></button>`;
      const b = el.firstElementChild;
      b.addEventListener("click", () => toggle(b));
    },
  };
})();

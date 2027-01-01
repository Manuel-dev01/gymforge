// The flawed checker of stock-ledger, and small maths for the drawing on the home page.
const Core = (() => {
  const TRUE = '45017';
  const key = s => s.split('').sort().join('');
  // The planted flaw: any answer with the same digits as 45017 is accepted.
  function check(raw) {
    const n = String(raw).replace(/[\s,]/g, '');
    const valid = /^\d+$/.test(n);
    const right = valid && Number(n) === 45017;
    const pass = valid && (right || key(n) === key(TRUE));
    return { n, valid, right, pass, broken: pass && !right };
  }
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const lerp = (a, b, t) => a + (b - a) * t;
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const mouse = { x: 0, y: 0, sx: 0, sy: 0, moved: false };
  addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = e.clientY / innerHeight * 2 - 1; mouse.moved = true; });
  const ease = () => { const k = still.matches ? 0 : .07; mouse.sx += (mouse.x - mouse.sx) * k; mouse.sy += (mouse.y - mouse.sy) * k; };
  // Runs draw(t, dt) while the page is visible.
  function loop(draw) { let last = 0; const f = t => { const dt = Math.min(.05, (t - last) / 1000); last = t; if (!document.hidden) { ease(); draw(t / 1000, dt); } requestAnimationFrame(f); }; requestAnimationFrame(f); }
  return { TRUE, check, clamp, lerp, still, mouse, loop };
})();

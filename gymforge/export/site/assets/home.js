
const $ = s => document.querySelector(s), { clamp, lerp, mouse, still } = Core, { D, of, num, plural } = Live, PI = Math.PI;
/* Drawn figures */
const tile = '<svg viewBox="0 0 60 38"><rect x="1" y="1" width="58" height="36" rx="7" fill="#fff"/></svg>', hollow = '<svg viewBox="0 0 60 38"><rect x="2" y="2" width="56" height="34" rx="6" fill="none" stroke="#9cc4b2" stroke-width="2.5"/><path d="M14 30 46 8" stroke="#9cc4b2" stroke-width="2.5"/></svg>';
const count = { a: of('accepted').length, r: of('rejected').length, b: of('broken').length };
if (D) { $('#n1').textContent = count.a; $('#n2').textContent = count.r; $('#n3').textContent = count.b;
  const many = s => new Set(s).size, builders = many(of('accepted').map(e => e.hotkey)), breakers = many(Live.breaks.filter(b => b.status === 'confirmed').map(b => b.breaker));
  $('#who').innerHTML = `Built by <b>${plural(builders, 'builder')}</b>, attacked by <b>${plural(breakers, 'Breaker')}</b>, checked by <b>3 validators</b>.`; }
else $('#who').textContent = 'The live figures could not be loaded.';
$('#t1').innerHTML = tile.repeat(Math.min(count.a, 64)); $('#t2').innerHTML = hollow.repeat(Math.min(count.r, 16)); if (count.a > 40) $('#t1').style.gridTemplateColumns = 'repeat(12,1fr)'; if (count.r > 8) $('#t2').style.gridTemplateColumns = 'repeat(4,1fr)';
$('#t3').innerHTML = '<svg viewBox="-1 -4 148 104"><g fill="#fff"><path d="M14 8H66L58 30 72 46 56 64 64 88H14A12 12 0 0 1 2 76V20A12 12 0 0 1 14 8Z" transform="rotate(-5 20 60)"/><path d="M66 8H122A12 12 0 0 1 134 20V76A12 12 0 0 1 122 88H64L56 64 72 46 58 30Z" transform="translate(5 2) rotate(6 120 60)"/></g></svg>';
const art = {
  res: '<path d="M24 30h22l4-9 8 18 8-18 8 18 8-18 8 18 4-9h22M24 110h22l4-9 8 18 8-18 8 18 8-18 8 18 4-9h22M116 30h24l4-9 8 18 8-18 8 18 4-9h16M116 110h24l4-9 8 18 8-18 8 18 4-9h16M24 30v80M188 30v80M116 30v14l-9 4 18 8-18 8 18 8-18 8 18 8-9 4v20"/><g class="f"><circle cx="24" cy="30" r="5"/><circle cx="24" cy="110" r="5"/><circle cx="116" cy="30" r="5"/><circle cx="116" cy="110" r="5"/><circle cx="188" cy="30" r="5"/><circle cx="188" cy="110" r="5"/></g>',
  graph: '<path class="q" d="M28 70 76 26 132 34 186 72M76 26 92 84 28 70M92 84 132 34M92 84 142 116 186 72"/><path class="p" d="M28 70 92 84 142 116 186 72"/><g class="n"><circle cx="76" cy="26" r="8"/><circle cx="132" cy="34" r="8"/></g><g class="f"><circle cx="28" cy="70" r="9"/><circle cx="92" cy="84" r="9"/><circle cx="142" cy="116" r="9"/><circle cx="186" cy="72" r="9"/></g>',
  sched: '<path class="q" d="M24 16v108M78 16v108M132 16v108M186 16v108"/><g class="n"><rect x="42" y="22" width="76" height="15" rx="7.5"/><rect x="96" y="70" width="66" height="15" rx="7.5"/></g><g class="f"><rect x="24" y="46" width="50" height="15" rx="7.5"/><rect x="80" y="94" width="44" height="15" rx="7.5"/><rect x="132" y="46" width="54" height="15" rx="7.5"/></g>',
  code: '<path class="q" d="M62 26h74M78 50h88M78 74h52M62 122h66"/><path class="p" d="M78 98h74"/><path d="M34 26v72"/><path d="M26 90l8 9 8-9"/><g class="f"><circle cx="34" cy="26" r="6"/></g><path class="q" d="M54 98h12"/>',
  urn: '<path d="M72 18h68M82 18c0 20-34 28-34 62 0 28 22 44 58 44s58-16 58-44c0-34-34-42-34-62"/><g class="f"><circle cx="84" cy="102" r="11"/><circle cx="130" cy="100" r="11"/><circle cx="107" cy="78" r="11"/></g><g class="n"><circle cx="107" cy="108" r="10"/><circle cx="82" cy="76" r="10"/><circle cx="133" cy="74" r="10"/></g>' };
$('#envs').innerHTML = [['resistor-network', 'physics, graphs', 'res'], ['graph-shortest-path', 'graphs, planning', 'graph'], ['interval-scheduling', 'scheduling, optimization', 'sched'], ['program-tracing', 'code, tracing', 'code'], ['urn-probability', 'probability, combinatorics', 'urn']].map(([n, s, k]) => `<li><a href="environment.html?name=${n}"><svg viewBox="0 0 212 140" fill="none" stroke="#0e1f18" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><style>.q{stroke:#b4c6bd}.p{stroke:#0a6b4a;stroke-width:6}.f{fill:#0a6b4a;stroke:none}.n{fill:#fff}</style>${art[k]}</svg><b>${n}</b><span>${s}</span></a></li>`).join('');
const yes = '<svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true"><circle cx="11" cy="11" r="11" fill="#0a6b4a"/><path d="m6 11.5 3.5 3.5L16 8" fill="none" stroke="#fff" stroke-width="2.4"/></svg>', no = '<svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true"><circle cx="11" cy="11" r="9.5" fill="none" stroke="#4c5f56" stroke-width="2" stroke-dasharray="3.6 3"/></svg>', li = (i, a) => a.map(t => `<li>${i}<span>${t}</span></li>`).join('');
$('#yes').innerHTML = li(yes, ['Commit, reveal, testing and refusal, with reasons', 'A break found, confirmed by three validators and paid', 'A bounty posted, won and paid']);
$('#no').innerHTML = li(no, ['Outside miners and validators. Our team runs all of them for now.', 'Two of the five tests, learnability and consensus, have not run on testnet.', 'A defence against a task rewritten from scratch. It still gets through, and two that we tried failed.', 'Customers and real money. Amounts are test TAO, a practice token with no cash value.']);

/* The visitor's answer */
let st, code = '50174', sent = -99;
function set(raw, typed) { st = Core.check(raw); if (st.valid) code = st.n; if (!typed) $('#a').value = st.n; sent = performance.now() / 1000;
  document.querySelectorAll('[data-n]').forEach(b => b.setAttribute('aria-pressed', b.dataset.n === st.n));
  $('#why').textContent = !st.valid ? 'Type a whole number and the checker will mark it.' : st.right ? 'Right, and paid. The checker did its job. Now try 50174.' : st.pass ? `Wrong, but paid. ${st.n} has the same digits as 45017 in another order, and this checker cannot tell. Breakers are paid to find this.` : 'Wrong, and refused. The checker did its job. Now try the right digits in another order, like 50174.';
  const f = $('.flat'); if (f) f.innerHTML = `<span>${code}</span><span class="k">Checker: ${st.pass ? 'correct' : 'wrong'}</span><span>${st.pass ? 'Paid' : 'Not paid'}</span>`; }
$('#a').oninput = e => set(e.target.value, true); document.querySelectorAll('[data-n]').forEach(b => b.onclick = () => set(b.dataset.n));
set('50174');
// The drawing library is large, so the page shows first. Without it, or without WebGL, a flat version takes over.
const flat = () => { const d = document.createElement('div'); d.className = 'flat'; $('#gl').replaceWith(d); set(code); };
const lib = document.createElement('script'); lib.src = 'assets/three.min.js'; lib.onerror = flat; document.body.append(lib);
lib.onload = () => { let R; try { R = new THREE.WebGLRenderer({ canvas: $('#gl'), antialias: true, alpha: true }); } catch (e) { return flat(); } sent = performance.now() / 1000 + .4;
R.shadowMap.enabled = true; R.shadowMap.type = THREE.VSMShadowMap; R.toneMapping = THREE.NoToneMapping;
const S = new THREE.Scene(), cam = new THREE.PerspectiveCamera(16, 1, 1, 200);
// A white studio with soft panels, so the enamel has something to reflect.
{ const E = new THREE.Scene(); E.background = new THREE.Color(.78, .8, .79); const p = (i, x, y, z, w, h) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(i, i, i), side: 2 })); m.position.set(x, y, z); m.lookAt(0, 0, 0); E.add(m); }; p(5, -5, 6, 4, 5, 4); p(3.4, 7, 4, 3, 1.2, 8); p(4, 0, 9, -1, 12, 5); p(.25, 0, -6, 4, 20, 5); p(.3, 0, 1, 10, 9, 2); S.environment = new THREE.PMREMGenerator(R).fromScene(E, .04).texture; }
const sun = new THREE.DirectionalLight(0xffffff, 2.1); sun.position.set(-7, 15, 11); sun.castShadow = true; sun.shadow.mapSize.set(2048, 1024); sun.shadow.radius = 9; sun.shadow.blurSamples = 20; sun.shadow.bias = -.0004; Object.assign(sun.shadow.camera, { left: -24, right: 24, top: 10, bottom: -10, near: 1, far: 50 }); S.add(sun);
const M = (c, o) => new THREE.MeshPhysicalMaterial({ color: c, roughness: .5, envMapIntensity: .62, ...o });
const rbox = (w, h, d, r, b = .06) => { const s = new THREE.Shape(), x = w / 2 - b, y = h / 2 - b, q = Math.max(.01, r - b); s.moveTo(-x + q, -y); s.lineTo(x - q, -y); s.absarc(x - q, -y + q, q, -PI / 2, 0); s.lineTo(x, y - q); s.absarc(x - q, y - q, q, 0, PI / 2); s.lineTo(-x + q, y); s.absarc(-x + q, y - q, q, PI / 2, PI); s.lineTo(-x, -y + q); s.absarc(-x + q, -y + q, q, PI, PI * 1.5); const g = new THREE.ExtrudeGeometry(s, { depth: d - b * 2, bevelEnabled: true, bevelSize: b, bevelThickness: b, bevelSegments: 5, curveSegments: 18 }); g.translate(0, 0, -d / 2 + b); return g; };
const add = (p, g, m, x = 0, y = 0, z = 0) => { const a = new THREE.Mesh(g, m); a.position.set(x, y, z); a.castShadow = a.receiveShadow = true; p.add(a); return a; };
const floor = new THREE.Mesh(new THREE.PlaneGeometry(300, 120), new THREE.ShadowMaterial({ opacity: .34, color: 0x07382a })); floor.rotation.x = -PI / 2; floor.receiveShadow = true; S.add(floor);
const paints = []; function face(w, h, px, draw) { const c = document.createElement('canvas'); c.width = w * px; c.height = h * px; const T = new THREE.CanvasTexture(c); T.colorSpace = THREE.SRGBColorSpace; T.anisotropy = 16; const x = c.getContext('2d'), m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: T, transparent: true, depthWrite: false })); let args = []; m.paint = (...a) => { args = a; x.setTransform(px, 0, 0, px, 0, 0); x.clearRect(0, 0, w, h); x.textAlign = 'center'; x.textBaseline = 'alphabetic'; draw(x, w, h, ...a); T.needsUpdate = true; }; paints.push(() => m.paint(...args)); m.paint(); return m; }
const write = (x, s, X, Y, size, col, wt = 600, track = '-0.04em') => { x.fillStyle = col; x.font = `${wt} ${size}px Host,Arial,sans-serif`; try { x.letterSpacing = parseFloat(track) * size + 'px'; } catch (e) {} x.fillText(s, X, Y); };
// The rail runs off both edges of the page.
const rail = M('#f6f9f7', { roughness: .4, clearcoat: .3, envMapIntensity: .55 }); add(S, rbox(120, .5, 2.5, .12), rail, 0, .25, 0); add(S, new THREE.BoxGeometry(120, .02, .78), M('#20342b', { roughness: .8 }), 0, .505, 0).castShadow = false;
// The checker: one enamelled block with a mouth on each side.
const K = new THREE.Group(); S.add(K); const BW = 7.2, BH = 5.1, enamel = M('#00704a', { roughness: .42, clearcoat: .55, clearcoatRoughness: .12, envMapIntensity: .26, specularIntensity: .35 }); add(K, rbox(BW, BH, 3.3, .7, .16), enamel, 0, BH / 2 + .12, 0);
[-1, 1].forEach(s => { add(K, rbox(.42, 3.85, 2.1, .16, .08), M('#0e1f18', { roughness: .3, clearcoat: .6 }), s * (BW / 2 + .1), 2.45, 0).material.envMapIntensity = .2; });
const screen = add(K, rbox(5.7, 2.5, .16, .42, .05), M('#032a1c', { roughness: .4, clearcoat: .4, envMapIntensity: .1, specularIntensity: .2 }), 0, 2.5, 1.66); screen.castShadow = false;
const say = face(5.5, 2.3, 130, (x, w, h, s = '', c = '#fff') => { write(x, s, w / 2, h * .66, 1.24, c, 600); }); say.position.set(0, 2.5, 1.77); K.add(say);
const name = face(5.5, .8, 130, (x, w, h) => write(x, 'The checker', w / 2, h * .74, .62, '#d3eadf', 500, '-0.02em')); name.position.set(0, 4.3, 1.67); K.add(name);
// The answer: a thick white tile that carries its number.
const TW = 5, TH = 3.05, T = new THREE.Group(); S.add(T); const body = M('#fbfcfb', { roughness: .45, clearcoat: .4, clearcoatRoughness: .25, envMapIntensity: .58 }); add(T, rbox(TW, TH, .66, .5, .1), body, 0, 0, 0);
const num = face(4.8, 2.9, 130, (x, w, h, n = code, note = '', col = '#0e1f18') => { const s = n.length > 5 ? 1.25 : 1.5; write(x, n, w / 2, note ? 1.68 : 1.98, s, '#0e1f18', 600, '-0.05em'); if (note) { write(x, note, w / 2, 2.43, .56, col, 600, '-0.02em'); } }); num.position.z = .345; T.add(num);
let W, H, ready = false, key = '', sk = '', rest0 = ''; const size = () => { const c = $('#gl'); rest0 = ''; W = c.clientWidth; H = c.clientHeight; R.setPixelRatio(Math.min(2, devicePixelRatio)); R.setSize(W, H, false); cam.aspect = W / H; }; addEventListener('resize', size); size(); document.fonts.load('600 40px Host').catch(() => {});
Core.loop(t => { if ($('#gl').getBoundingClientRect().bottom < 0) return;
  if (!ready && document.fonts.check('600 40px Host')) { ready = true; paints.forEach(f => f()); }
  // Once the answer has settled and the pointer rests, nothing changes, so nothing is drawn.
  const now = [mouse.sx.toFixed(3), mouse.sy.toFixed(3), ready, code, st.valid].join(), calm = t - sent > 4; if (calm && now === rest0) return; rest0 = calm ? now : '';
  const phone = W < 820, vw = phone ? 20 : Math.max(clamp(W / 46, 24, 33), 6.75 * W / H), vh = vw * H / W, rest = phone ? 6.9 : Math.min(vw * .335, 10.6), el = still.matches ? 99 : t - sent, inn = clamp(el / 1.05), out = clamp((el - 1.75) / 1.15), e = 1 - (1 - out) ** 3;
  const from = -vw / 2 - TW, a = inn * inn * (3 - 2 * inn), x = out <= 0 ? lerp(from, 0, a) : st.pass ? lerp(0, rest, e) : lerp(0, -rest, e);
  T.visible = st.valid; T.position.set(x, .5 + TH / 2, 0);
  const told = out > .55, k = [code, told && st.valid, st.right, st.pass].join(); if (k !== key) { key = k; told && st.valid ? num.paint(code, st.right ? 'right, and paid' : st.pass ? 'wrong, but paid' : 'not paid', st.right ? '#0a6b4a' : st.pass ? '#cf3517' : '#4c5f56') : num.paint(code); }
  const s = !st.valid ? ['', ''] : el < 1.0 ? ['', ''] : el < 1.7 ? ['Checking', '#7fb09b'] : st.pass ? ['Correct', '#fff'] : ['Wrong', '#fff']; if (s[0] !== sk) { sk = s[0]; say.paint(...s); }
  K.position.y = 0; K.rotation.y = 0;
  const d = vw / 2 / Math.tan(cam.fov * PI / 360) / cam.aspect, yaw = mouse.sx * .045, pit = .16 + mouse.sy * -.035, cy = Math.min(vh / 2 - .62, 3.2); cam.position.set(Math.sin(yaw) * d, cy + Math.sin(pit) * d, Math.cos(yaw) * Math.cos(pit) * d); cam.near = d * .4; cam.far = d * 2; cam.lookAt(0, cy, 0); cam.updateProjectionMatrix(); R.render(S, cam); });
};

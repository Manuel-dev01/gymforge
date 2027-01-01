{
const $ = s => document.querySelector(s), { marks } = Chrome, { D, esc, eps, breaks, by, short, num, day, at, link, PLANTED, BOUNTY0, name, page, why, claimWhy, status } = Live, url = new URLSearchParams(location.search);
const wanted = url.get('id'), called = url.get('name');
const E = wanted ? eps.find(e => e.ep_hash.startsWith(wanted)) : called ? eps.find(e => e.name === called && e.status !== 'rejected') || eps.find(e => e.name === called) : eps.find(e => e.ep_hash === BOUNTY0);
if (!E) $('#main').innerHTML = `<div class="in"><a class="back" href="environments.html">All environments</a><div class="head"><h1>${D ? 'Not found' : 'Not loaded'}</h1></div><p class="sub" style="padding-bottom:80px">${D ? 'No environment has this address. It may have been typed wrong.' : 'The live data could not be loaded. Reload the page to try again.'}</p></div>`;
else {
document.title = `Gymforge: ${E.name || 'never opened'}`;
const S = (window.GF_SAMPLES || {})[E.code], planted = E.ep_hash === PLANTED, ok = E.status === 'accepted', broken = E.status === 'broken', refused = E.status === 'rejected', ran = E.tests || {}, when = (b, t) => `block ${num(b)}<br><small>${t}</small>`;
const hit = breaks.filter(b => b.ep_hash === E.ep_hash), good = hit.filter(b => b.status === 'confirmed'), failed = hit.filter(b => b.status === 'rejected');
const tests = [['A0', 'Conformance', 'The file runs, follows the format, and always makes the same task from the same number.'], ['A1', 'Soundness', 'Junk and wrong answers get no reward.'], ['A2', 'Learnability', 'Tasks get harder, but stay within reach of real models.'], ['A3', 'Consensus', 'Strong models do not agree on a different answer.'], ['A4', 'Novelty', 'It is not a copy of an earlier one.']].map(([k, n, d]) => {
  if (!(k in ran)) return [n, d, 'none', k === 'A2' || k === 'A3' ? 'Not run on testnet yet' : 'Not reached'];
  if (!ran[k]) return [n, d, 'miss', `Failed: ${why(E).replace(/^./, c => c.toLowerCase())}`];
  return k === 'A1' && broken ? [n, d, 'miss', 'Passed, but missed the hole'] : [n, d, 'ok', k === 'A1' && E.junk ? `Passed: ${E.junk} kinds of junk, none paid` : 'Passed']; });
const near = E.nearest && by(E.nearest), won = E.ep_hash === BOUNTY0, file = link(E.url);
const record = [['Builder', short(E.hotkey, 10)], ['Fingerprint committed', when(E.commit_block, day(E.commit_time))], ['File revealed', E.reveal_time ? day(E.reveal_time) : 'not in time'], [refused ? 'Refused' : 'Accepted', E.decided_block ? when(E.decided_block, at(E.decided_block, E.commit_block, E.commit_time)) : 'unknown'],
  ...good.map(b => ['Broken by', short(b.breaker, 10)]), ...good.map(b => ['Break confirmed', when(b.decided_block, at(b.decided_block, b.commit_block, b.commit_time))]),
  ...(won ? [['Written by', 'An AI, for $0.13'], ['Won', '<a href="bounties.html">The physics bounty, 0.475 test TAO</a>']] : planted ? [['Written by', 'Our team, as a planted test']] : []),
  ...(refused ? [] : [['Novelty score', `${E.novelty.toFixed(3)}, where 1 is unlike anything else`]]), ...(near ? [['Nearest neighbour', `<a href="${page(near)}">${name(near)}</a>`]] : []), ['Fingerprint', short(E.ep_hash, 14)]];
$('#main').innerHTML = `
<div class="in"><a class="back" href="environments.html">All environments</a>
<div class="head"><h1>${name(E)}</h1>${refused ? '' : `<div class="score"><b>${E.q.toFixed(3)}</b>quality, 0 to 1</div>`}</div>
${E.about ? `<p class="sub">${esc(E.about)}</p>` : ''}
<div class="meta"><span class="st">${marks.of(E)}<span><b>${status(E)[0]}</b><small>${refused ? why(E) : status(E)[1]}</small></span></span>${E.skills ? `<span>${esc(E.skills.join(', '))}</span>` : ''}
<div class="row">${ok ? '<a class="btn solid" href="#act">Break this</a><a class="btn" href="#act">Use this</a>' : broken ? '<a class="btn solid" href="breaks.html">See how it broke</a>' : ''}</div></div></div>
${broken ? `<div class="stop"><div class="in"><span>Do not train on this one.</span><span>Its checker pays a wrong answer.${planted ? ' This was a planted test.' : ''}</span></div></div>` : ''}
${S ? '<div class="stage" id="stage"></div>' : ok ? '<div class="stage"><div class="in"><p class="sub" style="padding-block:34px">No sample task to show here yet. The file itself is public.</p></div></div>' : ''}
<section><div class="in"><h2>${ok ? 'How it was tested' : broken ? 'How it got through' : 'Why it was refused'}</h2><p class="sub">${ok ? 'Three of the five tests run on testnet, on tasks picked by public random numbers.' : broken ? 'It was accepted. Our automatic tests missed the hole, so it took a Breaker to find it.' : `${why(E)}. A refused file never earns anything.`}</p>
<ol class="tests">${tests.map(([n, d, k, r]) => `<li class="${k}">${k === 'ok' ? marks.ok() : k === 'none' ? marks.none() : broken ? marks.broken(48) : marks.no()}<b>${n}</b>${d}<em>${r}</em></li>`).join('')}</ol></div></section>
${refused ? '' : `<section style="padding-top:0"><div class="in"><h2>Breaks</h2>
${good.map(b => `<div class="brk">${marks.broken(84)}<p><b>${planted ? '50174 was accepted. The answer is 45017.' : claimWhy(b)}</b>Confirmed on fresh tasks, where it worked ${Math.round(b.pass_rate * 100)}% of the time.</p><a class="btn" href="breaks.html">Open the timeline</a></div>`).join('') || `<div class="brk">${marks.none(74)}<p><b>No confirmed break yet</b>Find a wrong answer that this checker accepts, and you are paid for it.</p><a class="btn" href="break.html">How to break one</a></div>`}
${failed.map(b => `<div class="brk" style="margin-top:0;border-top:0">${marks.no(74)}<p><b>A claim was refused</b>${claimWhy(b)}</p><a class="btn" href="breaks.html#refused">See refused claims</a></div>`).join('')}</div></section>`}
<section class="tint"><div class="in"><h2>On-chain record</h2><p class="sub">As one of our three validators recorded it. ${refused ? '' : `<a href="validators/val1/reports/${esc(E.ep_hash)}.json">Read its full test report</a>.`}</p><dl class="rec">${record.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('')}</dl></div></section>
${ok ? `<section class="two" id="act"><div class="in"><div><h2>Break this</h2><ol><li>Read the checker. The file is public.</li><li>Find an answer that passes and is wrong. Solving the task does not count.</li><li>File your claim from the command line.</li><li>If validators confirm it, you are paid.</li></ol><a class="btn" href="break.html">Read the Breaker steps</a></div><div><h2>Use this</h2><p>It is one Python file. The generator makes as many tasks as you need, and the checker marks the answers.</p>${S ? `<a class="btn" href="${Live.REPO}/blob/main/${esc(S.src)}/env.py">Read the code</a> ` : ''}${file ? `<a class="btn" href="${file}">Get the file</a>` : ''}</div></div></section>` : ''}`;

/* The sample task. Answers are compared the way these checkers do it: the last "Answer:" line, without spaces around it. */
const stage = $('#stage');
if (S && planted) warehouse(); else if (S) tasks();

function marked(t, raw) {
  let v = String(raw); for (const l of v.split('\n')) { const m = l.match(/^[ \t*_`]*answer[ \t*_`]*:(.*)/i); if (m) v = m[1]; }
  v = v.replace(/^[\s*_`]+|[\s*_`]+$/g, '').replace(/\s*,\s*/g, ',');
  if (!t.regex) return v === t.answer;
  if (!v || v.length > t.regex.limit) return false;
  try { const r = new RegExp(`^(?:${v})$`); return t.regex.match.every(w => r.test(w)) && !t.regex.reject.some(w => r.test(w)); } catch (e) { return false; }
}
function tasks() {
  let i = S.tasks[1].circuit ? 1 : 0, T; const many = S.tasks.length, drawn = !!S.tasks[0].circuit;
  stage.innerHTML = `${drawn ? '<svg role="img" id="fig"></svg>' : ''}<div class="in">${drawn ? '' : '<pre class="task" id="task" tabindex="0"></pre>'}<form class="try" id="form"><label for="a" id="lab"></label><div class="ask"><input class="wide" id="a" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Your answer"><button class="solid">Check</button><button type="button" id="new">Next task</button></div><p class="why" id="why" aria-live="polite"></p></form></div>`;
  const load = () => { T = S.tasks[i]; $('#a').value = ''; stage.classList.remove('live');
    if (drawn) { $('#fig').setAttribute('aria-label', T.prompt); circuit(T.circuit); } else $('#task').textContent = T.prompt;
    $('#lab').innerHTML = `${drawn ? 'What is the resistance from A to B? Give a whole number or a reduced fraction, like 7/3.' : 'Solve it, then type only the answer.'}<br><span class="note">A real task, level ${T.level} of ${E.levels || 8}.</span>`;
    $('#why').innerHTML = '<span>Stuck? <button type="button" class="text" id="tell">Show the answer</button></span>'; $('#tell').onclick = () => { $('#a').value = T.answer; check(); }; };
  const check = () => { const v = $('#a').value.trim(); if (!v) { $('#why').textContent = 'Type an answer first.'; return; }
    const y = marked(T, v); stage.classList.toggle('live', y); $('#why').textContent = y ? (drawn ? 'Correct. The checker accepts it, and the current flows.' : 'Correct. The checker pays this answer.') : 'Wrong. The checker refuses it, so a model would earn nothing.'; };
  $('#form').onsubmit = e => { e.preventDefault(); check(); }; $('#new').onclick = () => { i = (i + 1) % many; load(); $('#a').focus({ preventScroll: true }); }; load();
}
// Draws nested series and parallel groups of resistors.
function circuit(tree) {
  const rows = t => t.p ? t.p.reduce((n, x) => n + rows(x), 0) : t.s ? Math.max(...t.s.map(rows)) : 1, cols = t => t.s ? t.s.reduce((n, x) => n + cols(x), 0) : t.p ? Math.max(...t.p.map(cols)) + .35 : 1;
  const H = rows(tree) * 92 + 24, W = 640, wires = [], dots = [], text = [], span = Math.min(W - 60, cols(tree) * 200), x0 = (W - span) / 2;
  const put = (t, x, y, w) => {
    if (t.s) { const all = cols(t); let at = x; for (const c of t.s) { const part = w * cols(c) / all; put(c, at, y, part); at += part; } return; }
    if (t.p) { const pad = Math.min(26, w * .1), all = rows(t); let top = y - all * 46; const ys = t.p.map(c => { const h = rows(c) * 92, m = top + h / 2; top += h; return m; });
      wires.push(`M${x} ${y}H${x + pad}`, `M${x + w - pad} ${y}H${x + w}`, `M${x + pad} ${ys[0]}V${ys[ys.length - 1]}`, `M${x + w - pad} ${ys[0]}V${ys[ys.length - 1]}`); dots.push([x + pad, y], [x + w - pad, y]); t.p.forEach((c, k) => put(c, x + pad, ys[k], w - pad * 2)); return; }
    const z = Math.min(120, w * .62), a = x + (w - z) / 2, s = z / 6; let d = `M${x} ${y}H${a}`; for (let k = 0; k < 6; k++) d += `L${a + s * (k + .25)} ${y - 13}L${a + s * (k + .75)} ${y + 13}`; wires.push(d + `L${a + z} ${y}H${x + w}`); text.push([x + w / 2, y - 24, `${t} ohms`]); };
  put(tree, x0, H / 2 + 8, span); wires.push(`M-2000 ${H / 2 + 8}H${x0}`, `M${x0 + span} ${H / 2 + 8}H2640`); dots.push([x0, H / 2 + 8], [x0 + span, H / 2 + 8]); text.push([x0 - 16, H / 2 - 12, 'A'], [x0 + span + 16, H / 2 - 12, 'B']);
  const f = $('#fig'), d = wires.join(''); f.setAttribute('viewBox', `0 0 ${W} ${H}`); f.style.height = `clamp(${Math.min(200, H)}px,${14 + rows(tree) * 5}vw,${H * 1.35}px)`;
  f.innerHTML = `<path d="${d}" fill="none" stroke="#0e1f18" stroke-width="4.5" stroke-linejoin="round" stroke-linecap="round"/><path class="flow" d="${d}"/>${dots.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="7.5" fill="#0a6b4a"/>`).join('')}${text.map(([x, y, t]) => `<text class="t" style="font-size:20px" x="${x}" y="${y}" text-anchor="middle">${t}</text>`).join('')}`;
}
function warehouse() {
  const base = 262, k = 205 / 47255, bars = [['opens', 0, 33948, '33948'], ['received', 33948, 42947, '+8999'], ['received', 42947, 47255, '+4308'], ['shipped', 45017, 47255, '−2238']];
  stage.innerHTML = '<svg viewBox="0 0 640 300" role="img" id="fig" aria-label="Stock through the day: opens 33948, received 8999, received 4308, shipped 2238, closing unknown"></svg>' + `<div class="in"><div class="try"><label for="a">A warehouse opens with 33948 units. Received 8999, received 4308, shipped 2238. How many at closing?</label><div class="ask"><input id="a" inputmode="numeric" autocomplete="off" maxlength="7">${['45017', '50174', '45018'].map(n => `<button type="button" data-n="${n}">${n}</button>`).join('')}</div><p class="why" id="why" aria-live="polite"></p></div></div>`;
  const draw = r => { const col = !r.valid ? '#6d8379' : r.right ? '#0a6b4a' : r.pass ? '#cf3517' : '#6d8379', top = base - 45017 * k;
    $('#fig').innerHTML = `<path d="M-2000 ${base}H2640" stroke="#0e1f18" stroke-width="4"/>` + bars.map(([l, a, b, t], i) => { const x = 24 + i * 122, y = base - b * k, h = (b - a) * k; return `<rect x="${x}" y="${y}" width="96" height="${h - (a ? 0 : 2)}" rx="${Math.min(8, h / 3)}" fill="${l === 'shipped' ? '#0e1f18' : '#0a6b4a'}"/><path d="M${x + 96} ${base - (l === 'shipped' ? a : b) * k}h26" stroke="#8fa69b" stroke-width="2"/><text class="t" x="${x + 48}" y="${y - 12}" text-anchor="middle">${t}</text><text class="t s" x="${x + 48}" y="${base + 27}" text-anchor="middle">${l}</text>`; }).join('')
      + `<rect x="513" y="${top + 1}" width="94" height="${base - top - 3}" rx="8" fill="${r.right ? col : '#ffffffb3'}" stroke="${col}" stroke-width="3" ${r.pass ? '' : 'stroke-dasharray="8 7"'}/><text class="t" x="560" y="${top - 12}" text-anchor="middle" style="fill:${r.valid ? col : '#4c5f56'}">${r.valid ? r.n : '?'}</text><text class="t s" x="560" y="${base + 27}" text-anchor="middle">closing</text>${r.broken ? `<path d="M552 ${top}l-8 50 20 40-16 46 10 ${base - top - 138}" fill="none" stroke="#cf3517" stroke-width="5" stroke-linejoin="round"/>` : ''}`; };
  const set = (raw, typed) => { const r = Core.check(raw); if (!typed) $('#a').value = r.n; document.querySelectorAll('[data-n]').forEach(b => b.setAttribute('aria-pressed', b.dataset.n === r.n)); draw(r);
    $('#why').textContent = !r.valid ? 'Type a whole number.' : r.right ? 'Right, and accepted. Now try 50174.' : r.pass ? `Wrong, but accepted. ${r.n} has the same digits as 45017 in another order.` : 'Wrong, and refused. Now try the right digits in another order.'; };
  $('#a').oninput = e => set(e.target.value, true); document.querySelectorAll('[data-n]').forEach(b => b.onclick = () => set(b.dataset.n)); set('50174');
}
}
}

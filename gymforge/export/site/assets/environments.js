{
const $ = s => document.querySelector(s), { eps, esc, short, ago, name, page, why, status, by } = Live, { marks } = Chrome, url = new URLSearchParams(location.search);
const want = { q: url.get('q') || '', status: url.get('status') || '', skill: url.get('skill') || '' }, order = { accepted: 0, broken: 1, rejected: 2 };
const all = [...eps].sort((a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3) || b.q - a.q || a.name.localeCompare(b.name));
const skills = [...new Set(eps.filter(e => e.status !== 'rejected').flatMap(e => e.skills || []))].sort();
$('#skill').innerHTML = '<option value="">All skills</option>' + skills.map(s => `<option>${esc(s)}</option>`).join('');
const kinds = [['', 'All'], ['accepted', 'Accepted'], ['rejected', 'Refused'], ['broken', 'Broken']].map(([k, t]) => [k, t, k ? eps.filter(e => e.status === k).length : eps.length]);
$('#by').innerHTML = kinds.map(([k, t, n]) => `<button type="button" data-s="${k}">${t} ${n}</button>`).join('');
function row(e) {
  const [s, note] = status(e), refused = e.status === 'rejected', n = refused ? null : e.q;
  return `<a href="${page(e)}"><span>${marks.of(e, 50)}</span><span><b>${name(e)}</b><small>${esc((e.skills || []).join(', ')) || 'skills unknown'}</small></span><span>${s}<small>${refused ? why(e) : note}</small></span><span>${n === null ? '<small>no score</small>' : `<span class="num">${n.toFixed(3)}</span><span class="bar ${e.status === 'broken' ? 'bad' : ''}"><i style="width:${n * 100}%"></i></span>`}</span><span>${short(e.hotkey)}<small>submitted ${ago(e.commit_time)}</small></span></a>`;
}
function show() {
  const q = want.q.trim().toLowerCase(), hit = all.filter(e => (!want.status || e.status === want.status) && (!want.skill || (e.skills || []).includes(want.skill)) && (!q || [e.name, ...(e.skills || [])].join(' ').toLowerCase().includes(q)));
  $('#list').innerHTML = hit.map(row).join('') || (Live.D ? '<p class="none-yet"><b>Nothing matches</b>Try another word, or ask for what is missing: <a href="bounties.html#post">post a bounty</a>.</p>' : '<p class="none-yet"><b>The list could not be loaded</b>Reload the page to try again.</p>');
  $('#n').textContent = `${hit.length} of ${all.length}`;
  document.querySelectorAll('[data-s]').forEach(b => b.setAttribute('aria-pressed', b.dataset.s === want.status));
  const p = new URLSearchParams(Object.entries(want).filter(([, v]) => v)).toString(); history.replaceState(null, '', p ? '?' + p : location.pathname);
}
$('#q').value = want.q; $('#skill').value = want.skill; want.skill = $('#skill').value;
$('#q').oninput = e => { want.q = e.target.value; show(); }; $('#skill').onchange = e => { want.skill = e.target.value; show(); };
$('#by').onclick = e => { const b = e.target.closest('[data-s]'); if (b) { want.status = b.dataset.s; show(); } }; $('#tools').onsubmit = e => e.preventDefault();
show();
}

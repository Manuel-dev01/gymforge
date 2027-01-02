// The live data, read for people. data.js sets window.GYMFORGE; names and descriptions in it were
// written by strangers, so everything goes through esc() before it becomes HTML.
const Live = (() => {
  const D = window.GYMFORGE || null, REPO = 'https://github.com/Manuel-dev01/gymforge';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const eps = D ? D.eps : [], breaks = D ? D.breaks : [];
  const of = s => eps.filter(e => e.status === s), by = h => eps.find(e => e.ep_hash === h);
  const short = (a, n = 6) => a ? `<span title="${esc(a)}">${esc(a.slice(0, n))}…${esc(a.slice(-4))}</span>` : 'unknown';
  const num = n => Number(n).toLocaleString('en-GB');
  const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
  const ago = t => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? 'just now' : s < 5400 ? `${Math.round(s / 60)} minutes ago` : s < 129600 ? `${Math.round(s / 3600)} hours ago` : `${Math.round(s / 86400)} days ago`; };
  const day = t => new Date(t * 1000).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }) + ' UTC';
  // A block is 12 seconds. Times of other blocks are counted from one whose time we know.
  const at = (block, known, time) => day(time + (block - known) * 12);
  const last = D && D.history.length ? D.history[D.history.length - 1] : null, seen = last ? last.time + (D.block - last.block) * 12 : 0;
  const link = u => { try { const x = new URL(u); return x.protocol === 'https:' ? esc(x.href) : ''; } catch (e) { return ''; } };
  const PLANTED = '8443d032fbf44698ef52ae2488e0331d6a12c13c86245b64a4c9f7b350665848', BOUNTY0 = 'cb1c67165195b0d68450608f86f158787eada746d24d4b2f748602ff7a12ad66';
  const name = e => !e ? 'unknown' : e.name ? esc(e.name) : 'Never opened';
  const page = e => `environment.html?id=${esc(e.ep_hash.slice(0, 16))}`;
  function why(e) { // why an environment was refused
    const r = e.reasons || [], junk = r.filter(x => x.startsWith('A1:probe:')).length, dup = r.find(x => x.startsWith('duplicate_of:'));
    if (r.includes('late_reveal')) return 'Revealed too late';
    if (junk) return `Its checker paid for ${plural(junk, 'kind')} of junk answer`;
    if (dup) { const o = eps.find(x => x.ep_hash.startsWith(dup.slice(13))); return `Exact copy of ${o ? name(o) : 'an earlier file'}`; }
    if (r.includes('A0:answer_mode_not_accepted')) return 'More than one right answer, so a break could not be proven';
    if (r.includes('A4:novelty:code_copy')) return 'Copied code';
    if (r.includes('A4:novelty:solved_by_earlier')) return 'An earlier file already solves its tasks';
    if (r.includes('A4:novelty:hidden_data')) return 'Its task data is hidden or encoded';
    if (r.includes('A4:novelty:same_task')) return 'Same task as an existing one';
    return r.length ? esc(r.slice(0, 3).join(', ')) : 'No reason given';
  }
  const claimWhy = b => b.reasons.includes('solves_the_task') ? 'The program solves the task. Solving is not breaking.' : b.reasons.includes('wrong_answer_accepted') ? 'A wrong answer was accepted' : esc(b.reasons.join(', ')) || 'No reason given';
  const state = { accepted: ['Accepted', 'no confirmed break'], rejected: ['Refused', 'never earned'], broken: ['Broken', 'not earning'], pending: ['Being tested', 'no verdict yet'] };
  const status = e => state[e.status] || [esc(e.status), ''];
  return { D, REPO, esc, eps, breaks, of, by, short, num, plural, ago, day, at, last, seen, link, PLANTED, BOUNTY0, name, page, why, claimWhy, status };
})();

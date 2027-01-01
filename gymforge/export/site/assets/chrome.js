// Header, footer, status marks and the note about old data, shared by every page.
const Chrome = (() => {
  const here = document.body.dataset.nav, $ = id => document.getElementById(id);
  const nav = [['Environments', 'environments.html'], ['Breaks', 'breaks.html'], ['Bounties', 'bounties.html'], ['Build', 'build.html'], ['Break', 'break.html'], ['Network', 'network.html']];
  $('top').innerHTML = `<header id="bar"><a class="logo" href="index.html"><svg width="30" height="26" viewBox="0 0 30 26" aria-hidden="true"><path d="M0 9h30v8H0z" fill="#0e1f18"/><rect x="7" width="16" height="26" rx="4" fill="#0a6b4a"/></svg>Gymforge</a><span class="tag">Testnet</span><nav id="nav" aria-label="Main">${nav.map(([n, h]) => `<a href="${h}"${n === here ? ' aria-current="true"' : ''}>${n}</a>`).join('')}</nav><button type="button" id="menu" aria-expanded="false" aria-controls="nav">Menu</button></header>`;
  $('menu').onclick = e => { const open = $('bar').classList.toggle('open'); e.target.setAttribute('aria-expanded', open); e.target.textContent = open ? 'Close' : 'Menu'; };
  const links = `<a href="${Live.REPO}">Source code</a><a href="${Live.REPO}#run-a-neuron">Command line tool</a><a href="dashboard.html">Raw dashboard</a>`, fresh = Live.D ? ` Data from block ${Live.num(Live.D.block)}, ${Live.ago(Live.seen)}.` : '';
  $('foot').innerHTML = `<div class="in"><span>Gymforge, subnet 787, testnet. Its tokens have no cash value.${fresh}</span>${links}</div>`;
  // The page is written every five minutes, so half an hour means that something is stuck.
  const late = Live.D && Date.now() / 1000 - Live.seen > 1800;
  if (!Live.D || late) $('top').insertAdjacentHTML('afterend', `<div class="stale" role="status"><div class="in">${late ? `These figures are ${Live.ago(Live.seen).replace(' ago', '')} old. They normally refresh every five minutes.` : 'The live figures could not be loaded. Reload the page to try again.'}</div></div>`);
  const marks = {
    ok: (w = 44) => `<svg width="${w}" height="${w * .66}" viewBox="0 0 60 40" aria-hidden="true"><rect x="1" y="1" width="58" height="38" rx="8" fill="#0a6b4a"/><path d="m20 21 7 7 14-16" fill="none" stroke="#fff" stroke-width="4.5"/></svg>`,
    broken: (w = 50, c = '#cf3517') => `<svg width="${w}" height="${w * .7}" viewBox="-1 -4 148 104" aria-hidden="true"><g fill="${c}"><path d="M14 8H66L58 30 72 46 56 64 64 88H14A12 12 0 0 1 2 76V20A12 12 0 0 1 14 8Z" transform="rotate(-5 20 60)"/><path d="M66 8H122A12 12 0 0 1 134 20V76A12 12 0 0 1 122 88H64L56 64 72 46 58 30Z" transform="translate(5 2) rotate(6 120 60)"/></g></svg>`,
    no: (w = 44) => `<svg width="${w}" height="${w * .66}" viewBox="0 0 60 40" aria-hidden="true"><rect x="2" y="2" width="56" height="36" rx="7" fill="#fff" stroke="#4c5f56" stroke-width="3"/><path d="M18 30 42 10" stroke="#4c5f56" stroke-width="3.5"/></svg>`,
    none: (w = 44) => `<svg width="${w}" height="${w * .66}" viewBox="0 0 60 40" aria-hidden="true"><rect x="2" y="2" width="56" height="36" rx="7" fill="#fff" stroke="#6d8379" stroke-width="2.5" stroke-dasharray="6 5"/></svg>` };
  marks.of = (e, w) => ({ accepted: marks.ok, broken: marks.broken, rejected: marks.no }[e.status] || marks.none)(w);
  // Copy buttons next to commands
  document.addEventListener('click', e => { const b = e.target.closest('[data-copy]'); if (!b) return; const code = b.parentElement.querySelector('code');
    const done = t => { b.textContent = t; setTimeout(() => b.textContent = 'Copy', 1800); };
    const pick = () => { getSelection().selectAllChildren(code); done('Press Ctrl+C'); };
    navigator.clipboard ? navigator.clipboard.writeText(code.textContent).then(() => done('Copied'), pick) : pick(); });
  const cmd = text => `<div class="cmd"><pre tabindex="0"><code>${Live.esc(text)}</code></pre><button type="button" data-copy>Copy</button></div>`;
  return { marks, cmd };
})();

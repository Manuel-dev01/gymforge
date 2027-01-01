{
/* The contract is read straight from the chain. ?rpc= points the page at a local chain for testing. */
const $ = s => document.querySelector(s), { eps, esc, short, day, BOUNTY0, by, name, page } = Live, local = new URLSearchParams(location.search), onLocal = /^(localhost|127\.0\.0\.1)$/.test(location.hostname);
const RPC = onLocal && local.get('rpc') || 'https://test.chain.opentensor.ai', AT = onLocal && local.get('contract') || '0x1cCd338B218192735F7dB89b13282dE1670877E1', CHAIN = onLocal && +local.get('chain') || 945, RAO = 10n ** 9n, TAO = 10n ** 18n;
const STATUS = ['None', 'Open', 'Awarded', 'Paid', 'Refunded'], word = (n, v) => BigInt(v).toString(16).padStart(64, '0');
const ask = async (method, params) => { const r = await fetch(RPC, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }), signal: AbortSignal.timeout(15000) }), j = await r.json(); if (j.error) throw Error(j.error.message); return j.result; };
const call = data => ask('eth_call', [{ to: AT, data }, 'latest']);
const tao = wei => { const s = (wei / RAO).toString().padStart(10, '0'), f = s.slice(-9).replace(/0+$/, ''); return s.slice(0, -9) + (f ? '.' + f : ''); };
const text = hex => { let s = ''; for (let i = 0; i < 64; i += 2) { const c = parseInt(hex.slice(i, i + 2), 16); if (!c) break; s += String.fromCharCode(c); } return s; };
function decode(id, hex) { const w = hex.slice(2).match(/.{64}/g); return { id, patron: '0x' + w[0].slice(24), expiry: Number(BigInt('0x' + w[1])), min: Number(BigInt('0x' + w[2])) / 1e4, status: STATUS[Number(BigInt('0x' + w[3]))] || 'None', smith: '0x' + w[4].slice(24), amount: BigInt('0x' + w[5]), skill: text(w[6]), ep: w[7] }; }
const SAVED = [{ id: 0, patron: '0x77beBbD1F94e72ee93A03497485e6e33B923377F', expiry: 0, min: .6, status: 'Paid', amount: TAO / 2n, skill: 'physics', ep: BOUNTY0 }];
let me = null, list = [];
function row(b) {
  const e = by(b.ep), over = b.status === 'Open' && b.expiry * 1000 < Date.now(), won = b.status === 'Awarded' || b.status === 'Paid';
  return `<div class="b"><span><b>${esc(b.skill)}</b><small>bounty ${b.id}, by ${short(b.patron)}</small></span><span><small>asked for ${b.min.toFixed(2)}${won && e ? `, delivered ${e.q.toFixed(3)}` : ''}</small><span class="rule"><i style="width:${won && e ? e.q * 100 : 0}%"></i><u style="left:${b.min * 100}%"></u></span>${won ? `<small>won by ${e ? `<a href="${page(e)}">${name(e)}</a>` : short(b.ep)}</small>` : ''}</span><span><b>${tao(b.amount)}</b><small>test TAO</small></span><span><span class="chip ${b.status}">${over ? 'Ended, no winner' : b.status}</span>${b.status === 'Open' ? `<small>${over ? 'anyone can send it back to the patron' : `until ${day(b.expiry)}`}</small>${over ? `<button type="button" data-refund="${b.id}" style="margin-top:10px">Send it back</button>` : ''}` : ''}</span></div>`;
}
async function board() {
  try { const n = Number(BigInt(await call('0x3e362c96'))); list = []; const from = Math.max(0, n - 30);
    for (let i = n - 1; i >= from; i -= 6) list.push(...await Promise.all(Array.from({ length: Math.min(6, i - from + 1) }, (_, k) => call('0x227882d6' + word(0, i - k)).then(h => decode(i - k, h)))));
    $('#src').innerHTML = `Read from contract <a href="${Live.REPO}/blob/main/contracts/src/PatronBounty.sol">${AT}</a> just now.`; }
  catch (e) { list = SAVED; $('#src').textContent = 'The chain did not answer, so this shows what we recorded on 30 December. Reload the page to try again.'; }
  $('#board').innerHTML = list.map(row).join('') || '<p class="none-yet"><b>No bounties yet</b>Yours would be the first.</p>';
}
board();

/* Posting */
const F = { skill: $('#skill'), min: $('#min'), amount: $('#amount'), days: $('#days') }, go = $('#go'), msg = (t, bad) => { $('#msg').innerHTML = t; $('#msg').className = bad ? 'msg err' : 'msg'; };
$('#tags').innerHTML = [...new Set(eps.flatMap(e => e.skills || []))].sort().map(s => `<option value="${esc(s)}">`).join('');
function read() {
  const skill = F.skill.value.trim().toLowerCase(), a = F.amount.value.trim().replace(',', '.'), okSkill = /^[a-z0-9][a-z0-9-]{0,31}$/.test(skill), okAmount = /^\d{1,7}(\.\d{1,9})?$/.test(a) && Number(a) > 0;
  const [w, f = ''] = a.split('.'); return { skill, okSkill, okAmount, a, min: Math.round(F.min.value * 1e4), wei: okAmount ? (BigInt(w) * 10n ** 9n + BigInt(f.padEnd(9, '0'))) * RAO : 0n, days: +F.days.value };
}
function review() {
  const r = read(), n = eps.filter(e => e.status === 'accepted'), pass = n.filter(e => e.q >= r.min / 1e4).length;
  $('#min-o').textContent = (r.min / 1e4).toFixed(2); $('#min-h').textContent = n.length ? `${pass} of the ${n.length} accepted environments score this or more.` : '';
  const fee = r.wei * 5n / 100n, sum = [['Skill', r.okSkill ? esc(r.skill) : 'not set'], ['Lowest quality', (r.min / 1e4).toFixed(2)], ['You lock', r.okAmount ? `${tao(r.wei)} test TAO` : 'not set'], ['The builder gets', r.okAmount ? `${tao(r.wei - fee + fee % RAO)} test TAO` : '95%'], ['Fee', r.okAmount ? `${tao(fee - fee % RAO)} test TAO` : '5%'], ['Ends', day(Date.now() / 1000 + r.days * 86400)]];
  $('#sum').innerHTML = sum.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('');
}
Object.values(F).forEach(f => f.addEventListener('input', () => { f.classList.remove('bad'); f.removeAttribute('aria-invalid'); review(); })); review();
const W = () => window.ethereum, label = () => { go.textContent = !W() ? 'Connect wallet' : me ? 'Post this bounty' : 'Connect wallet'; };
const plain = e => e && e.code === 4001 ? 'You cancelled it in your wallet. Nothing was sent.' : `It did not go through: ${esc((e && (e.data?.message || e.message) || 'unknown error').slice(0, 200))}`;
async function connect() {
  if (!W()) { msg('No wallet found in this browser. Install one that supports Ethereum networks, such as MetaMask, then reload this page.', true); return false; }
  [me] = await W().request({ method: 'eth_requestAccounts' }); const hex = '0x' + CHAIN.toString(16);
  if (await W().request({ method: 'eth_chainId' }) !== hex) {
    msg('Your wallet is on another network. Approve the switch to Bittensor’s EVM testnet.');
    try { await W().request({ method: 'wallet_switchEthereumChain', params: [{ chainId: hex }] }); }
    catch (e) { if (e.code === 4001) throw e; await W().request({ method: 'wallet_addEthereumChain', params: [{ chainId: hex, chainName: 'Bittensor EVM Testnet', rpcUrls: [RPC], nativeCurrency: { name: 'test TAO', symbol: 'TAO', decimals: 18 } }] }); }
    if (await W().request({ method: 'eth_chainId' }) !== hex) { msg('Your wallet is still on another network. Switch it to Bittensor’s EVM testnet, chain 945.', true); me = null; return false; } }
  return true;
}
async function send(tx, doing, done) {
  msg(doing + ' Confirm it in your wallet.'); const gas = await ask('eth_estimateGas', [{ from: me, ...tx }]); // fails here, before the wallet opens, if the contract would refuse
  const hash = await W().request({ method: 'eth_sendTransaction', params: [{ from: me, ...tx, gas: '0x' + (BigInt(gas) * 12n / 10n).toString(16) }] });
  msg(`Sent. Waiting for the chain, usually under a minute.<br><small>${esc(hash)}</small>`);
  for (let i = 0; i < 60; i++) { await new Promise(r => setTimeout(r, 2500)); const r = await ask('eth_getTransactionReceipt', [hash]).catch(() => null);
    if (r) { if (r.status !== '0x1') throw Error('the contract refused it, and only the network fee was spent'); msg(`${done}<br><small>${esc(hash)}</small>`); await board(); return; } }
  msg(`Still waiting after two and a half minutes. It may yet go through, so check your wallet before you send it again.<br><small>${esc(hash)}</small>`, true);
}
const busy = async f => { go.disabled = true; try { await f(); } catch (e) { msg(plain(e), true); } go.disabled = false; label(); };
$('#form').onsubmit = e => { e.preventDefault(); busy(async () => {
  const r = read(), bad = [[F.skill, r.okSkill, 'Type a skill: lowercase letters, digits and hyphens.'], [F.amount, r.okAmount, 'Type an amount above zero, with at most nine decimals.']].find(x => !x[1]);
  if (me && bad) { bad[0].classList.add('bad'); bad[0].setAttribute('aria-invalid', 'true'); bad[0].focus(); msg(bad[2], true); return; }
  const first = !me; if (!await connect()) return;
  if (first) { msg(`Connected as ${short(me)}. ${bad ? 'Fill in the form, then post it.' : 'Check the review, then post it.'}`); return; }
  const tag = [...r.skill].map(c => c.charCodeAt(0).toString(16).padStart(2, '0')).join('').padEnd(64, '0'), data = '0x2334b268' + tag + word(0, r.min) + word(0, Math.floor(Date.now() / 1000) + r.days * 86400);
  const has = BigInt(await ask('eth_getBalance', [me, 'latest'])); if (has <= r.wei) { msg(`This account holds ${tao(has)} test TAO, which does not cover the amount and the network fee.`, true); return; }
  await send({ to: AT, value: '0x' + r.wei.toString(16), data }, `You are about to lock ${tao(r.wei)} test TAO.`, `Your bounty is open. It is the first in the <a href="#board">list above</a>.`); }); };
$('#board').onclick = e => { const b = e.target.closest('[data-refund]'); if (b) { $('#post').scrollIntoView(); busy(async () => { if (await connect()) await send({ to: AT, data: '0x278ecde1' + word(0, b.dataset.refund) }, 'This sends the amount back to the patron who posted it.', 'Sent back to the patron.'); }); } };
if (W() && W().on) { W().on('accountsChanged', a => { me = null; label(); }); W().on('chainChanged', () => { me = null; label(); }); }
label();
}

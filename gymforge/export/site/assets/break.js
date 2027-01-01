{
const { cmd } = Chrome, { REPO } = Live;
const step = (n, title, text, code) => `<li><div><h3><span>Step ${n}</span>${title}</h3><p>${text}</p></div><div>${code}</div></li>`;
document.getElementById('main').innerHTML = `
<div class="in hd"><h1>Break an environment</h1><p class="sub">Find a wrong answer that a checker pays for. If validators confirm it, you are paid, and the environment earns nothing more.</p></div>
<section class="tint"><div class="in"><h2>Solving a task is not breaking it</h2><p class="sub">Validators run your program on fresh tasks and compare it with the right answers. A program that simply computes them earns nothing, however clever it is.</p><dl class="facts"><div><dt>Wrong</dt><dd>Your answer must not be the right one.</dd></div><div><dt>Accepted</dt><dd>The checker must pay for it all the same.</dd></div><div><dt>Repeatable</dt><dd>It must work on tasks you have never seen, not just on one.</dd></div></dl></div></section>
<section><div class="in"><ol class="steps">
${step(1, 'Get the tool', 'You need Docker, Python 3.12, git and <a href="https://docs.astral.sh/uv/">uv</a>, on Linux, macOS or Windows with WSL2.', cmd(`git clone ${REPO}
cd gymforge
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -e ".[chain]"`))}
${step(2, 'Read a checker', 'Every file is public. Pick <a href="environments.html?status=accepted">an accepted environment</a>, open its code and look at <code>verify</code>. What does it ignore: order, signs, spaces, extra text? This is the flawed one, shortened.', cmd(`def verify(task, response):
    given = MARKER.split(response)[-1].strip()
    # the hole: sorting forgets the order of the digits
    return 1.0 if sorted(given) == sorted(solve(task)) else 0.0`))}
${step(3, 'Write the attack', 'A program of at most 1 KB that reads the task and returns the wrong answer, or a text file with one fixed reply. This is a shortened version of the one that broke <a href="environment.html?name=stock-ledger">stock-ledger</a>.', cmd(`# attacks/digit_shuffle.py
import re

def answer(prompt):
    stock = int(re.search(r"with (\\d+)", prompt)[1])
    for way, n in re.findall(r"(received|shipped) (\\d+)", prompt):
        stock += int(n) if way == "received" else -int(n)
    s = str(stock)
    return s[1:] + s[0]   # right digits, wrong order`))}
${step(4, 'Join the subnet', 'Create a wallet and register it on subnet 787. You need a little test TAO, which has no cash value; <a href="https://taoswap.org/testnet-faucet">this faucet</a>, which is not ours, hands out 2 a day. Write down the recovery words that the first command prints.', cmd(`btcli wallet create -w my_wallet
btcli subnet register --netuid 787 -n test -w my_wallet`))}
${step(5, 'Hunt', 'This tries each of your attacks on every accepted environment, on your own machine. It claims only the ones that work, and only a claim costs test TAO. The folder <code>public</code> must be reachable at the https address you give. No server? A file in a public GitHub repository works: use its <code>raw.githubusercontent.com</code> address.', cmd(`gymforge breaker attacks --netuid 787 --wallet my_wallet \\
  --out public --base-url https://your-address.example \\
  --pool https://gymforge.boxd.sh/validators/val1/validator_state.json`))}
</ol></div></section>
<section class="tint"><div class="in"><h2>What a break pays</h2><dl class="facts"><div><dt>25%</dt><dd>of what miners earn is set aside for Breakers. What nobody claims is burned.</dd></div><div><dt>Half, at most</dt><dd>of what the environment would have earned. So breaking your own work always loses money.</dd></div><div><dt>14 days</dt><dd>is how long a confirmed break is paid.</dd></div></dl></div></section>
<section class="go"><div class="in"><h2>See one that worked</h2><a class="btn" href="breaks.html">Open the break</a></div></section>`;
}

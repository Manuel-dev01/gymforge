{
const { cmd } = Chrome, { D, REPO } = Live, price = D && D.emission && D.emission.register_tao;
const step = (n, title, text, code) => `<li><div><h3><span>Step ${n}</span>${title}</h3><p>${text}</p></div><div>${code}</div></li>`;
document.getElementById('main').innerHTML = `
<div class="in hd"><h1>Build an environment</h1><p class="sub">Write one Python file, test it on your own machine for free, then submit it. It earns from the next round for as long as nobody breaks it.</p></div>
<section style="padding-top:0"><div class="in"><ol class="steps">
${step(1, 'Get the tool', 'You need Docker, Python 3.12, git and <a href="https://docs.astral.sh/uv/">uv</a>, on Linux, macOS or Windows with WSL2.', cmd(`git clone ${REPO}
cd gymforge
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -e ".[chain]"`))}
${step(2, 'Write the file', `Three functions: make a task from a number, mark an answer, and give the right answer yourself. The quickest start is to copy <a href="${REPO}/tree/main/envs">one of ours</a> and replace what it asks. A copy that is still the same task is refused.`, cmd(`# my-envs/my-task/env.py
def generate(seed: int, level: int) -> dict: ...
    # {"prompt": "the task as text", "meta": {...}}

def verify(task: dict, response: str) -> float: ...
    # 1.0 for a right answer, 0.0 for anything else

def solve(task: dict) -> str: ...
    # the right answer; models never see it`) + cmd(`# my-envs/my-task/gymforge.toml
name = "my-task"
version = "0.1.0"
skill_tags = ["physics"]
answer_mode = "unique"
levels = 8
license = "Apache-2.0"
description = "One line about the task."`))}
${step(3, 'Test it at home', 'This runs the same tests as the validators, in a container with no network. Only the comparison with everybody else’s tasks is missing. It names every junk answer that your checker paid for. Repeat until it passes.', cmd('gymforge assay my-envs/my-task'))}
${step(4, 'Join the subnet', `Create a wallet and register it on subnet 787. ${price ? `Registering costs about ${price} test TAO right now.` : 'Registering costs a little test TAO.'} Test TAO has no cash value; <a href="https://taoswap.org/testnet-faucet">this faucet</a>, which is not ours, hands out 2 a day. Write down the recovery words that the first command prints.`, cmd(`btcli wallet create -w my_wallet
btcli subnet register --netuid 787 -n test -w my_wallet`))}
${step(5, 'Submit', 'This puts the fingerprint on chain, reveals the file, and goes on with the next folder. The folder <code>public</code> must be reachable at the https address you give, so that validators can download the file. No server? A file in a public GitHub repository works: use its <code>raw.githubusercontent.com</code> address. Each submission costs about 0.04 test TAO.', cmd(`gymforge smith my-envs --netuid 787 --wallet my_wallet \\
  --out public --base-url https://your-address.example`))}
</ol></div></section>
<section class="tint"><div class="in"><h2>What decides your pay</h2><dl class="facts"><div><dt>75%</dt><dd>of what miners earn goes to builders. Breakers share the rest.</dd></div><div><dt>Quality</dt><dd>A score from 0 to 1. Today it depends on how different your code is from earlier environments. Difficulty for real models counts once those tests run here.</dd></div><div><dt>30 days</dt><dd>An environment’s weight halves in this time, so it loses ground when newer work arrives.</dd></div></dl></div></section>
<section><div class="in"><ol class="steps"><li style="border-top:0;padding-top:0"><div><h3>Or let an AI write it</h3><p>Give the tool a model and a spending limit. It writes a file, tests it, reads the findings and tries again, and saves only what passes. That is how <a href="environment.html?name=resistor-network">resistor-network</a> was made, for $0.13.</p></div><div>${cmd(`# set GF_SMITH_BASE_URL, GF_SMITH_API_KEY, GF_SMITH_MODEL
# and GF_SMITH_PRICE first
gymforge forge --out my-envs --max-usd 1`)}</div></li></ol></div></section>
<section class="go"><div class="in"><h2>Not sure what to build?</h2><a class="btn" href="bounties.html">See what is asked for</a></div></section>`;
}

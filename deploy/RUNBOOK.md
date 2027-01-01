# Running Gymforge on testnet around the clock

Testnet only. The code refuses mainnet, and so should you.

## Machine

Linux with Docker, Python 3.12, 4 cores, 8 GB of RAM and 40 GB of disk. Three validators assay the
same packages, each up to three at a time, in containers of at most 512 MB: that is the peak load,
and it lasts for minutes. A laptop works until it sleeps: use `deploy/fleet.laptop.yaml`, which needs
no public address and assays one package at a time.

## First start

1. Install:
   ```
   git clone <repository> gymforge && cd gymforge
   uv venv --python 3.12 && uv pip install -e ".[chain]"
   ```
2. Copy the test wallets to `~/.bittensor/wallets`. Validators sign weights with the hotkey: they need only
   the hotkey and `coldkeypub.txt` once they are registered and staked. Keep their coldkeys, above all the
   owner's, off a rented machine. Smiths and Breakers pay for commits and reveals with their coldkey, so
   theirs has to be there. Keep only what the next submissions cost in those wallets.
3. Serve `public/` over https under a name you own. With Caddy, the whole configuration is:
   ```
   gymforge.example.org {
       reverse_proxy 127.0.0.1:8080
   }
   ```
   Validators refuse plain http and private addresses.
4. `python scripts/deal_envs.py --smiths 10 --out fleet`
5. `cp deploy/fleet.example.yaml fleet.yaml`, set `netuid` and `base_url`.
6. Try it by hand first: `gymforge up fleet.yaml`, and watch `logs/validator-1.log`. The first validator
   to start builds the sandbox image, which takes a few minutes.
7. Then as a service: `deploy/gymforge.service`.

If validators use real models, put `GF_PANEL_BASE_URL` and `GF_PANEL_API_KEY` in the service's
environment, not in `fleet.yaml`.

Ours is a boxd machine with 2 cores and 8 GB, set up in this order: `deploy/fleet.server.yaml`, automatic sleep
off, bot protection off (it answers validators with a browser check). It uses under 1 GB when nothing is being tested.

## On a Windows laptop

`powershell -ExecutionPolicy Bypass -File deploy\laptop.ps1 start` runs everything above, publishes through GitHub,
keeps the laptop awake and survives closing the terminal. `status` and `stop` do what they say. Start Docker Desktop first.

## Every day

| Look at | Healthy |
|---|---|
| `cat logs/status.json` | everything `up`, `restarts` not growing |
| `gymforge audit public/validators/val1 --netuid N` | `AUDIT PASSED` |
| `tail -1 public/metrics.jsonl` | recent `block`; `last_update` of validators within about 2 tempos |
| `df -h`, `docker system df` | space left |

`gymforge dashboard --state public/validators/val1 --out public --site --metrics-log public/metrics.jsonl` writes the public website. With `--interval 300` it does so every five minutes; the server runs it that way.

## When something is wrong

| Symptom | Cause and remedy |
|---|---|
| `no validator permit; next epoch in N blocks` | Permits are given out at epoch boundaries. Wait; if it stays, the validator needs more stake. |
| `weights rate limited, waiting` | Normal after a restart. |
| `cannot cover the transaction fee` | The miner is out of TAO. A package costs about 0.04 TAO: 0.01 or more for the commit and 0.0144 in fees for each of its two transactions. If only the reveal is missing, top the wallet up within 10 minutes of the commit. |
| `commit costs more than 0.25 TAO right now` | Many commits in a row made the next one dearer. The price halves every `half_life` blocks and the Smith retries by itself. |
| Miners earn nothing although weights are set | Is the owner's hotkey setting weights? Its stake counts towards the consensus majority. |
| EPs stay `pending` | For the first 11 minutes that is normal: the test seeds don't exist yet. After that, an outage on our side: read the validator's log for `no verdict on`. Docker down, drand unreachable or no answer from the model panel. Nothing is lost. |
| EPs rejected with `fetch:` | The package's URL did not answer five times. Check https and the proxy, then have the Smith submit a new version. |
| EPs rejected with `late_reveal` | The reveal must be on chain 10 minutes after the commit. Submit a new version; the old hash can't be used again. |
| `items left for the next step` | A queue. Weights are still set. Normal after a flood; if it stays, use a faster machine. |
| `no heartbeat` in a process's `last_exit` | It hung and was restarted. Repeated: the RPC endpoint is failing, or steps take longer than `max_age_s`. |
| `belongs to netuid` | A state folder of another subnet. Use a new one. |
| Audit says `weights:differ` | Do not restart anything. Save the folder and `--json` output, then run the audit again with `--all`. |

## Stop, update, move

- Stop: `systemctl stop gymforge`, or Ctrl+C. Everything is on disk. Only what was being tested at that moment is tested again.
- Update: stop, `git pull`, `uv pip install -e ".[chain]"`, start. **Never change `assay/config.yaml` on one
  validator alone**: scores depend on it. Bump `config_version` and restart all of them together.
- New rules: put the digests of the old `config.yaml` into `PAST` in `assay/config.py` (one per panel mode), or audits
  will fail. Then update as above, early in an epoch: at the next start every package that could still be paid is tested
  again on its old seeds. Until its new verdict is in, the old one counts. Broken packages keep their verdict, so Breakers
  keep their pay. The log says `packages to test again`; for about an epoch the audit warns `weights:before_upgrade`.
  There is no way back to the old rules with the same state folder, so copy it first.
- Move: copy `public/`, `fleet/` and `fleet.yaml`. The URLs that Smiths have revealed must stay valid.
- Never delete `public/validators/*` or `public/ep`: auditors and Breakers read them.

## Bounties

`scripts/bounty.sh` without arguments lists the commands. A bounty from start to finish:

1. Patron: `scripts/bounty.sh post KEY CONTRACT scheduling 6000 14 0.5` prints the bounty's number and time.
2. Smith, after winning acceptance: `gymforge bounty sign EP_HASH 0xADDRESS --contract 0x... --bounty N --wallet gf_smith1`
3. Each attester: `gymforge bounty check EP_HASH 0xADDRESS SIGNATURE --bounty N --skill-tag scheduling
   --min-q 6000 --posted-at TIME --state ... --contract ... --rpc ...` compares the claim with their own
   validator's verdict and prints the vote to send. If the validator runs on another machine, run the check there
   and send the same vote from where the key is: `scripts/bounty.sh attest KEY CONTRACT N EP_HASH 0xADDRESS Q`.
4. Anyone: `scripts/bounty.sh claim KEY CONTRACT N`

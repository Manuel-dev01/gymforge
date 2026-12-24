#!/usr/bin/env bash
# One command: localnet -> subnet -> Smiths -> validator -> weights.
#   scripts/cp2_demo.sh            real localnet (Linux or WSL2)
#   scripts/cp2_demo.sh --offline  mock chain, no subtensor needed
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${GF_PYTHON:-python3}"
if [[ " $* " != *" --offline "* ]]; then
  (exec 3<>/dev/tcp/127.0.0.1/9944) 2>/dev/null || bash scripts/localnet_up.sh
  # The port opens well before the first block.
  ready=""
  for _ in $(seq 60); do
    if "$PY" - <<'P' >/dev/null 2>&1; then ready=1; break; fi
import asyncio, bittensor as bt
async def go():
    async with bt.Subtensor("local") as c:
        assert await c.block() > 5
asyncio.run(asyncio.wait_for(go(), 10))
P
    sleep 2
  done
  [[ -n "$ready" ]] || { echo "the localnet is not producing blocks: docker logs gf-localnet" >&2; exit 1; }
fi
exec "$PY" -u scripts/cp2_demo.py "$@"

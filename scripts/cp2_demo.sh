#!/usr/bin/env bash
# One command: localnet -> subnet -> Smiths -> validator -> weights.
#   scripts/cp2_demo.sh            real localnet (Linux or WSL2)
#   scripts/cp2_demo.sh --offline  mock chain, no subtensor needed
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${GF_PYTHON:-python3}"
if [[ " $* " != *" --offline "* && " $* " != *" --netuid "* ]]; then
  if ! (exec 3<>/dev/tcp/127.0.0.1/9944) 2>/dev/null; then
    bash scripts/localnet_up.sh
    echo "waiting for blocks..."
    for _ in $(seq 60); do
      "$PY" - <<'P' >/dev/null 2>&1 && break
import asyncio, bittensor as bt
async def go():
    async with bt.Subtensor("local") as c:
        assert await c.block() > 5
asyncio.run(asyncio.wait_for(go(), 5))
P
      sleep 1
    done
  fi
fi
exec "$PY" -u scripts/cp2_demo.py "$@"

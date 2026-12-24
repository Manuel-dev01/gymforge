#!/usr/bin/env bash
# Start a memory-lean subtensor localnet (testnet runtime, 0.25 s blocks).
#
# The stock image runs four validators and is OOM-killed inside a 4 GB WSL VM
# after ~15 minutes. This patches the image's own launcher at start-up:
#   - 3 of the 4 authorities (3/4 > 2/3, so GRANDPA still finalises),
#   - small db/trie caches, a short transaction pool, pruned state.
# Set GF_NODES=4 for the stock layout. Chain state is thrown away on restart.
set -euo pipefail
NAME="${GF_LOCALNET_NAME:-gf-localnet}"
IMAGE="${GF_LOCALNET_IMAGE:-ghcr.io/raofoundation/subtensor-localnet:testnet}"
NODES="${GF_NODES:-3}"
MEM="${GF_LOCALNET_MEM:-2800m}"
case "$NODES" in
  2) LIST="one:One two:Two" ;;
  3) LIST="one:One two:Two three:Three" ;;
  4) LIST="one:One two:Two three:Three four:Four" ;;
  *) echo "GF_NODES must be 2, 3 or 4" >&2; exit 2 ;;
esac
# WSL without Docker Desktop's integration has only the Windows client.
DOCKER=""
for c in docker docker.exe; do
  if "$c" version >/dev/null 2>&1; then DOCKER="$c"; break; fi
done
[[ -n "$DOCKER" ]] || { echo "Docker is not reachable: start Docker Desktop first" >&2; exit 1; }
"$DOCKER" rm -f "$NAME" >/dev/null 2>&1 || true
"$DOCKER" run -d --name "$NAME" --memory "$MEM" -p 9944:9944 \
  -e MALLOC_ARENA_MAX=2 -e NODES_LIST="$LIST" --entrypoint bash "$IMAGE" -c '
    sed -e "s/for entry in one:One two:Two three:Three four:Four; do/for entry in $NODES_LIST; do/" \
        -e "s/--discover-local/--discover-local --db-cache 32 --trie-cache-size 16777216 --max-runtime-instances 4 --runtime-cache-size 1 --pool-limit 256 --pool-kbytes 2048 --state-pruning 1024 --blocks-pruning 4096/" \
        /scripts/localnet.sh > /scripts/localnet_lean.sh
    exec bash /scripts/localnet_lean.sh True' >/dev/null
echo "started $NAME ($NODES nodes, cap $MEM) on ws://127.0.0.1:9944"

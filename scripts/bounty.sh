#!/usr/bin/env bash
# PatronBounty on an EVM chain. Needs Foundry. Keys come from cast's encrypted keystore
# (`cast wallet import NAME --interactive`), never from the command line.
#   scripts/bounty.sh demo                                       whole cycle on a throwaway local chain
#   scripts/bounty.sh deploy ACCOUNT "ATT1,ATT2,ATT3" THRESHOLD TREASURY FEE_BPS
#   scripts/bounty.sh post ACCOUNT CONTRACT SKILL_TAG MIN_Q DAYS TAO
#   scripts/bounty.sh attest ACCOUNT CONTRACT ID EP_HASH SMITH_ADDRESS Q    after `gymforge bounty check`
#   scripts/bounty.sh claim|refund ACCOUNT CONTRACT ID
#   scripts/bounty.sh show CONTRACT ID
# It asks for the key's password; for a test key, GF_EVM_PASSWORD_FILE can name a file that holds it.
set -euo pipefail
cd "$(dirname "$0")/../contracts"
PATH="$HOME/.foundry/bin:$PATH"
export FOUNDRY_DISABLE_NIGHTLY_WARNING=1
# Windows and Linux builds store paths the other one cannot read.
FOUNDRY_OUT="out/$(uname -s)"; FOUNDRY_CACHE_PATH="cache/$(uname -s)"; export FOUNDRY_OUT FOUNDRY_CACHE_PATH
RPC="${GF_EVM_RPC:-https://test.chain.opentensor.ai}"
FIELDS='(address,uint64,uint16,uint8,address,uint256,bytes32,bytes32)'

key() {  # signer flags for one account of the keystore
  SIGNER=(--account "$1")
  [ -z "${GF_EVM_PASSWORD_FILE:-}" ] || SIGNER+=(--password-file "$GF_EVM_PASSWORD_FILE")
}
testnet_only() {
  local id
  id="$(cast chain-id --rpc-url "$RPC")"
  case "$id" in
    945 | 31337) ;;  # Bittensor testnet, anvil
    *) echo "refusing chain $id: this script is for the testnet only" >&2; exit 1 ;;
  esac
}
send() { cast send --rpc-url "$RPC" "$@" --json | python3 -c 'import json,sys; r=json.load(sys.stdin); print(r["transactionHash"]); sys.exit(int(r["status"],16)!=1)'; }
create() {  # signer flags, then constructor arguments after --
  local signer=()
  while [ "$1" != -- ]; do signer+=("$1"); shift; done
  shift
  forge create src/PatronBounty.sol:PatronBounty --rpc-url "$RPC" "${signer[@]}" --broadcast --json \
    --constructor-args "$@" | python3 -c 'import json,sys; t=sys.stdin.read(); print(json.loads(t[t.index("{"):])["deployedTo"])'
}
tag() { cast format-bytes32-string "$1"; }
show() { cast call --rpc-url "$RPC" "$1" "bounty(uint256)($FIELDS)" "$2"; }

demo() {
  RPC=http://127.0.0.1:8555
  anvil --port 8555 --silent & local pid=$!
  trap "kill $pid 2>/dev/null" EXIT
  for _ in $(seq 50); do cast chain-id --rpc-url "$RPC" >/dev/null 2>&1 && break; sleep 0.2; done
  testnet_only
  # anvil's own accounts, unlocked on that node: owner, 3 attesters, patron, treasury, Smith.
  mapfile -t A < <(cast rpc --rpc-url "$RPC" eth_accounts | python3 -c 'import json,sys; print(*json.load(sys.stdin), sep="\n")')
  as() { echo "--unlocked --from $1"; }
  local c ep now fee before
  c="$(create $(as "${A[0]}") -- "[${A[1]},${A[2]},${A[3]}]" 2 "${A[5]}" 500)"
  echo "deployed        $c (2 of 3 attesters, 5% fee)"
  now="$(cast block latest --field timestamp --rpc-url "$RPC")"
  send $(as "${A[4]}") "$c" 'postBounty(bytes32,uint16,uint64)' "$(tag scheduling)" 6000 $((now + 86400)) --value 10ether >/dev/null
  echo "patron posts    10 TAO for a 'scheduling' environment with a score of at least 0.60"
  ep="$(cast keccak demo-package)"
  before="$(cast balance "${A[6]}" --rpc-url "$RPC")"
  for i in 1 2; do
    send $(as "${A[$i]}") "$c" 'attest(uint256,bytes32,address,uint16)' 0 "$ep" "${A[6]}" 8120 >/dev/null
    echo "attester $i      votes for package ${ep:0:14}..., score 0.812"
  done
  send $(as "${A[0]}") "$c" 'claim(uint256)' 0 >/dev/null
  python3 -c "import sys; a,b=map(int,sys.argv[1:]); assert b-a==95*10**17,(b-a); print('Smith is paid  ',(b-a)/1e18,'TAO')" \
    "$before" "$(cast balance "${A[6]}" --rpc-url "$RPC")"
  before="$(cast balance "${A[5]}" --rpc-url "$RPC")"
  send $(as "${A[0]}") "$c" 'sendFees()' >/dev/null
  python3 -c "import sys; a,b=map(int,sys.argv[1:]); assert b-a==5*10**17; print('treasury gets  ',(b-a)/1e18,'TAO, for buying back alpha')" \
    "$before" "$(cast balance "${A[5]}" --rpc-url "$RPC")"
  echo "PASS"
}

case "${1:-}" in
  demo) demo ;;
  deploy) testnet_only; key "$2"; create "${SIGNER[@]}" -- "[$3]" "$4" "$5" "$6" ;;
  post)
    testnet_only; key "$2"
    now="$(cast block latest --field timestamp --rpc-url "$RPC")"
    send "${SIGNER[@]}" "$3" 'postBounty(bytes32,uint16,uint64)' "$(tag "$4")" "$5" $((now + $6 * 86400)) --value "${7}ether"
    echo "posted; its number is $(($(cast call --rpc-url "$RPC" "$3" 'bountyCount()(uint256)') - 1)), posted at $now" ;;
  attest) testnet_only; key "$2"; send "${SIGNER[@]}" "$3" 'attest(uint256,bytes32,address,uint16)' "$4" "0x${5#0x}" "$6" "$7" ;;
  claim | refund) testnet_only; key "$2"; send "${SIGNER[@]}" "$3" "$1(uint256)" "$4" ;;
  show) show "$2" "$3" ;;
  *) sed -n 2,10p "$0"; exit 2 ;;
esac

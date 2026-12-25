#!/usr/bin/env bash
# Register and configure the Gymforge subnet on the Bittensor TESTNET.
#   scripts/testnet_setup.sh register      spends the subnet lock (about 1 test TAO)
#   scripts/testnet_setup.sh configure N   owner settings for netuid N
# Every command and its output is appended to scripts/testnet_setup.log.
set -uo pipefail
cd "$(dirname "$0")/.."
LOG=scripts/testnet_setup.log
export BT_NETWORK=test BT_WALLET=gf_owner BT_WALLET_HOTKEY=default
run() {
  { echo; echo "[$(date -u +%FT%TZ)] \$ $*"; } | tee -a "$LOG"
  "$@" 2>&1 | tee -a "$LOG"
  return "${PIPESTATUS[0]}"
}
must() { run "$@" || { echo "FAILED: $*" | tee -a "$LOG"; exit 1; }; }

case "${1:-}" in
  register)
    must btcli query subnet-registration-cost
    must btcli tx register-subnet --dry-run
    read -rp "Register the subnet on testnet now? [y/N] " ok
    [ "$ok" = y ] || exit 1
    must btcli tx register-subnet -y
    ;;
  configure)
    N="${2:?usage: testnet_setup.sh configure NETUID}"
    # Owner calls fail in the last ~10 blocks of a tempo (freeze window): just re-run.
    run btcli tx start-call --netuid "$N" -y
    must btcli tx trim-subnet --netuid "$N" --max-n 128 -y    # Yuma: uids x mechanisms <= 256
    must btcli tx set-mechanism-count --netuid "$N" --mechanism-count 2 -y
    must btcli call AdminUtils.sudo_set_mechanism_emission_split \
      --args "{\"netuid\": $N, \"maybe_split\": [49151, 16384]}" -y
    for kv in collateral_lock_share=0.75 collateral_drain_ratio=1.0 \
      network_pow_registration_allowed=true commit_reveal_weights_enabled=true \
      yuma3_enabled=true liquid_alpha_enabled=true; do
      run btcli hparams set --netuid "$N" --name "${kv%%=*}" --value "${kv#*=}" -y
    done
    # The price of a commit, for packages (mechanism 0) and break claims (mechanism 1).
    PRICE="$(python -m gymforge.chain.pricing settings)" || exit 1
    for mech in 0 1; do
      for kv in $PRICE; do
        run btcli commitments burn-config --netuid "$N" --mechid "$mech" --channel 1 \
          --name "${kv%%=*}" --value "${kv#*=}" -y
      done
    done
    run btcli hparams get --netuid "$N"
    run btcli query mechanism-count --netuid "$N"
    run btcli query mechanism-emission-split --netuid "$N"
    for mech in 0 1; do run btcli commitments price --netuid "$N" --mechid "$mech" --channel 1; done
    # The owner's hotkey collects stake from the owner's cut. While it sets no weights, the
    # other validators can fall short of the consensus majority and no miner is paid.
    echo "Now run a validator on the owner's hotkey as well: gymforge validator --netuid $N --wallet gf_owner"
    ;;
  *) sed -n 2,6p "$0"; exit 2 ;;
esac

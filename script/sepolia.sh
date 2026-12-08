#!/usr/bin/env bash
# Deploy PharmaChain + the demo supply chain to Sepolia (run inside WSL, from anywhere).
#
#   bash script/sepolia.sh check     # balances, fees, pending transactions — sends nothing
#   bash script/sepolia.sh unstick   # replace transactions stuck with a too-low fee (self-transfers of 0 ETH)
#   bash script/sepolia.sh deploy    # deploy + seed + (optional) Etherscan verification
#   bash script/sepolia.sh resume    # continue an interrupted deploy from where it stopped (same transactions)
#
# Keys: the deployer key lives only in Foundry's encrypted keystore; forge/cast ask for its password.
# Demo actors are throwaway testnet accounts derived from DEMO_MNEMONIC in ~/.pharmachain-sepolia.env.
#
# Fees: Sepolia's base fee swings by orders of magnitude within minutes (15 -> 442 wei observed). Fees estimated
# at simulation time then get stuck, so transactions are sent with a fixed cap: GAS_MAX_GWEI (default 2) and tip
# GAS_PRIORITY_GWEI (default 0.5). You only pay base fee + tip, so the cap costs nothing extra.
# --start-fresh archives the record of an interrupted run (its transactions were replaced by `unstick`).
set -euo pipefail
export PATH="$HOME/.foundry/bin:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${PHARMACHAIN_ENV:-$HOME/.pharmachain-sepolia.env}"
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE (see .env.example)"; exit 1; }
set -a; . "$ENV_FILE"; set +a
: "${SEPOLIA_RPC_URL:=https://ethereum-sepolia-rpc.publicnode.com}"
: "${DEPLOYER_ACCOUNT:=deployer}"
: "${DEMO_FUND_WEI:=15000000000000000}"
: "${GAS_MAX_GWEI:=2}"
: "${GAS_PRIORITY_GWEI:=0.5}"
export DEMO_FUND_WEI
R="$SEPOLIA_RPC_URL"
cmd="${1:-check}"

deployer="${DEPLOYER_ADDRESS:-}"
if [ -z "$deployer" ]; then
  [ -f "$HOME/.foundry/keystores/$DEPLOYER_ACCOUNT" ] || { echo "no keystore account '$DEPLOYER_ACCOUNT': run script/sepolia-setup.sh"; exit 1; }
  echo "Keystore password (to read the deployer address; set DEPLOYER_ADDRESS in $ENV_FILE to skip this):"
  deployer=$(cast wallet address --account "$DEPLOYER_ACCOUNT")
  grep -q '^DEPLOYER_ADDRESS=' "$ENV_FILE" || echo "DEPLOYER_ADDRESS=$deployer" >> "$ENV_FILE"
fi

gas=$(cast gas-price --rpc-url "$R")
bal=$(cast balance "$deployer" --rpc-url "$R")
latest=$(cast nonce "$deployer" --rpc-url "$R")
pending=$(cast nonce "$deployer" --block pending --rpc-url "$R")
cap=$(cast to-wei "$GAS_MAX_GWEI" gwei)
need=$(python3 -c "print(int(28_000_000 * min($cap, max($gas * 3, 10**9)) + 9 * $DEMO_FUND_WEI))")

echo "network     : $(cast chain-id --rpc-url "$R") (expect 11155111), block $(cast block-number --rpc-url "$R")"
echo "deployer    : $deployer  balance $(cast from-wei "$bal") ETH"
echo "fees        : network $(python3 -c "print(f'{$gas/1e9:.9f}')") gwei; we send with cap $GAS_MAX_GWEI gwei, tip $GAS_PRIORITY_GWEI gwei"
echo "nonces      : confirmed $latest, incl. pending $pending$([ "$pending" -gt "$latest" ] && echo "  <- $((pending - latest)) transaction(s) waiting in the mempool")"
echo "needed      : about $(cast from-wei "$need") ETH (9 demo actors x $(cast from-wei "$DEMO_FUND_WEI") ETH + gas)"
if [ -n "${ETHERSCAN_API_KEY:-}" ]; then echo "etherscan   : key set (${#ETHERSCAN_API_KEY} chars), contracts will be verified"; else echo "etherscan   : no key, verification skipped"; fi

case "$cmd" in
  check) exit 0 ;;
  unstick)
    if [ "$pending" -le "$latest" ]; then echo "Nothing is stuck."; exit 0; fi
    for ((n = latest; n < pending; n++)); do
      echo "Replacing nonce $n with a 0 ETH self-transfer at the capped fee (keystore password):"
      cast send "$deployer" --value 0 --nonce "$n" --account "$DEPLOYER_ACCOUNT" --rpc-url "$R" \
        --gas-price "${GAS_MAX_GWEI}gwei" --priority-gas-price "${GAS_PRIORITY_GWEI}gwei" | grep -E "status|transactionHash|blockNumber"
    done
    echo "Done. Now run: bash script/sepolia.sh deploy"
    exit 0 ;;
  deploy) ;;
  resume)
    # Public load-balanced RPCs sometimes answer with a stale nonce right after a transaction
    # ("provider nonce is still behind expected nonce"); resuming re-sends only what is missing.
    cd "$ROOT"
    verify=()
    [ -n "${ETHERSCAN_API_KEY:-}" ] && verify=(--verify --etherscan-api-key "$ETHERSCAN_API_KEY")
    forge script script/DeployDemo.s.sol --rpc-url "$R" --account "$DEPLOYER_ACCOUNT" --sender "$deployer"       --broadcast --slow --resume --with-gas-price "${GAS_MAX_GWEI}gwei" --priority-gas-price "${GAS_PRIORITY_GWEI}gwei" "${verify[@]}"
    python3 "$ROOT/script/sync-deployment.py" 11155111   # resume re-simulates: take addresses from the broadcast
    echo "deployment file: $ROOT/deployments/11155111.json — restart the front end to pick it up"
    exit 0 ;;
  *) echo "usage: sepolia.sh check|unstick|deploy|resume"; exit 1 ;;
esac

if [ "$pending" -gt "$latest" ]; then
  echo; echo "Transactions from an earlier run are still pending. Run 'bash script/sepolia.sh unstick' first."; exit 1
fi
if ! python3 -c "import sys; sys.exit(0 if $bal >= $need else 1)"; then
  echo; echo "Not enough Sepolia ETH on $deployer: fund it from a faucet, then run deploy again. Nothing was sent."; exit 1
fi

cd "$ROOT"
verify=()
[ -n "${ETHERSCAN_API_KEY:-}" ] && verify=(--verify --etherscan-api-key "$ETHERSCAN_API_KEY")
forge script script/DeployDemo.s.sol --rpc-url "$R" --account "$DEPLOYER_ACCOUNT" --sender "$deployer" \
  --broadcast --slow --start-fresh --with-gas-price "${GAS_MAX_GWEI}gwei" --priority-gas-price "${GAS_PRIORITY_GWEI}gwei" "${verify[@]}"
python3 "$ROOT/script/sync-deployment.py" 11155111
echo "deployment file: $ROOT/deployments/11155111.json — restart the front end to pick it up"

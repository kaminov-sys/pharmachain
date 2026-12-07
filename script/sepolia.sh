#!/usr/bin/env bash
# Deploy PharmaChain + the demo supply chain to Sepolia (run inside WSL, from anywhere).
#
#   bash script/sepolia.sh check     # balances and gas price, no transaction
#   bash script/sepolia.sh deploy    # deploy + seed + (optional) Etherscan verification
#
# Keys: the deployer key lives only in Foundry's encrypted keystore (`cast wallet import deployer --interactive`);
# forge asks for its password. Demo actors (manufacturer, QC lab, carrier...) are throwaway testnet accounts
# derived from DEMO_MNEMONIC in ~/.pharmachain-sepolia.env (kept on the Linux filesystem, never committed);
# the deployer funds each with DEMO_FUND_WEI.
set -euo pipefail
export PATH="$HOME/.foundry/bin:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${PHARMACHAIN_ENV:-$HOME/.pharmachain-sepolia.env}"
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE (see .env.example)"; exit 1; }
set -a; . "$ENV_FILE"; set +a
: "${SEPOLIA_RPC_URL:=https://ethereum-sepolia-rpc.publicnode.com}"
: "${DEPLOYER_ACCOUNT:=deployer}"
: "${DEMO_FUND_WEI:=15000000000000000}"
export DEMO_FUND_WEI

deployer=$(cast wallet address --account "$DEPLOYER_ACCOUNT" 2>/dev/null || true)
[ -n "$deployer" ] || { echo "no keystore account '$DEPLOYER_ACCOUNT': run  cast wallet import $DEPLOYER_ACCOUNT --interactive"; exit 1; }

echo "network     : $(cast chain-id --rpc-url "$SEPOLIA_RPC_URL") (expect 11155111)"
echo "deployer    : $deployer  balance $(cast balance "$deployer" --ether --rpc-url "$SEPOLIA_RPC_URL") ETH"
echo "gas price   : $(cast gas-price --rpc-url "$SEPOLIA_RPC_URL" | awk '{printf "%.3f gwei", $1/1e9}')"
echo "demo funding: 9 actors x $(cast from-wei "$DEMO_FUND_WEI") ETH"
[ "${1:-check}" = "deploy" ] || exit 0

cd "$ROOT"
verify=()
[ -n "${ETHERSCAN_API_KEY:-}" ] && verify=(--verify --etherscan-api-key "$ETHERSCAN_API_KEY")
forge script script/DeployDemo.s.sol --rpc-url "$SEPOLIA_RPC_URL" --account "$DEPLOYER_ACCOUNT" \
  --sender "$deployer" --broadcast --slow "${verify[@]}"
echo "deployment file: $ROOT/deployments/11155111.json — restart the front end to pick it up"

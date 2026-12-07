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
gas=$(cast gas-price --rpc-url "$SEPOLIA_RPC_URL")
bal=$(cast balance "$deployer" --rpc-url "$SEPOLIA_RPC_URL")
# ~28 M gas for deployment + seeding (measured on anvil), x2 safety margin on the gas price, + actor funding
need=$(python3 -c "print(int(28_000_000 * $gas * 2 + 9 * $DEMO_FUND_WEI))")
echo "gas price   : $(python3 -c "print(f'{$gas/1e9:.6f} gwei')")"
echo "demo funding: 9 actors x $(cast from-wei "$DEMO_FUND_WEI") ETH"
echo "needed      : about $(cast from-wei "$need") ETH (balance $(cast from-wei "$bal") ETH)"
if [ -n "${ETHERSCAN_API_KEY:-}" ]; then echo "etherscan   : key set (${#ETHERSCAN_API_KEY} chars), contracts will be verified"; else echo "etherscan   : no key, verification skipped"; fi
[ "${1:-check}" = "deploy" ] || exit 0
if python3 -c "import sys; sys.exit(0 if $bal >= $need else 1)"; then :; else
  echo; echo "Not enough Sepolia ETH on $deployer: fund it from a faucet, then run deploy again. Nothing was sent."; exit 1
fi

cd "$ROOT"
verify=()
[ -n "${ETHERSCAN_API_KEY:-}" ] && verify=(--verify --etherscan-api-key "$ETHERSCAN_API_KEY")
forge script script/DeployDemo.s.sol --rpc-url "$SEPOLIA_RPC_URL" --account "$DEPLOYER_ACCOUNT" \
  --sender "$deployer" --broadcast --slow "${verify[@]}"
echo "deployment file: $ROOT/deployments/11155111.json — restart the front end to pick it up"

#!/usr/bin/env bash
# Guided Sepolia setup (run inside WSL, interactively). Nothing secret is printed or stored in plain text:
#  1. creates the deployer key directly inside Foundry's encrypted keystore (you choose the password),
#  2. optionally stores your Etherscan API key in ~/.pharmachain-sepolia.env (hidden input, mode 600),
#  3. shows the deployer address to fund and the current balance.
set -euo pipefail
export PATH="$HOME/.foundry/bin:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$HOME/.pharmachain-sepolia.env"
ACCOUNT="${DEPLOYER_ACCOUNT:-deployer}"
RPC="https://ethereum-sepolia-rpc.publicnode.com"

line() { printf '\n%s\n' "------------------------------------------------------------------"; }

line
echo "PharmaChain — Sepolia setup"
[ -f "$ENV_FILE" ] || { umask 077; cp "$ROOT/.env.example" "$ENV_FILE"; chmod 600 "$ENV_FILE"; }

# 1 — deployer key ------------------------------------------------------------
line
KS="$HOME/.foundry/keystores/$ACCOUNT"
if [ -f "$KS" ]; then
  echo "1/3  Keystore account '$ACCOUNT' already exists."
else
  echo "1/3  Creating a new deployer key in the encrypted keystore (~/.foundry/keystores/$ACCOUNT)."
  echo "     Choose a password (typing is hidden). Keep it safe: it is needed for every deployment."
  mkdir -p "$HOME/.foundry/keystores"
  cast wallet new "$HOME/.foundry/keystores" "$ACCOUNT" --eoa --password >/dev/null
  echo "     Keystore created."
fi
# some keystores store the address in clear; otherwise the password is needed once to derive it
ADDR=$(cast to-check-sum-address "0x$(grep -o '"address":"[0-9a-fA-F]*"' "$KS" | cut -d\" -f4)" 2>/dev/null || true)
if [ -z "$ADDR" ]; then
  echo "     Enter the keystore password to display the deployer address:"
  ADDR=$(cast wallet address --account "$ACCOUNT")
fi
echo "     Deployer address: $ADDR"

# 2 — Etherscan API key -------------------------------------------------------
line
current=$(grep -E '^ETHERSCAN_API_KEY=.+' "$ENV_FILE" >/dev/null && echo set || echo empty)
echo "2/3  Etherscan API key (lets the deploy script publish verified source code). Currently: $current"
read -r -s -p "     Paste your key ONCE and press Enter (or just Enter to skip): " KEY; echo
KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')
# a double paste (Ctrl+V and right-click) gives the same key twice in a row
half=$(( ${#KEY} / 2 ))
if [ $(( ${#KEY} % 2 )) -eq 0 ] && [ "$half" -gt 0 ] && [ "${KEY:0:half}" = "${KEY:half}" ]; then KEY="${KEY:0:half}"; echo "     (duplicate paste removed)"; fi
if [ -n "$KEY" ] && [ "${#KEY}" -ne 34 ]; then echo "     Note: Etherscan keys are 34 characters; this one has ${#KEY}. Check it on etherscan.io/apidashboard."; fi
if [ -n "$KEY" ]; then
  if grep -q '^ETHERSCAN_API_KEY=' "$ENV_FILE"; then
    sed -i "s|^ETHERSCAN_API_KEY=.*|ETHERSCAN_API_KEY=$KEY|" "$ENV_FILE"
  else
    echo "ETHERSCAN_API_KEY=$KEY" >> "$ENV_FILE"
  fi
  chmod 600 "$ENV_FILE"
  echo "     Saved to $ENV_FILE (readable by root only)."
fi
unset KEY

# 3 — funding -----------------------------------------------------------------
line
echo "3/3  Fund this deployer address with about 0.3 Sepolia ETH from a faucet:"
echo
echo "         $ADDR"
echo
echo "     Current balance: $(cast balance "$ADDR" --ether --rpc-url "$RPC" 2>/dev/null || echo '?') ETH"
line
echo "When the balance shows, run:   bash script/sepolia.sh check   then   bash script/sepolia.sh deploy"

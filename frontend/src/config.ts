import { createConfig, http } from "wagmi";
import { injected } from "@wagmi/core"; // core export avoids bundling WalletConnect/Coinbase SDKs
import { foundry, sepolia } from "viem/chains";
import { createPublicClient, type Chain, type PublicClient } from "viem";
import { deployments, type Deployment } from "./generated/deployments";

const sepoliaRpc = (import.meta.env.VITE_SEPOLIA_RPC_URL as string | undefined) || "https://ethereum-sepolia-rpc.publicnode.com";
const localRpc = (import.meta.env.VITE_LOCAL_RPC_URL as string | undefined) || "http://127.0.0.1:8545";

export const CHAINS: Record<number, { chain: Chain; rpc: string; label: string; explorer?: string; pollMs: number }> = {
  [foundry.id]: { chain: foundry, rpc: localRpc, label: "Local (anvil)", pollMs: 3000 },
  [sepolia.id]: { chain: sepolia, rpc: sepoliaRpc, label: "Sepolia testnet", explorer: "https://sepolia.etherscan.io", pollMs: 8000 },
};

/** Chains that actually have a PharmaChain deployment (generated from ../deployments). */
export const deployedChainIds = Object.keys(deployments).map(Number).filter((id) => CHAINS[id]);

export function deploymentFor(chainId: number): Deployment | undefined {
  return deployments[chainId];
}

const clients: Record<number, PublicClient> = {};
export function publicClientFor(chainId: number): PublicClient {
  if (!clients[chainId]) {
    const c = CHAINS[chainId];
    clients[chainId] = createPublicClient({ chain: c.chain, transport: http(c.rpc) }) as PublicClient;
  }
  return clients[chainId];
}

/** Current chain time (latest block timestamp). Use it instead of the browser clock for anything the contracts
 *  compare with block.timestamp: the wall clock can be ahead of the last mined block. */
export async function chainNow(chainId: number): Promise<number> {
  return Number((await publicClientFor(chainId).getBlock()).timestamp);
}

export const wagmiConfig = createConfig({
  chains: [foundry, sepolia],
  connectors: [injected()],
  transports: { [foundry.id]: http(localRpc), [sepolia.id]: http(sepoliaRpc) },
});

export const defaultChainId: number =
  Number(import.meta.env.VITE_DEFAULT_CHAIN_ID) && deployments[Number(import.meta.env.VITE_DEFAULT_CHAIN_ID)]
    ? Number(import.meta.env.VITE_DEFAULT_CHAIN_ID)
    : deployedChainIds.includes(sepolia.id)
      ? sepolia.id
      : deployedChainIds[0] ?? foundry.id;

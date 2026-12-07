import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { createWalletClient, http, type Abi, type Address, type Hex } from "viem";
import { foundry } from "viem/chains";
import { useAccount, useSwitchChain, useWalletClient } from "wagmi";
import { useQueryClient } from "@tanstack/react-query";
import { CHAINS, defaultChainId, publicClientFor } from "../config";
import { errorText } from "./format";
import { pharmaBatchAbi, pharmaLogisticsAbi, pharmaRegistryAbi } from "../generated/abis";

// Errors of all three contracts: a call to PharmaLogistics can revert with a PharmaBatch / PharmaRegistry error.
const ALL_ERRORS = ([...pharmaRegistryAbi, ...pharmaBatchAbi, ...pharmaLogisticsAbi] as Abi).filter(
  (x, i, arr) => x.type === "error" && arr.findIndex((y) => y.type === "error" && y.name === x.name) === i,
) as { type: "error"; name: string }[];

/** Account mode: an unlocked anvil demo account (local chain only) or the injected wallet (MetaMask). */
export type Mode = { kind: "demo"; address: Address } | { kind: "wallet" } | { kind: "none" };

export interface Toast { id: number; kind: "ok" | "err" | "info"; text: string; hash?: Hex }

interface Session {
  chainId: number;
  setChainId: (id: number) => void;
  mode: Mode;
  setMode: (m: Mode) => void;
  account?: Address;
  write: (p: { address: Address; abi: Abi | readonly unknown[]; functionName: string; args?: readonly unknown[]; label: string }) => Promise<boolean>;
  signTyped: (p: { domain: Record<string, unknown>; types: Record<string, { name: string; type: string }[]>; primaryType: string; message: Record<string, unknown> }) => Promise<Hex | undefined>;
  busy: boolean;
  toasts: Toast[];
  toast: (t: Omit<Toast, "id">) => void;
}

const Ctx = createContext<Session | null>(null);
let nextToast = 1;

export function SessionProvider({ children }: { children: ReactNode }) {
  const [chainId, setChainId] = useState<number>(() => Number(localStorage.getItem("pc.chain")) || defaultChainId);
  const [mode, setModeState] = useState<Mode>(() => {
    try {
      return JSON.parse(localStorage.getItem("pc.mode") || "") as Mode;
    } catch {
      return { kind: "none" };
    }
  });
  const [busy, setBusy] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const wallet = useAccount();
  const { data: walletClient } = useWalletClient();
  const { switchChainAsync } = useSwitchChain();
  const qc = useQueryClient();

  useEffect(() => localStorage.setItem("pc.chain", String(chainId)), [chainId]);
  const setMode = (m: Mode) => {
    setModeState(m);
    localStorage.setItem("pc.mode", JSON.stringify(m));
  };
  // demo accounts only exist on the local chain
  useEffect(() => {
    if (mode.kind === "demo" && chainId !== foundry.id) setMode({ kind: "none" });
  }, [chainId, mode.kind]);

  const account: Address | undefined = mode.kind === "demo" ? mode.address : mode.kind === "wallet" ? wallet.address : undefined;

  const toast = useCallback((t: Omit<Toast, "id">) => {
    const id = nextToast++;
    setToasts((x) => [...x.slice(-4), { ...t, id }]);
    setTimeout(() => setToasts((x) => x.filter((y) => y.id !== id)), t.kind === "err" ? 12000 : 6000);
  }, []);

  const signerFor = useCallback(async () => {
    const c = CHAINS[chainId];
    if (mode.kind === "demo") {
      return createWalletClient({ chain: c.chain, transport: http(c.rpc), account: mode.address });
    }
    if (mode.kind === "wallet" && walletClient) {
      if (walletClient.chain?.id !== chainId) await switchChainAsync({ chainId });
      return walletClient;
    }
    throw new Error("Choose an account first (demo account or MetaMask).");
  }, [chainId, mode, walletClient, switchChainAsync]);

  const write: Session["write"] = useCallback(
    async ({ address, abi, functionName, args = [], label }) => {
      setBusy(true);
      try {
        const signer = await signerFor();
        const pc = publicClientFor(chainId);
        const acct = signer.account!.address;
        // simulate first: reverts surface with the contract's custom error name
        const fullAbi = [...(abi as Abi), ...ALL_ERRORS.filter((e) => !(abi as Abi).some((x) => x.type === "error" && "name" in x && x.name === e.name))] as Abi;
        const { request } = await pc.simulateContract({ address, abi: fullAbi, functionName, args, account: acct } as never);
        const hash = await signer.writeContract({ ...(request as object), account: signer.account!, chain: CHAINS[chainId].chain } as never);
        toast({ kind: "info", text: `${label}: submitted`, hash });
        const rcpt = await pc.waitForTransactionReceipt({ hash });
        if (rcpt.status !== "success") throw new Error("transaction reverted");
        toast({ kind: "ok", text: `${label}: confirmed in block ${rcpt.blockNumber}`, hash });
        await qc.invalidateQueries({ queryKey: ["snapshot", chainId] });
        return true;
      } catch (e) {
        toast({ kind: "err", text: `${label} failed — ${errorText(e)}` });
        return false;
      } finally {
        setBusy(false);
      }
    },
    [chainId, signerFor, toast, qc],
  );

  const signTyped: Session["signTyped"] = useCallback(
    async (p) => {
      try {
        const signer = await signerFor();
        return await signer.signTypedData({ ...p, account: signer.account! } as never);
      } catch (e) {
        toast({ kind: "err", text: `Signature failed — ${errorText(e)}` });
        return undefined;
      }
    },
    [signerFor, toast],
  );

  const value = useMemo(
    () => ({ chainId, setChainId, mode, setMode, account, write, signTyped, busy, toasts, toast }),
    [chainId, mode, account, write, signTyped, busy, toasts, toast],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession() {
  const s = useContext(Ctx);
  if (!s) throw new Error("SessionProvider missing");
  return s;
}

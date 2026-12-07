import { NavLink, Route, Routes } from "react-router-dom";
import { useConnect, useAccount, useDisconnect } from "wagmi";
import { foundry } from "viem/chains";
import { CHAINS, deployedChainIds } from "./config";
import { useSession } from "./lib/session";
import { actorName, useSnapshot } from "./lib/data";
import { ACTOR_TYPES, shortAddr } from "./lib/format";
import Overview from "./pages/Overview";
import Batches from "./pages/Batches";
import BatchDetail from "./pages/BatchDetail";
import Registry from "./pages/Registry";
import Logistics from "./pages/Logistics";
import Workspace from "./pages/Workspace";
import Verify from "./pages/Verify";
import Labels from "./pages/Labels";
import { Toasts } from "./components/ui";

export default function App() {
  const { chainId } = useSession();
  const snap = useSnapshot(chainId);
  return (
    <div className="shell">
      <header className="top">
        <NavLink to="/" className="brand">
          <span className="logo">✚</span> PharmaChain
        </NavLink>
        <nav>
          <NavLink to="/" end>Overview</NavLink>
          <NavLink to="/workspace">My workspace</NavLink>
          <NavLink to="/batches">Batches</NavLink>
          <NavLink to="/logistics">Orders & shipments</NavLink>
          <NavLink to="/registry">Registry</NavLink>
          <NavLink to="/verify">Verify a box</NavLink>
        </nav>
        <AccountBar />
      </header>
      <main>
        {!deployedChainIds.length ? (
          <div className="card warn">No deployment found. Run the deploy script, then restart the dev server.</div>
        ) : snap.error ? (
          <div className="card warn">Cannot read the chain ({CHAINS[chainId]?.label}): {String((snap.error as Error).message).slice(0, 300)}</div>
        ) : null}
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/workspace" element={<Workspace />} />
          <Route path="/batches" element={<Batches />} />
          <Route path="/batch/:id" element={<BatchDetail />} />
          <Route path="/logistics" element={<Logistics />} />
          <Route path="/registry" element={<Registry />} />
          <Route path="/verify" element={<Verify />} />
          <Route path="/labels/:id" element={<Labels />} />
        </Routes>
      </main>
      <footer>
        PharmaChain v2 · {CHAINS[chainId]?.label} · block {snap.data?.block.toString() ?? "…"} · contracts on Ethereum, plans from the
        pharmaopt optimizer
      </footer>
      <Toasts />
    </div>
  );
}

function AccountBar() {
  const { chainId, setChainId, mode, setMode, account } = useSession();
  const snap = useSnapshot(chainId);
  const { connectAsync, connectors } = useConnect();
  const wallet = useAccount();
  const { disconnect } = useDisconnect();
  const demo = chainId === foundry.id ? Object.entries(snap.data?.deployment.actors ?? {}) : [];
  const actor = account ? snap.data?.actors.get(account) ?? [...(snap.data?.actors.values() ?? [])].find((a) => a.address.toLowerCase() === account.toLowerCase()) : undefined;

  const value = mode.kind === "demo" ? `demo:${mode.address}` : mode.kind;
  const onChange = async (v: string) => {
    if (v.startsWith("demo:")) setMode({ kind: "demo", address: v.slice(5) as `0x${string}` });
    else if (v === "wallet") {
      if (!wallet.isConnected) await connectAsync({ connector: connectors[0] }).catch(() => undefined);
      setMode({ kind: "wallet" });
    } else {
      if (wallet.isConnected) disconnect();
      setMode({ kind: "none" });
    }
  };

  return (
    <div className="account">
      {deployedChainIds.length > 1 && (
        <select value={chainId} onChange={(e) => setChainId(Number(e.target.value))} title="Network">
          {deployedChainIds.map((id) => (
            <option key={id} value={id}>{CHAINS[id].label}</option>
          ))}
        </select>
      )}
      <select value={value} onChange={(e) => onChange(e.target.value)} title="Act as">
        <option value="none">Read-only visitor</option>
        <option value="wallet">{wallet.isConnected ? `MetaMask ${shortAddr(wallet.address)}` : "Connect MetaMask…"}</option>
        {demo.length > 0 && (
          <optgroup label="Demo accounts (local chain)">
            {demo.map(([k, a]) => (
              <option key={a} value={`demo:${a}`}>{actorName(snap.data, a) ?? k}</option>
            ))}
          </optgroup>
        )}
      </select>
      {account && (
        <span className="who" title={account}>
          {actor ? ACTOR_TYPES[actor.actorType] : "not licensed"} · {shortAddr(account)}
        </span>
      )}
    </div>
  );
}

import { lazy, Suspense } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { useConnect, useAccount, useDisconnect } from "wagmi";
import { foundry } from "viem/chains";
import { CHAINS, deployedChainIds } from "./config";
import { useSession } from "./lib/session";
import { actorName, useSnapshot } from "./lib/data";
import { ACTOR_TYPES, date, shortAddr } from "./lib/format";
import Overview from "./pages/Overview";
import Batches from "./pages/Batches";
import BatchDetail from "./pages/BatchDetail";
import Registry from "./pages/Registry";
import Logistics from "./pages/Logistics";
import Workspace from "./pages/Workspace";
import Verify from "./pages/Verify";
// barcode rendering (bwip-js) is only needed for printing labels: load it on demand
const Labels = lazy(() => import("./pages/Labels"));
import { TxTray } from "./components/ui";

/** The mark: a register seal — outer ring, inner ring and a ledger line. */
export const Mark = ({ size = 30 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
    <circle cx="16" cy="16" r="14.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
    <circle cx="16" cy="16" r="10.5" fill="none" stroke="currentColor" strokeWidth="0.8" strokeDasharray="1.6 1.4" />
    <rect x="11" y="11" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="1.2" />
    <path d="M11 16h10" stroke="currentColor" strokeWidth="1.2" />
  </svg>
);

const NAV: [string, string, string][] = [
  ["/", "01", "Overview"],
  ["/workspace", "02", "Workspace"],
  ["/batches", "03", "Batches"],
  ["/logistics", "04", "Orders & consignments"],
  ["/registry", "05", "Registry"],
];

export default function App() {
  const { chainId } = useSession();
  const snap = useSnapshot(chainId);
  return (
    <div className="shell">
      <aside className="side">
        <NavLink to="/" className="mark">
          <Mark />
          <span>
            <b>PharmaChain</b>
            <small>Medicines register</small>
          </span>
        </NavLink>
        <nav className="nav">
          {NAV.map(([to, n, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              <span>{n}</span>
              {label}
            </NavLink>
          ))}
          <div className="nav-h">Public</div>
          <NavLink to="/verify"><span>06</span>Verify a medicine</NavLink>
        </nav>
        <SideFoot />
      </aside>
      <main>
        {!deployedChainIds.length ? (
          <div className="notice">No deployment found. Run the deploy script, then restart the dev server.</div>
        ) : snap.error ? (
          <div className="notice">The {CHAINS[chainId]?.label} node is not answering: {String((snap.error as Error).message).slice(0, 240)}</div>
        ) : null}
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/workspace" element={<Workspace />} />
          <Route path="/batches" element={<Batches />} />
          <Route path="/batch/:id" element={<BatchDetail />} />
          <Route path="/logistics" element={<Logistics />} />
          <Route path="/registry" element={<Registry />} />
          <Route path="/verify" element={<Verify />} />
          <Route path="/labels/:id" element={<Suspense fallback={<p className="muted">Loading the label generator…</p>}><Labels /></Suspense>} />
        </Routes>
      </main>
      <TxTray />
    </div>
  );
}

function SideFoot() {
  const { chainId, setChainId, mode, setMode, account } = useSession();
  const snap = useSnapshot(chainId);
  const { connectAsync, connectors } = useConnect();
  const wallet = useAccount();
  const { disconnect } = useDisconnect();
  const demo = chainId === foundry.id ? Object.entries(snap.data?.deployment.actors ?? {}) : [];
  const actor = account ? [...(snap.data?.actors.values() ?? [])].find((a) => a.address.toLowerCase() === account.toLowerCase()) : undefined;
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
  const live = snap.isSuccess && !snap.isError;

  return (
    <div className="side-foot">
      {deployedChainIds.length > 1 && (
        <div className="ctl">
          <label htmlFor="net">Network</label>
          <select id="net" value={chainId} onChange={(e) => setChainId(Number(e.target.value))}>
            {deployedChainIds.map((id) => <option key={id} value={id}>{CHAINS[id].label}</option>)}
          </select>
        </div>
      )}
      <div className="ctl">
        <label htmlFor="acct">Acting as</label>
        <select id="acct" value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="none">Visitor (read only)</option>
          <option value="wallet">{wallet.isConnected ? `Wallet ${shortAddr(wallet.address)}` : "Connect a wallet…"}</option>
          {demo.length > 0 && (
            <optgroup label="Demonstration accounts">
              {demo.map(([k, a]) => <option key={a} value={`demo:${a}`}>{actorName(snap.data, a) ?? k}</option>)}
            </optgroup>
          )}
        </select>
      </div>
      {account && (
        <div className="identity">
          <div className="role">{actor ? ACTOR_TYPES[actor.actorType] : "Not licensed"}</div>
          <div className="nm">{actorName(snap.data, account) ?? shortAddr(account)}</div>
          <div className="addr" title={account}>{shortAddr(account)}{actor ? ` · licence to ${date(actor.licenceExpiry)}` : ""}</div>
        </div>
      )}
      <div className="net" title={CHAINS[chainId]?.rpc}>
        <span className={`pulse ${live ? "live" : "down"}`} />
        {CHAINS[chainId]?.label} · {snap.data ? `#${snap.data.block.toLocaleString()}` : "connecting"}
      </div>
    </div>
  );
}

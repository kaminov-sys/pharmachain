import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Address } from "viem";
import { CHAINS } from "../config";
import { useSession } from "../lib/session";
import { actorName, type Snapshot } from "../lib/data";
import { shortAddr, shortHash } from "../lib/format";

export function Toasts() {
  const { toasts, chainId } = useSession();
  const ex = CHAINS[chainId]?.explorer;
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`}>
          {t.text}
          {t.hash && (ex ? <a href={`${ex}/tx/${t.hash}`} target="_blank" rel="noreferrer"> {shortHash(t.hash)}</a> : <code> {shortHash(t.hash)}</code>)}
        </div>
      ))}
    </div>
  );
}

export const Badge = ({ tone = "grey", children }: { tone?: "green" | "red" | "amber" | "blue" | "grey"; children: ReactNode }) => (
  <span className={`badge ${tone}`}>{children}</span>
);

export function Who({ s, a, link = true }: { s?: Snapshot; a?: Address | string; link?: boolean }) {
  if (!a) return <>—</>;
  const name = actorName(s, a);
  const { chainId } = useSession();
  const ex = CHAINS[chainId]?.explorer;
  const inner = (
    <span title={a}>
      {name ?? shortAddr(a)}
      {name && <span className="muted"> {shortAddr(a)}</span>}
    </span>
  );
  return link && ex ? <a href={`${ex}/address/${a}`} target="_blank" rel="noreferrer">{inner}</a> : inner;
}

export const Stat = ({ label, value, tone, sub }: { label: string; value: ReactNode; tone?: string; sub?: ReactNode }) => (
  <div className={`stat ${tone ?? ""}`}>
    <div className="v">{value}</div>
    <div className="l">{label}</div>
    {sub && <div className="s">{sub}</div>}
  </div>
);

export const Card = ({ title, children, actions, className }: { title?: ReactNode; children: ReactNode; actions?: ReactNode; className?: string }) => (
  <section className={`card ${className ?? ""}`}>
    {(title || actions) && (
      <div className="card-h">
        <h2>{title}</h2>
        <div>{actions}</div>
      </div>
    )}
    {children}
  </section>
);

export function BatchLink({ id, s }: { id: bigint; s?: Snapshot }) {
  const b = s?.batches.get(id);
  return <Link to={`/batch/${id}`}>{b ? `${s?.products.get(b.gtin)?.name ?? b.gtin} · ${b.lot}` : shortHash("0x" + id.toString(16))}</Link>;
}

/** Small form helper: labelled input. */
export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}

export function Collapse({ title, children, open = false }: { title: ReactNode; children: ReactNode; open?: boolean }) {
  const [o, setO] = useState(open);
  return (
    <div className={`collapse ${o ? "open" : ""}`}>
      <button className="link" onClick={() => setO(!o)}>{o ? "▾" : "▸"} {title}</button>
      {o && <div className="collapse-b">{children}</div>}
    </div>
  );
}

export function TxButton({ onClick, children, tone }: { onClick: () => unknown; children: ReactNode; tone?: "danger" | "primary" }) {
  const { busy, account } = useSession();
  return (
    <button className={`btn ${tone ?? "primary"}`} disabled={busy || !account} onClick={() => void onClick()} title={account ? "" : "Choose an account first"}>
      {children}
    </button>
  );
}

export const Empty = ({ children }: { children: ReactNode }) => <div className="empty">{children}</div>;

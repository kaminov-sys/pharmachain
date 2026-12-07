import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Address } from "viem";
import { CHAINS } from "../config";
import { useSession, type Tx } from "../lib/session";
import { actorName, type Ev, type Snapshot } from "../lib/data";
import { describe } from "../lib/describe";
import { ago, shortAddr, shortHash } from "../lib/format";

export type Tone = "green" | "red" | "amber" | "blue" | "grey";

/** Status set as a small square marker and spaced capitals (no pills). */
export const Badge = ({ tone = "grey", children }: { tone?: Tone; children: ReactNode }) => <span className={`tag ${tone}`}>{children}</span>;

export function PageHead({ kicker, title, lead, actions }: { kicker: string; title: ReactNode; lead?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-h">
      <div>
        <div className="kicker">{kicker}</div>
        <h1>{title}</h1>
        {lead && <p>{lead}</p>}
      </div>
      {actions && <div className="no-print">{actions}</div>}
    </header>
  );
}

/** Section of a page: hairline rule above, spaced-caps title, optional actions on the right. */
export const Card = ({ title, children, actions, className }: { title?: ReactNode; children: ReactNode; actions?: ReactNode; className?: string }) => (
  <section className={`panel ${className ?? ""}`}>
    {(title || actions) && (
      <div className="panel-h">
        <h2>{title}</h2>
        <div>{actions}</div>
      </div>
    )}
    <div className="panel-b">{children}</div>
  </section>
);

export const Figure = ({ label, value, tone, sub }: { label: string; value: ReactNode; tone?: "alert" | "info"; sub?: ReactNode }) => (
  <div className={`figure ${tone ?? ""}`}>
    <div className="v">{value}</div>
    <div className="l">{label}</div>
    {sub && <div className="s">{sub}</div>}
  </div>
);
export const Stat = Figure;

/** Actor: registered name when known, plus the checksummed address (click to copy). */
export function Who({ s, a, link = true, compact = false }: { s?: Snapshot; a?: Address | string; link?: boolean; compact?: boolean }) {
  const { chainId } = useSession();
  const [copied, setCopied] = useState(false);
  if (!a) return <>—</>;
  const name = actorName(s, a);
  const ex = CHAINS[chainId]?.explorer;
  if (compact && name) return <span className="who-n" title={a}>{name}</span>;
  const copy = (e: React.MouseEvent) => {
    e.preventDefault();
    void navigator.clipboard?.writeText(a).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    });
  };
  const addr = (
    <span className="addr" title={`${a} — click to copy`} onClick={copy}>
      {copied ? "copied" : shortAddr(a)}
    </span>
  );
  return (
    <span>
      {name && <span className="who-n">{link && ex ? <a href={`${ex}/address/${a}`} target="_blank" rel="noreferrer">{name}</a> : name} </span>}
      {addr}
    </span>
  );
}

export function BatchLink({ id, s }: { id: bigint; s?: Snapshot }) {
  const b = s?.batches.get(id);
  return <Link to={`/batch/${id}`}>{b ? `${s?.products.get(b.gtin)?.name ?? b.gtin}, lot ${b.lot}` : shortHash("0x" + id.toString(16))}</Link>;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Collapse({ title, children, open = false }: { title: ReactNode; children: ReactNode; open?: boolean }) {
  const [o, setO] = useState(open);
  return (
    <div className="collapse">
      <button className="link" onClick={() => setO(!o)} aria-expanded={o}>{o ? "−" : "+"}&nbsp;&nbsp;{title}</button>
      {o && <div className="collapse-b">{children}</div>}
    </div>
  );
}

export function TxButton({ onClick, children, tone }: { onClick: () => unknown; children: ReactNode; tone?: "danger" | "primary" | "plain" }) {
  const { busy, account } = useSession();
  return (
    <button className={`btn ${tone === "plain" ? "" : tone ?? "primary"}`} disabled={busy || !account} onClick={() => void onClick()} title={account ? "" : "Choose an account first"}>
      {children}
    </button>
  );
}

export const Empty = ({ children }: { children: ReactNode }) => <div className="empty">{children}</div>;

/** The register: chronological ledger of on-chain events with a typographic event code. */
export function Ledger({ s, events, time = "ago" }: { s: Snapshot; events: Ev[]; time?: "ago" | "date" }) {
  const { chainId } = useSession();
  const ex = CHAINS[chainId]?.explorer;
  const rows = events.map((e) => ({ e, d: describe(e, s) })).filter((x) => x.d);
  if (!rows.length) return <Empty>Nothing recorded yet.</Empty>;
  return (
    <ol className="ledger">
      {rows.map(({ e, d }) => (
        <li key={`${e.txHash}-${e.logIndex}`} className={d!.tone}>
          <span className="t" title={new Date(e.time * 1000).toLocaleString()}>
            {time === "ago" ? ago(e.time) : new Date(e.time * 1000).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}
          </span>
          <span className="c">{d!.code}</span>
          <span>{d!.text}</span>
          <span className="tx">{ex ? <a href={`${ex}/tx/${e.txHash}`} target="_blank" rel="noreferrer">{e.txHash.slice(0, 8)}</a> : `#${e.blockNumber}`}</span>
        </li>
      ))}
    </ol>
  );
}

const STAGE: Record<Tx["stage"], [string, string]> = {
  simulating: ["Simulating", "pending"], signing: ["Awaiting signature", "pending"], pending: ["Pending", "pending"],
  confirmed: ["Confirmed", "ok"], failed: ["Failed", "err"], note: ["Note", "pending"],
};

/** Transaction tray: every write is simulated first, then signed, then followed to its receipt. */
export function TxTray() {
  const { txs, clearTxs, chainId } = useSession();
  const [open, setOpen] = useState(true);
  const ex = CHAINS[chainId]?.explorer;
  if (!txs.length) return null;
  const live = txs.filter((t) => ["simulating", "signing", "pending"].includes(t.stage)).length;
  return (
    <aside className="tray" aria-live="polite">
      <div className="tray-h">
        <h2>Transactions{live ? ` · ${live} in flight` : ""}</h2>
        <div>
          <button className="link small" onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"}</button>{" "}
          <button className="link small" onClick={clearTxs}>Clear</button>
        </div>
      </div>
      {open && (
        <ol>
          {txs.map((t) => (
            <li key={t.id}>
              <span className="what">{t.label}</span>
              <span className={`st ${STAGE[t.stage][1]}`}>{STAGE[t.stage][0]}</span>
              {(t.hash || t.detail) && (
                <span className={`det ${t.stage === "failed" ? "err" : ""}`}>
                  {t.detail ?? (
                    <>
                      {ex ? <a href={`${ex}/tx/${t.hash}`} target="_blank" rel="noreferrer">{shortHash(t.hash)}</a> : shortHash(t.hash)}
                      {t.block !== undefined && ` · block ${t.block} · ${Number(t.gas).toLocaleString()} gas`}
                    </>
                  )}
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}

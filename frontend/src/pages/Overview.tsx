import { Link } from "react-router-dom";
import { useSession } from "../lib/session";
import { useSnapshot } from "../lib/data";
import { describe } from "../lib/describe";
import { Card, Empty, Stat } from "../components/ui";
import { ago } from "../lib/format";

export default function Overview() {
  const { chainId } = useSession();
  const { data: s, isLoading } = useSnapshot(chainId);
  if (isLoading || !s) return <Card>Loading chain data…</Card>;

  const batches = [...s.batches.values()];
  const inTransit = s.shipments.filter((x) => x.status === 1);
  const breaches = s.events.filter((e) => e.eventName === "ConditionBreach");
  const cleared = new Set(s.events.filter((e) => e.eventName === "ConditionBreachCleared").map((e) => `${e.args.batchId}-${e.args.holder}`));
  const openBreaches = breaches.filter((e) => !cleared.has(`${e.args.batchId}-${e.args.holder}`));
  const alerts = s.events
    .filter((e) => ["Recalled", "ConditionBreach", "SerialCloneAlert", "ReorderSignal", "Quarantined"].includes(e.eventName) || (e.eventName === "ShipmentDelivered" && e.args.custodyGap))
    .slice(-8)
    .reverse();
  const feed = s.events.map((e) => ({ e, d: describe(e, s) })).filter((x) => x.d).slice(-25).reverse();
  const units = batches.reduce((n, b) => n + [...b.holders.values()].reduce((m, v) => m + v, 0n), 0n);

  return (
    <div className="grid">
      <div className="stats">
        <Stat label="licensed actors" value={[...s.actors.values()].filter((a) => a.status === 2).length} />
        <Stat label="approved products" value={[...s.products.values()].filter((p) => p.status === 2).length} />
        <Stat label="batches" value={batches.length} sub={`${units.toString()} units in the chain`} />
        <Stat label="shipments in transit" value={inTransit.length} tone={inTransit.length ? "blue" : ""} />
        <Stat label="recalled batches" value={batches.filter((b) => b.recalled).length} tone={batches.some((b) => b.recalled) ? "red" : ""} />
        <Stat label="open condition breaches" value={openBreaches.length} tone={openBreaches.length ? "red" : ""} />
      </div>

      <Card title="Alerts" className="span2">
        {alerts.length === 0 ? (
          <Empty>No alerts.</Empty>
        ) : (
          <ul className="timeline">
            {alerts.map((e) => {
              const d = describe(e, s)!;
              return (
                <li key={`${e.txHash}-${e.logIndex}`} className={d.tone}>
                  <span className="ic">{d.icon}</span>
                  <div>{d.text}<div className="muted small">{ago(e.time)}</div></div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <Card title="How to use this demo" className="span1">
        <ol className="howto">
          <li>Pick an account in the top-right menu: a demo actor on the local chain, or MetaMask on Sepolia.</li>
          <li><Link to="/workspace">My workspace</Link> shows the actions that actor is licensed for (create and release batches, order, dispatch, sign handovers, dispense, recall…).</li>
          <li><Link to="/batches">Batches</Link> traces every lot: custody, storage evidence, effective expiry and each serialized box.</li>
          <li><Link to="/verify">Verify a box</Link> is the patient / pharmacist check (scan a label or paste its code).</li>
        </ol>
      </Card>

      <Card title="Live activity" className="span3">
        {feed.length === 0 ? (
          <Empty>No events yet.</Empty>
        ) : (
          <ul className="timeline">
            {feed.map(({ e, d }) => (
              <li key={`${e.txHash}-${e.logIndex}`} className={d!.tone}>
                <span className="ic">{d!.icon}</span>
                <div>{d!.text}<div className="muted small">block {e.blockNumber.toString()} · {ago(e.time)}</div></div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

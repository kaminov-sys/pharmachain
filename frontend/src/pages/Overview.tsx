import { Link } from "react-router-dom";
import { useSession } from "../lib/session";
import { useSnapshot } from "../lib/data";
import { Card, Empty, Figure, Ledger, PageHead } from "../components/ui";
import { CHAINS } from "../config";

export default function Overview() {
  const { chainId } = useSession();
  const { data: s, isLoading } = useSnapshot(chainId);
  if (isLoading || !s) return <PageHead kicker="Overview" title="Reading the chain…" />;

  const batches = [...s.batches.values()];
  const inTransit = s.shipments.filter((x) => x.status === 1);
  const cleared = new Set(s.events.filter((e) => e.eventName === "ConditionBreachCleared").map((e) => `${e.args.batchId}-${e.args.holder}`));
  const openBreaches = s.events.filter((e) => e.eventName === "ConditionBreach" && !cleared.has(`${e.args.batchId}-${e.args.holder}`));
  const alerts = s.events
    .filter((e) => ["Recalled", "ConditionBreach", "SerialCloneAlert", "ReorderSignal", "Quarantined"].includes(e.eventName) || (e.eventName === "ShipmentDelivered" && e.args.custodyGap))
    .slice(-10)
    .reverse();
  const units = batches.reduce((n, b) => n + [...b.holders.values()].reduce((m, v) => m + v, 0n), 0n);
  const dispensed = batches.reduce((n, b) => n + b.dispensed, 0n);
  const recent = s.events.slice(-40).reverse();

  return (
    <>
      <PageHead
        kicker={`${CHAINS[chainId]?.label} · block ${s.block.toLocaleString()}`}
        title="National medicines register"
        lead="Every licence, batch, movement, storage record and dispensing act, as written on Ethereum. Nothing on this page comes from a private database."
      />
      <div className="grid">
        <div className="figures span3">
          <Figure label="Licensed actors" value={[...s.actors.values()].filter((a) => a.status === 2).length} />
          <Figure label="Authorised products" value={[...s.products.values()].filter((p) => p.status === 2).length} />
          <Figure label="Batches" value={batches.length} sub={`${units.toLocaleString()} units in circulation`} />
          <Figure label="Dispensed" value={dispensed.toString()} sub="units to patients" />
          <Figure label="In transit" value={inTransit.length} tone={inTransit.length ? "info" : undefined} sub="consignments" />
          <Figure label="Recalls" value={batches.filter((b) => b.recalled).length} tone={batches.some((b) => b.recalled) ? "alert" : undefined} />
          <Figure label="Open breaches" value={openBreaches.length} tone={openBreaches.length ? "alert" : undefined} sub="storage conditions" />
        </div>

        <Card title="Requires attention" className="span2">
          {alerts.length === 0 ? <Empty>No recall, breach, clone or reorder signal on record.</Empty> : <Ledger s={s} events={alerts} />}
        </Card>

        <Card title="How the register is kept" className="span1">
          <ol className="steps">
            <li><span>The regulator licenses each actor and certifies its storage capabilities; products carry their storage profile.</span></li>
            <li><span>Every unit moves as a token that checks licence, QC release, expiry, recall and cold-chain capability before it moves.</span></li>
            <li><span>Storage evidence (NFC loggers, indicators, readings) consumes an excursion budget and shortens the expiry when needed.</span></li>
            <li><span>Patients and pharmacists <Link to="/verify">verify a box</Link> against the manufacturer's serial list.</span></li>
          </ol>
        </Card>

        <Card title="Register of events" className="span3" actions={<span className="muted small">latest {recent.length} of {s.events.length}</span>}>
          <Ledger s={s} events={recent} />
        </Card>
      </div>
    </>
  );
}

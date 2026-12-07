import { useSession } from "../lib/session";
import { useSnapshot, type OrderRow, type ShipmentRow, type Snapshot } from "../lib/data";
import { Badge, BatchLink, Card, Empty, PageHead, Who } from "../components/ui";
import { ORDER_STATUS, PLAN_TYPE, POLICY_TYPE, SHIPMENT_STATUS, ago, date, shortHash } from "../lib/format";

const ZERO32 = "0x" + "0".repeat(64);

export function OrdersTable({ s, rows, actions }: { s: Snapshot; rows: OrderRow[]; actions?: (o: OrderRow) => React.ReactNode }) {
  if (!rows.length) return <Empty>No order on record.</Empty>;
  return (
    <table>
      <thead><tr><th>No.</th><th>Buyer</th><th>Seller</th><th>Lines (ordered / shipped / delivered)</th><th>Status</th><th>Deliver by</th>{actions && <th />}</tr></thead>
      <tbody>
        {rows.map((o) => (
          <tr key={o.id.toString()}>
            <td className="mono">{o.id.toString()}</td>
            <td><Who s={s} a={o.buyer} link={false} compact /></td>
            <td><Who s={s} a={o.seller} link={false} compact /></td>
            <td className="small">{o.lines.map((l) => <div key={l.gtin.toString()}>{s.products.get(l.gtin)?.name ?? String(l.gtin)}: {String(l.quantity)} / {String(l.shipped)} / {String(l.delivered)}</div>)}</td>
            <td><Badge tone={o.status === 5 ? "green" : o.status === 2 ? "blue" : o.status === 1 ? "amber" : "red"}>{ORDER_STATUS[o.status]}</Badge></td>
            <td>{date(o.deliverBy)}</td>
            {actions && <td className="actions">{actions(o)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ShipmentsTable({ s, rows, actions }: { s: Snapshot; rows: ShipmentRow[]; actions?: (x: ShipmentRow) => React.ReactNode }) {
  if (!rows.length) return <Empty>No consignment on record.</Empty>;
  return (
    <table>
      <thead><tr><th>No.</th><th>Consignor / consignee</th><th>Carrier</th><th>Contents</th><th>Status</th><th>Dispatched</th><th>Plan</th>{actions && <th />}</tr></thead>
      <tbody>
        {rows.map((x) => (
          <tr key={x.id.toString()}>
            <td className="mono">{x.id.toString()}{x.orderId > 0n && <span className="sub">order {x.orderId.toString()}</span>}</td>
            <td><Who s={s} a={x.from} link={false} compact /><span className="sub">to <Who s={s} a={x.to} link={false} compact /></span></td>
            <td><Who s={s} a={x.carrier} link={false} compact /><span className="sub">{x.checkpoints} checkpoint{x.checkpoints === 1 ? "" : "s"}</span></td>
            <td className="small">{x.items.map((it) => <div key={it.batchId.toString()}>{String(it.amount)} × <BatchLink id={it.batchId} s={s} /></div>)}</td>
            <td><Badge tone={x.status === 2 ? "green" : x.status === 1 ? "blue" : "red"}>{SHIPMENT_STATUS[x.status]}</Badge></td>
            <td>{ago(x.dispatchedAt)}</td>
            <td>{x.planHash !== ZERO32 ? <code title={x.planHash}>{shortHash(x.planHash)}</code> : "—"}</td>
            {actions && <td className="actions">{actions(x)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function Logistics() {
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  if (!s) return <PageHead kicker="Logistics" title="Reading the chain…" />;
  const plans = s.events.filter((e) => e.eventName === "PlanCommitted");
  const policies = s.events.filter((e) => e.eventName === "PolicySet");
  const signals = s.events.filter((e) => e.eventName === "ReorderSignal");
  return (
    <>
    <PageHead kicker="Logistics" title="Orders and consignments" lead="Purchase orders, consignments in custody of a carrier, and the optimisation plans they execute. A consignment changes hands only against the carrier's signed transit record." />
    <div className="grid">
      <Card title="Consignments" className="span3"><ShipmentsTable s={s} rows={[...s.shipments].reverse()} /></Card>
      <Card title="Orders" className="span3"><OrdersTable s={s} rows={[...s.orders].reverse()} /></Card>
      <Card title="Committed optimisation plans" className="span2">
        {plans.length === 0 ? <Empty>No plans.</Empty> : (
          <table>
            <thead><tr><th>Plan hash</th><th>Type</th><th>Planner</th><th>Valid</th><th>Executed by</th></tr></thead>
            <tbody>
              {plans.map((e) => (
                <tr key={e.args.planHash}>
                  <td><code title={e.args.planHash}>{shortHash(e.args.planHash)}</code></td>
                  <td>{PLAN_TYPE[e.args.planType]}</td>
                  <td><Who s={s} a={e.args.planner} link={false} /></td>
                  <td className="small">{date(e.args.validFrom, true)}<span className="sub">until {date(e.args.validTo, true)}</span></td>
                  <td>{s.shipments.filter((x) => x.planHash === e.args.planHash).map((x) => `#${x.id}`).join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Policies and reorder signals" className="span1">
        {policies.map((e) => (
          <div key={`${e.txHash}-${e.logIndex}`} className="row small">
            <Who s={s} a={e.args.holder} link={false} compact />: {POLICY_TYPE[e.args.policy.policyType]} for {s.products.get(e.args.gtin)?.name} — s={String(e.args.policy.reorderPoint)}, S={String(e.args.policy.orderUpTo)}, safety stock {String(e.args.policy.safetyStock)}
          </div>
        ))}
        <hr />
        {signals.length === 0 ? <Empty>No reorder signals.</Empty> : signals.map((e) => (
          <div key={`${e.txHash}-${e.logIndex}`} className="row small"><Who s={s} a={e.args.holder} link={false} compact /> position {String(e.args.position)}, suggested order {String(e.args.suggestedQuantity)} ({ago(e.time)})</div>
        ))}
      </Card>
    </div>
    </>
  );
}

import { Link } from "react-router-dom";
import { useSession } from "../lib/session";
import { useSnapshot, type BatchRow, type Snapshot } from "../lib/data";
import { Badge, Card, Empty, PageHead, Who } from "../components/ui";
import { BATCH_STATE, STORAGE_CLASS, date, gtin } from "../lib/format";

export function batchBadges(b: BatchRow) {
  const out = [];
  if (b.recalled) out.push(<Badge key="r" tone="red">Recalled</Badge>);
  out.push(<Badge key="s" tone={b.state === 2 ? "green" : b.state === 1 ? "amber" : "red"}>{BATCH_STATE[b.state]}</Badge>);
  if (b.imported) out.push(<Badge key="i" tone={b.customsCleared ? "blue" : "amber"}>{b.customsCleared ? "Import cleared" : "Awaiting customs"}</Badge>);
  if (b.serialRoot !== "0x" + "0".repeat(64)) out.push(<Badge key="z" tone="blue">Serialised</Badge>);
  if (Number(b.labelExpiry) * 1000 < Date.now()) out.push(<Badge key="e" tone="red">Expired</Badge>);
  return out;
}

export function BatchTable({ s, rows, me }: { s: Snapshot; rows: BatchRow[]; me?: string }) {
  if (!rows.length) return <Empty>No batches.</Empty>;
  return (
    <table>
      <thead>
        <tr><th>Product</th><th>Lot</th><th>Storage</th><th>Status</th><th>Expiry</th><th className="r">Made</th><th className="r">In chain</th><th className="r">Dispensed</th>{me ? <th className="r">You hold</th> : <th>Main holder</th>}</tr>
      </thead>
      <tbody>
        {rows.map((b) => {
          const p = s.products.get(b.gtin);
          const held = [...b.holders.entries()].sort((x, y) => Number(y[1] - x[1]));
          const total = held.reduce((n, [, v]) => n + v, 0n);
          return (
            <tr key={b.id.toString()}>
              <td><Link to={`/batch/${b.id}`}>{p?.name ?? gtin(b.gtin)}</Link><span className="sub mono">GTIN {gtin(b.gtin)}</span></td>
              <td><code>{b.lot}</code></td>
              <td className="small">{p ? STORAGE_CLASS[p.profile.storageClass] : "—"}</td>
              <td>{batchBadges(b)}</td>
              <td>{date(b.labelExpiry)}</td>
              <td className="r">{b.quantity.toString()}</td>
              <td className="r">{total.toString()}</td>
              <td className="r">{b.dispensed.toString()}</td>
              {me ? (
                <td className="r"><b>{(held.find(([a]) => a.toLowerCase() === me.toLowerCase())?.[1] ?? 0n).toString()}</b></td>
              ) : (
                <td>{held[0] ? <Who s={s} a={held[0][0]} link={false} /> : "—"}</td>
              )}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export default function Batches() {
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  if (!s) return <PageHead kicker="Batches" title="Reading the chain…" />;
  return (
    <>
      <PageHead kicker="Batches" title="Batch register" lead="Each lot is an ERC-1155 token identified by its GS1 GTIN and lot number. Open a lot to follow it unit by unit." />
      <Card title={`${s.batches.size} lots`}>
        <BatchTable s={s} rows={[...s.batches.values()]} />
      </Card>
    </>
  );
}

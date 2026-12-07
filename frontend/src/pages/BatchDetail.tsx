import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import type { Address } from "viem";
import { useSession } from "../lib/session";
import { batchEvents, useSnapshot } from "../lib/data";
import { describe } from "../lib/describe";
import { publicClientFor } from "../config";
import { pharmaBatchAbi } from "../generated/abis";
import { Badge, Card, Empty, Who } from "../components/ui";
import { batchBadges } from "./Batches";
import { HANDLING, SEGREGATION, STORAGE_CLASS, ago, date, flagsToList, gtin, rh, shortHash, tempC } from "../lib/format";
import { manifestFor } from "../lib/manifests";

export default function BatchDetail() {
  const { id: idStr } = useParams();
  const id = BigInt(idStr ?? "0");
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  const b = s?.batches.get(id);
  const holders = b ? [...b.holders.entries()] : [];

  const holderInfo = useQuery({
    queryKey: ["holders", chainId, id.toString(), holders.map(([a, v]) => a + v).join()],
    enabled: !!s && !!b,
    queryFn: async () => {
      const pc = publicClientFor(chainId);
      const c = s!.deployment.contracts.batch;
      return Promise.all(
        holders.map(async ([a]) => {
          const [cond, exp, avail] = await Promise.all([
            pc.readContract({ address: c, abi: pharmaBatchAbi, functionName: "conditionOf", args: [id, a] }),
            pc.readContract({ address: c, abi: pharmaBatchAbi, functionName: "effectiveExpiry", args: [id, a] }),
            pc.readContract({ address: c, abi: pharmaBatchAbi, functionName: "availableOf", args: [a, id] }),
          ]);
          return { a, cond, exp, avail };
        }),
      );
    },
  });

  const manifest = s && b ? manifestFor(s, id) : undefined;
  const serialState = useQuery({
    queryKey: ["serials", chainId, id.toString(), b?.dispensed.toString()],
    enabled: !!manifest,
    queryFn: async () => {
      const pc = publicClientFor(chainId);
      return Promise.all(manifest!.serials.map((_, i) => pc.readContract({ address: s!.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "isDispensed", args: [id, BigInt(i)] })));
    },
  });

  if (!s) return <Card>Loading…</Card>;
  if (!b) return <Card>Unknown batch.</Card>;
  const p = s.products.get(b.gtin);
  const pr = p?.profile;
  const evs = batchEvents(s, id);

  return (
    <div className="grid">
      <Card title={<>{p?.name ?? gtin(b.gtin)} · lot <code>{b.lot}</code></>} className="span2" actions={manifest && <Link className="btn" to={`/labels/${id}`}>Print box labels</Link>}>
        <div className="badges">{batchBadges(b)}</div>
        <dl className="kv">
          <dt>GTIN</dt><dd>{gtin(b.gtin)}</dd>
          <dt>Batch token id</dt><dd><code title={id.toString()}>{shortHash("0x" + id.toString(16).padStart(64, "0"))}</code> (ERC-1155, keccak(GTIN, lot))</dd>
          <dt>Manufacturer</dt><dd><Who s={s} a={b.manufacturer} /></dd>
          <dt>Manufactured</dt><dd>{date(b.manufacturingDate)}</dd>
          <dt>Label expiry</dt><dd>{date(b.labelExpiry)}</dd>
          <dt>Units</dt><dd>{b.quantity.toString()} made · {b.dispensed.toString()} dispensed · {b.destroyed.toString()} destroyed</dd>
          <dt>Certificate of analysis</dt><dd><code>{shortHash(b.documentHash)}</code></dd>
        </dl>
      </Card>

      <Card title="Storage requirements" className="span1">
        {pr ? (
          <dl className="kv">
            <dt>Class</dt><dd>{STORAGE_CLASS[pr.storageClass]}</dd>
            <dt>Labelled range</dt><dd>{tempC(pr.minTempCx100)} … {tempC(pr.maxTempCx100)}</dd>
            <dt>Hard limits</dt><dd>{tempC(pr.minExcursionTempCx100)} … {tempC(pr.maxExcursionTempCx100)}</dd>
            <dt>Humidity</dt><dd>≤ {rh(pr.maxRhBp)}</dd>
            <dt>Excursion budget</dt><dd>{pr.torBudgetMinutes} min{pr.shelfLifeLossPerTorMinute ? `, −${pr.shelfLifeLossPerTorMinute / 60} min shelf life per minute` : ""}</dd>
            {pr.mktLimitCx100 !== 0 && <><dt>MKT limit</dt><dd>{tempC(pr.mktLimitCx100)}</dd></>}
            {pr.inUseShelfLifeHours > 0 && <><dt>In-use</dt><dd>{pr.inUseShelfLifeHours / 24} days after opening</dd></>}
            <dt>Segregation</dt><dd>{SEGREGATION[pr.segregation]}</dd>
            <dt>Handling</dt><dd>{flagsToList(pr.handlingFlags, HANDLING).join(", ") || "—"}</dd>
          </dl>
        ) : <Empty>—</Empty>}
      </Card>

      <Card title="Who holds it now" className="span3">
        {holders.length === 0 ? <Empty>No units left in the chain.</Empty> : (
          <table>
            <thead><tr><th>Holder</th><th className="r">Units</th><th className="r">Available</th><th>Condition</th><th className="r">Excursion used</th><th>Effective expiry</th></tr></thead>
            <tbody>
              {holders.map(([a, v]) => {
                const h = holderInfo.data?.find((x) => x.a === a);
                const shortened = h && h.exp < b.labelExpiry;
                return (
                  <tr key={a}>
                    <td><Who s={s} a={a as Address} /></td>
                    <td className="r">{v.toString()}</td>
                    <td className="r">{h ? h.avail.toString() : "…"}</td>
                    <td>{h ? (h.cond.breached ? <Badge tone="red">Breached</Badge> : <Badge tone="green">OK</Badge>) : "…"}</td>
                    <td className="r">{h ? `${h.cond.torUsedMinutes} / ${pr?.torBudgetMinutes ?? "?"} min` : "…"}</td>
                    <td>{h ? <>{date(h.exp)} {shortened && <Badge tone="amber">shortened by excursions</Badge>}</> : "…"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>

      {manifest && (
        <Card title={`Serialized boxes (${manifest.serials.length})`} className="span3">
          <div className="serials">
            {manifest.serials.map((sn, i) => {
              const done = serialState.data?.[i];
              return (
                <Link key={sn} to={`/verify?b=${id}&i=${i}&s=${encodeURIComponent(sn)}`} className={`serial ${done ? "done" : ""}`} title={done ? "dispensed to a patient" : "in the supply chain"}>
                  <b>#{i}</b> {sn.split("/").pop()} <span>{done ? "dispensed" : "in chain"}</span>
                </Link>
              );
            })}
          </div>
        </Card>
      )}

      <Card title="Full trace (on-chain events)" className="span3">
        <ul className="timeline">
          {evs.map((e) => {
            const d = describe(e, s);
            if (!d) return null;
            return (
              <li key={`${e.txHash}-${e.logIndex}`} className={d.tone}>
                <span className="ic">{d.icon}</span>
                <div>{d.text}<div className="muted small">{date(e.time, true)} · {ago(e.time)} · tx <code>{shortHash(e.txHash)}</code></div></div>
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}

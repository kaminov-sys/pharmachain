import { useSession } from "../lib/session";
import { useSnapshot } from "../lib/data";
import { Badge, Card, PageHead, Who } from "../components/ui";
import { ACTOR_STATUS, ACTOR_TYPES, CAPS, HANDLING, PRODUCT_STATUS, SEGREGATION, STORAGE_CLASS, date, flagsToList, gtin, rh, shortHash, tempC } from "../lib/format";

export default function Registry() {
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  if (!s) return <PageHead kicker="Registry" title="Reading the chain…" />;
  return (
    <>
    <PageHead kicker="Registry" title="Licences and authorisations" lead="Who may hold, move or dispense medicines, what they are certified to store, and the storage profile of every authorised product." />
    <div className="grid">
      <Card title={`Actors · ${s.actors.size}`} className="span3">
        <table>
          <thead><tr><th>Actor</th><th>Type</th><th>Status</th><th>GLN</th><th>Certified capabilities</th><th>Licence until</th></tr></thead>
          <tbody>
            {[...s.actors.values()].sort((a, b) => a.actorType - b.actorType).map((a) => (
              <tr key={a.address}>
                <td><Who s={s} a={a.address} /></td>
                <td>{ACTOR_TYPES[a.actorType]}</td>
                <td><Badge tone={a.status === 2 ? "green" : a.status === 1 ? "amber" : "red"}>{ACTOR_STATUS[a.status]}</Badge></td>
                <td><code>{String(a.gln)}</code></td>
                <td className="small">{flagsToList(a.capabilities, CAPS).join(", ") || "—"}</td>
                <td>{date(a.licenceExpiry)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Card title={`Products · ${s.products.size}`} className="span3">
        <table>
          <thead><tr><th>Product</th><th>GTIN</th><th>Status</th><th>Storage</th><th>Range / humidity</th><th>Excursion budget</th><th>Handling</th><th>Marketing authorisation</th></tr></thead>
          <tbody>
            {[...s.products.values()].map((p) => (
              <tr key={p.gtin.toString()}>
                <td>{p.name}<span className="sub"><Who s={s} a={p.manufacturer} link={false} compact /></span></td>
                <td><code>{gtin(p.gtin)}</code></td>
                <td><Badge tone={p.status === 2 ? "green" : p.status === 1 ? "amber" : "red"}>{PRODUCT_STATUS[p.status]}</Badge></td>
                <td className="small">{STORAGE_CLASS[p.profile.storageClass]}{p.profile.segregation ? <span className="sub"><Badge tone="amber">{SEGREGATION[p.profile.segregation]}</Badge></span> : null}</td>
                <td className="small">{tempC(p.profile.minTempCx100)} … {tempC(p.profile.maxTempCx100)} · ≤ {rh(p.profile.maxRhBp)}</td>
                <td>{p.profile.torBudgetMinutes} min</td>
                <td className="small">{flagsToList(p.profile.handlingFlags, HANDLING).join(", ") || "—"}</td>
                <td><code>{shortHash(p.marketingAuthorization)}</code></td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
    </>
  );
}

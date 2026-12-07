import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import QRCode from "qrcode";
import { useSession } from "../lib/session";
import { useSnapshot } from "../lib/data";
import { labelUrl, manifestFor } from "../lib/manifests";
import { Card, Empty } from "../components/ui";
import { date, gtin } from "../lib/format";

/** Printable box labels: one QR per serialized box. The QR encodes a verify link carrying the serial and its Merkle
 *  proof, so any phone can verify the box against the chain without a manifest server. The GS1 human-readable line
 *  (01) GTIN (17) expiry (10) lot (21) serial is printed next to it, as on a real pack (EU FMD / Moroccan GS1 practice). */
export default function Labels() {
  const { id } = useParams();
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  const [qrs, setQrs] = useState<string[]>([]);
  const batchId = BigInt(id ?? "0");
  const b = s?.batches.get(batchId);
  const m = s ? manifestFor(s, batchId) : undefined;

  useEffect(() => {
    if (!m) return;
    const origin = window.location.origin;
    Promise.all(m.serials.map((_, i) => QRCode.toDataURL(labelUrl(origin, chainId, m, i), { margin: 1, width: 220, errorCorrectionLevel: "M" }))).then(setQrs);
  }, [m?.batchId, chainId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!s) return <Card>Loading…</Card>;
  if (!b || !m) return <Card><Empty>No serial manifest for this batch in this browser.</Empty></Card>;
  const p = s.products.get(b.gtin);
  const exp = new Date(Number(b.labelExpiry) * 1000);
  const yymmdd = `${String(exp.getFullYear()).slice(2)}${String(exp.getMonth() + 1).padStart(2, "0")}${String(exp.getDate()).padStart(2, "0")}`;
  return (
    <Card title={<>Box labels · {p?.name} · lot {b.lot}</>} actions={<button className="btn" onClick={() => window.print()}>Print</button>}>
      <div className="labels">
        {m.serials.map((sn, i) => (
          <div key={sn} className="label">
            {qrs[i] ? <img src={qrs[i]} alt={`QR ${sn}`} /> : <div className="qr-ph" />}
            <div>
              <b>{p?.name}</b>
              <div className="mono small">(01){gtin(b.gtin)}<br />(17){yymmdd}<br />(10){b.lot}<br />(21){sn.split("/").pop()}</div>
              <div className="small">EXP {date(b.labelExpiry)} · box #{i}</div>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

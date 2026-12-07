import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import QRCode from "qrcode";
import { toSVG } from "bwip-js/browser";
import { useSession } from "../lib/session";
import { useSnapshot } from "../lib/data";
import { labelUrl, manifestFor } from "../lib/manifests";
import { Empty, PageHead } from "../components/ui";
import { date, gtin } from "../lib/format";

/** GS1 element string for a pack: (01) GTIN-14, (17) expiry YYMMDD, (10) lot, (21) serial — the EU FMD /
 *  WHO-recommended data carrier content, encoded as a GS1 DataMatrix (FNC1 + GS separators). */
export function gs1Element(gtin14: string, expiry: Date, lot: string, serial: string) {
  const yymmdd = `${String(expiry.getFullYear()).slice(2)}${String(expiry.getMonth() + 1).padStart(2, "0")}${String(expiry.getDate()).padStart(2, "0")}`;
  return { yymmdd, text: `(01)${gtin14}(17)${yymmdd}(10)${lot}(21)${serial}` };
}

function dataMatrixSvg(text: string): string {
  try {
    return toSVG({ bcid: "gs1datamatrix", text, scale: 3, paddingwidth: 0, paddingheight: 0, dontlint: true } /* demo GTINs carry no valid check digit */ as never);
  } catch {
    return "";
  }
}

/** Printable unit labels: GS1 DataMatrix (what pharmacies scan) + a verification QR carrying the serial's Merkle
 *  proof (what patients scan; verifiable without any manifest server) + the human-readable interpretation. */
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
    Promise.all(m.serials.map((_, i) => QRCode.toDataURL(labelUrl(origin, chainId, m, i), { margin: 0, width: 240, errorCorrectionLevel: "M", color: { dark: "#111111", light: "#ffffff" } }))).then(setQrs);
  }, [m?.batchId, chainId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!s) return <PageHead kicker="Labels" title="Reading the chain…" />;
  if (!b || !m) return <><PageHead kicker="Labels" title="No serial list" /><Empty>The serial list of this batch is not available in this browser.</Empty></>;
  const p = s.products.get(b.gtin);
  const exp = new Date(Number(b.labelExpiry) * 1000);
  return (
    <>
      <PageHead
        kicker={`Unit labels · lot ${b.lot}`}
        title={p?.name ?? gtin(b.gtin)}
        lead="One label per serialised unit. The DataMatrix carries the GS1 data pharmacies scan; the QR carries the serial's Merkle proof, so any phone can verify the unit against the chain without a manifest server."
        actions={<button className="btn primary" onClick={() => window.print()}>Print</button>}
      />
      <div className="labels">
        {m.serials.map((sn, i) => {
          const serial = sn.split("/").pop()!;
          const g = gs1Element(gtin(b.gtin), exp, b.lot, serial);
          const svg = dataMatrixSvg(g.text);
          return (
            <div key={sn} className="label">
              <div>
                {svg ? <div className="dm" dangerouslySetInnerHTML={{ __html: svg }} /> : <div className="dm" />}
                <div className="cap">GS1 DataMatrix</div>
              </div>
              <div>
                <div className="pn">{p?.name}</div>
                <div className="hri">
                  GTIN {gtin(b.gtin)}<br />
                  EXP {date(b.labelExpiry)}<br />
                  LOT {b.lot}<br />
                  SN {serial}
                </div>
              </div>
              <div>
                {qrs[i] ? <img className="qr" src={qrs[i]} alt={`verification code for ${serial}`} /> : <div className="qr" />}
                <div className="cap">Verify</div>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

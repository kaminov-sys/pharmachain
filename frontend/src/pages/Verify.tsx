import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import type { Hex } from "viem";
import { useSession } from "../lib/session";
import { batchEvents, useSnapshot, type Snapshot } from "../lib/data";
import { CHAINS, publicClientFor, deploymentFor } from "../config";
import { pharmaBatchAbi } from "../generated/abis";
import { serialHash } from "../lib/merkle";
import { Card, Ledger, PageHead, Who } from "../components/ui";
import { BATCH_STATE, STORAGE_CLASS, date, gtin, shortHash, tempC } from "../lib/format";
import { manifestFor, proofFromManifest } from "../lib/manifests";
import { parseScan, type ScanTarget } from "../lib/scan";
// the ZXing decoder is loaded only when the camera is opened
const Scanner = lazy(() => import("../components/Scanner"));

/** Public verification of one unit: no wallet, a single read-only call. */
export default function Verify() {
  const [params, setParams] = useSearchParams();
  const { chainId, setChainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  const [text, setText] = useState("");
  const [scanOpen, setScanOpen] = useState(false);
  const [bad, setBad] = useState("");
  const target: ScanTarget | null = params.get("b") ? parseScan(window.location.href) : null;

  useEffect(() => {
    const c = Number(params.get("c"));
    if (c && c !== chainId && deploymentFor(c)) setChainId(c);
  }, [params, chainId, setChainId]);

  const go = useCallback(
    (raw: string) => {
      const t = parseScan(raw, s ?? undefined);
      if (!t) {
        setBad("This is not a PharmaChain label. Expected the QR printed on the box, or a GS1 code carrying GTIN (01), lot (10) and serial (21).");
        return;
      }
      setBad("");
      const q = new URLSearchParams({ b: t.batchId.toString(), i: String(t.index), s: t.serial });
      if (t.proof?.length) q.set("p", t.proof.map((h) => h.slice(2)).join(""));
      if (t.chainId) q.set("c", String(t.chainId));
      setParams(q);
      setScanOpen(false);
    },
    [s, setParams],
  );

  return (
    <>
      <PageHead
        kicker="Public verification"
        title="Verify a medicine"
        lead="Scan the code on the pack, hold an NFC-tagged pack to the phone, or type the GS1 line printed under the code. Verification reads the chain directly; no account is needed and nothing is recorded."
      />
      <div className="verify-bar no-print">
        <input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go(text)} placeholder="(01)03400000000017 (10)INS-2026-001 (21)SN100003" aria-label="Code printed on the pack" />
        <button className="btn primary" onClick={() => go(text)}>Verify</button>
        <button className="btn" onClick={() => setScanOpen(!scanOpen)}>{scanOpen ? "Close scanner" : "Scan or read NFC"}</button>
      </div>
      {bad && <p className="err small">{bad}</p>}
      {scanOpen && <Suspense fallback={<p className="muted">Starting the camera…</p>}><Scanner onResult={go} /></Suspense>}
      {s && !target && <DemoUnits s={s} onPick={go} />}
      {target && s && <Certificate t={target} s={s} />}
    </>
  );
}

function DemoUnits({ s, onPick }: { s: Snapshot; onPick: (u: string) => void }) {
  const id = BigInt(s.deployment.batches.insulin ?? 0);
  const m = manifestFor(s, id);
  if (!m) return null;
  return (
    <div className="demo-line no-print">
      <span className="muted">Demonstration packs:</span>
      {m.serials.slice(0, 4).map((sn, i) => (
        <button key={sn} className="link mono" onClick={() => onPick(`/verify?b=${id}&i=${i}&s=${encodeURIComponent(sn)}`)}>{sn.split("/").pop()}</button>
      ))}
      <button className="link" onClick={() => onPick(`/verify?b=${id}&i=2&s=${encodeURIComponent("INS-2026-001/SN999999")}`)}>a counterfeit serial</button>
    </div>
  );
}

type Res = "pass" | "fail" | "warn";

function Certificate({ t, s }: { t: ScanTarget; s: Snapshot }) {
  const { chainId } = useSession();
  const proof: Hex[] | undefined =
    t.proof ??
    (() => {
      const m = manifestFor(s, t.batchId);
      return m && t.index < m.serials.length ? proofFromManifest(m, t.index).proof : undefined;
    })();

  const v = useQuery({
    queryKey: ["verify", chainId, t.batchId.toString(), t.index, t.serial, proof?.join()],
    queryFn: async () => {
      const pc = publicClientFor(chainId);
      const [genuine, alreadyDispensed, recalled, state, labelExpiry] = await pc.readContract({
        address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "verifyUnit",
        args: [t.batchId, BigInt(t.index), serialHash(t.serial), proof ?? []],
      });
      return { genuine, alreadyDispensed, recalled, state, labelExpiry, block: await pc.getBlockNumber(), at: new Date() };
    },
  });
  if (!v.data) return <p className="muted">Reading the register…</p>;
  const r = v.data;
  const b = s.batches.get(t.batchId);
  const p = b ? s.products.get(b.gtin) : undefined;
  const expired = Number(r.labelExpiry) * 1000 < Date.now();
  const breach = b ? s.events.some((e) => e.eventName === "ConditionBreach" && e.args.batchId === b.id) : false;

  let tone: "green" | "red" | "amber" = "green";
  let word = "Authentic";
  let lead = "This pack is on the manufacturer's serial list, its batch was released by quality control, is not recalled, is within expiry, and this unit has not been dispensed before.";
  if (!r.genuine) [tone, word, lead] = ["red", "Not authentic", "This serial number is not on the list the manufacturer registered for the batch. Do not use the product; hand it to a pharmacist or report it to the medicines authority."];
  else if (r.recalled) [tone, word, lead] = ["red", "Recalled", "The medicines authority has recalled this batch. Do not use it; return it to a pharmacy."];
  else if (r.alreadyDispensed) [tone, word, lead] = ["amber", "Already dispensed", "This exact unit was already dispensed to a patient. If it was sold to you as new, it may be a copy of a genuine pack."];
  else if (r.state !== 2) [tone, word, lead] = ["red", BATCH_STATE[r.state], "The batch has not been released for distribution."];
  else if (expired) [tone, word, lead] = ["red", "Expired", "The expiry date printed on the pack has passed."];

  const clauses: [string, Res][] = [
    ["Serial number on the manufacturer's list", r.genuine ? "pass" : "fail"],
    ["Unit not previously dispensed", r.alreadyDispensed ? "warn" : "pass"],
    ["Batch not recalled", r.recalled ? "fail" : "pass"],
    ["Batch released by quality control", r.state === 2 ? "pass" : "fail"],
    ["Within expiry date", expired ? "fail" : "pass"],
    ["No storage-condition breach recorded", breach ? "warn" : "pass"],
  ];
  const label: Record<Res, string> = { pass: "Satisfied", fail: "Not met", warn: "Attention" };

  return (
    <div className="grid" style={{ marginTop: 26 }}>
      <article className={`cert span3 ${tone}`} aria-label="Verification certificate">
        <div className="cert-in">
          <Guilloche />
          <div className="cert-top">
            <div>
              <div className="kicker">Certificate of verification · {p?.name ?? "Unknown product"}</div>
              <div className="cert-word">{word}</div>
              <p className="cert-lead">{lead}</p>
            </div>
            <Seal tone={tone} />
          </div>
          <div className="cert-body">
            <dl className="kv">
              <dt>Product</dt><dd>{p?.name ?? "—"}</dd>
              <dt>GTIN</dt><dd className="mono">{b ? gtin(b.gtin) : "—"}</dd>
              <dt>Lot</dt><dd className="mono">{b?.lot ?? "—"}</dd>
              <dt>Serial</dt><dd className="mono">{t.serial.split("/").pop()} <span className="muted">(unit {t.index})</span></dd>
              <dt>Expiry</dt><dd>{date(r.labelExpiry)}</dd>
              <dt>Holder of licence</dt><dd>{b ? <Who s={s} a={b.manufacturer} compact /> : "—"}</dd>
              <dt>Storage</dt><dd>{p ? `${STORAGE_CLASS[p.profile.storageClass]}, ${tempC(p.profile.minTempCx100)} to ${tempC(p.profile.maxTempCx100)}` : "—"}</dd>
            </dl>
            <ol className="clauses">
              {clauses.map(([c, res]) => (
                <li key={c}><span className="lead">{c}</span><span className={`res ${res}`}>{label[res]}</span></li>
              ))}
            </ol>
          </div>
          <div className="cert-foot">
            <span>{CHAINS[chainId]?.label} · block {r.block.toLocaleString()} · {r.at.toLocaleString()}</span>
            <span>PharmaBatch {shortHash(s.deployment.contracts.batch)} · verifyUnit()</span>
          </div>
        </div>
      </article>
      {b && (
        <Card title="Journey of this batch" className="span3">
          <Ledger s={s} events={batchEvents(s, b.id)} time="date" />
        </Card>
      )}
    </div>
  );
}

/** Seal: concentric rings with circular legend, like an embossed stamp. */
function Seal({ tone }: { tone: string }) {
  const legend = "PHARMACHAIN · VERIFIED ON ETHEREUM · PHARMACHAIN · VERIFIED ON ETHEREUM · ";
  return (
    <svg className="seal" viewBox="0 0 140 140" role="img" aria-label={`seal: ${tone}`}>
      <defs>
        <path id="seal-c" d="M70,70 m-52,0 a52,52 0 1,1 104,0 a52,52 0 1,1 -104,0" />
      </defs>
      <circle cx="70" cy="70" r="66" fill="none" stroke="currentColor" strokeWidth="1.2" />
      <circle cx="70" cy="70" r="62" fill="none" stroke="currentColor" strokeWidth="0.5" />
      <circle cx="70" cy="70" r="42" fill="none" stroke="currentColor" strokeWidth="0.8" />
      <text fontFamily="IBM Plex Mono, monospace" fontSize="8.2" letterSpacing="1.6" fill="currentColor">
        <textPath href="#seal-c">{legend}</textPath>
      </text>
      {tone === "green" ? (
        <path d="M52 71 l12 12 l24 -26" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="square" />
      ) : tone === "amber" ? (
        <path d="M70 50 v26 M70 86 v4" fill="none" stroke="currentColor" strokeWidth="3.2" strokeLinecap="square" />
      ) : (
        <path d="M55 55 l30 30 M85 55 l-30 30" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="square" />
      )}
    </svg>
  );
}

/** Fine guilloche background (as on certificates and banknotes), drawn with interfering sine curves. */
function Guilloche() {
  const paths: string[] = [];
  for (let k = 0; k < 14; k++) {
    let d = "";
    for (let x = 0; x <= 1200; x += 6) {
      const y = 90 + 38 * Math.sin(x / 47 + k * 0.45) + 16 * Math.sin(x / 13 - k * 0.8);
      d += `${x === 0 ? "M" : "L"}${x},${y.toFixed(1)} `;
    }
    paths.push(d);
  }
  return (
    <svg className="cert-bg" viewBox="0 0 1200 180" preserveAspectRatio="none" aria-hidden="true">
      {paths.map((d, i) => <path key={i} d={d} fill="none" stroke="currentColor" strokeWidth="0.6" />)}
    </svg>
  );
}

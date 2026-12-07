import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import type { Hex } from "viem";
import { useSession } from "../lib/session";
import { batchEvents, useSnapshot } from "../lib/data";
import { publicClientFor, deploymentFor } from "../config";
import { pharmaBatchAbi } from "../generated/abis";
import { serialHash } from "../lib/merkle";
import { Badge, Card, Empty, Who } from "../components/ui";
import { BATCH_STATE, STORAGE_CLASS, date, tempC } from "../lib/format";
import { describe } from "../lib/describe";
import { manifestFor, proofFromManifest } from "../lib/manifests";
import { parseScan, type ScanTarget } from "../lib/scan";
import Scanner from "../components/Scanner";

/** Public verification of a box: genuine? already dispensed (clone)? recalled? released? storage OK? expired? */
export default function Verify() {
  const [params, setParams] = useSearchParams();
  const { chainId, setChainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  const [text, setText] = useState("");
  const [scanOpen, setScanOpen] = useState(false);
  const target: ScanTarget | null = params.get("b") ? parseScan(window.location.href) : null;

  useEffect(() => {
    const c = Number(params.get("c"));
    if (c && c !== chainId && deploymentFor(c)) setChainId(c);
  }, [params, chainId, setChainId]);

  const go = (raw: string) => {
    const t = parseScan(raw, s ?? undefined);
    if (!t) return alert("Not a PharmaChain label (expected a PharmaChain QR link or a GS1 code with GTIN, lot and serial).");
    const q = new URLSearchParams({ b: t.batchId.toString(), i: String(t.index), s: t.serial });
    if (t.proof?.length) q.set("p", t.proof.map((h) => h.slice(2)).join(""));
    if (t.chainId) q.set("c", String(t.chainId));
    setParams(q);
    setScanOpen(false);
  };

  return (
    <div className="grid">
      <Card title="Verify a medicine box" className="span3">
        <p className="muted">Scan the QR / DataMatrix on the box, tap its NFC tag, or paste the code. Verification is a free, read-only call: no wallet needed.</p>
        <div className="form">
          <input className="grow" value={text} onChange={(e) => setText(e.target.value)} placeholder="https://…/verify?b=…  or  (01)03400000000017(10)INS-2026-001(21)SN100003" />
          <button className="btn primary" onClick={() => go(text)}>Verify</button>
          <button className="btn" onClick={() => setScanOpen(!scanOpen)}>{scanOpen ? "Close camera" : "📷 Scan / 📶 NFC"}</button>
        </div>
        {scanOpen && <Scanner onResult={go} />}
        {s && !target && <DemoBoxes onPick={(u) => go(u)} />}
      </Card>
      {target && s && <Result t={target} />}
    </div>
  );
}

function DemoBoxes({ onPick }: { onPick: (u: string) => void }) {
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  if (!s) return null;
  const id = BigInt(s.deployment.batches.insulin ?? 0);
  const m = manifestFor(s, id);
  if (!m) return null;
  return (
    <div className="muted small">
      Try a demo box:{" "}
      {m.serials.slice(0, 4).map((sn, i) => (
        <button key={sn} className="link" onClick={() => onPick(`/verify?b=${id}&i=${i}&s=${encodeURIComponent(sn)}`)}>{sn.split("/").pop()}</button>
      ))}{" "}
      · <button className="link" onClick={() => onPick(`/verify?b=${id}&i=2&s=${encodeURIComponent("INS-2026-001/SN999999")}`)}>a counterfeit serial</button>
    </div>
  );
}

function Result({ t }: { t: ScanTarget }) {
  const { chainId } = useSession();
  const { data: s } = useSnapshot(chainId);
  const proof: Hex[] | undefined = t.proof ?? (s ? (() => {
    const m = manifestFor(s, t.batchId);
    return m && t.index < m.serials.length ? proofFromManifest(m, t.index).proof : undefined;
  })() : undefined);

  const v = useQuery({
    queryKey: ["verify", chainId, t.batchId.toString(), t.index, t.serial, proof?.join()],
    enabled: !!s,
    queryFn: async () => {
      const pc = publicClientFor(chainId);
      const c = s!.deployment.contracts.batch;
      const [genuine, alreadyDispensed, recalled, state, labelExpiry] = await pc.readContract({ address: c, abi: pharmaBatchAbi, functionName: "verifyUnit", args: [t.batchId, BigInt(t.index), serialHash(t.serial), proof ?? []] });
      return { genuine, alreadyDispensed, recalled, state, labelExpiry };
    },
  });
  if (!s) return null;
  const b = s.batches.get(t.batchId);
  const p = b ? s.products.get(b.gtin) : undefined;
  if (!v.data) return <Card className="span3">Checking on-chain…</Card>;
  const r = v.data;
  const expired = Number(r.labelExpiry) * 1000 < Date.now();
  const breachedSomewhere = b ? s.events.some((e) => e.eventName === "ConditionBreach" && e.args.batchId === b.id) : false;

  let verdict: { tone: string; title: string; text: string };
  if (!r.genuine) verdict = { tone: "red", title: "NOT GENUINE", text: "This serial number does not belong to the batch registered by the manufacturer. Do not use; report to the pharmacist / regulator." };
  else if (r.recalled) verdict = { tone: "red", title: "RECALLED", text: "This batch has been recalled by the regulator. Do not use; return it to a pharmacy." };
  else if (r.alreadyDispensed) verdict = { tone: "amber", title: "ALREADY DISPENSED", text: "This exact box was already dispensed to a patient. If you just bought it, it may be a copy of a genuine box." };
  else if (r.state !== 2) verdict = { tone: "red", title: BATCH_STATE[r.state].toUpperCase(), text: "The batch is not released for distribution." };
  else if (expired) verdict = { tone: "red", title: "EXPIRED", text: "The labelled expiry date has passed." };
  else verdict = { tone: "green", title: "GENUINE", text: "Registered by its manufacturer, released by QC, not recalled, and not yet dispensed." };

  return (
    <>
      <Card className={`span3 verdict ${verdict.tone}`}>
        <div className="verdict-t">{verdict.tone === "green" ? "✔" : "✖"} {verdict.title}</div>
        <p>{verdict.text}</p>
      </Card>
      <Card title="Box" className="span1">
        <dl className="kv">
          <dt>Product</dt><dd>{p?.name ?? "unknown"}</dd>
          <dt>Lot</dt><dd><code>{b?.lot ?? "—"}</code></dd>
          <dt>Serial</dt><dd><code>{t.serial}</code> (#{t.index})</dd>
          <dt>Expiry</dt><dd>{date(r.labelExpiry)}</dd>
          <dt>Manufacturer</dt><dd>{b ? <Who s={s} a={b.manufacturer} /> : "—"}</dd>
          <dt>Storage</dt><dd>{p ? `${STORAGE_CLASS[p.profile.storageClass]} (${tempC(p.profile.minTempCx100)}…${tempC(p.profile.maxTempCx100)})` : "—"}</dd>
        </dl>
      </Card>
      <Card title="Checks" className="span2">
        <ul className="checks-list">
          <li>{r.genuine ? <Badge tone="green">✔</Badge> : <Badge tone="red">✖</Badge>} Serial is in the manufacturer's on-chain list (Merkle proof)</li>
          <li>{!r.alreadyDispensed ? <Badge tone="green">✔</Badge> : <Badge tone="amber">!</Badge>} Not yet dispensed (clone detection)</li>
          <li>{!r.recalled ? <Badge tone="green">✔</Badge> : <Badge tone="red">✖</Badge>} No recall</li>
          <li>{r.state === 2 ? <Badge tone="green">✔</Badge> : <Badge tone="red">✖</Badge>} Released by the QC laboratory</li>
          <li>{!expired ? <Badge tone="green">✔</Badge> : <Badge tone="red">✖</Badge>} Within expiry</li>
          <li>{!breachedSomewhere ? <Badge tone="green">✔</Badge> : <Badge tone="amber">!</Badge>} No storage-condition breach recorded for this batch</li>
        </ul>
      </Card>
      {b && (
        <Card title="Journey of this batch" className="span3">
          {(() => {
            const evs = batchEvents(s, b.id).map((e) => ({ e, d: describe(e, s) })).filter((x) => x.d);
            return evs.length === 0 ? <Empty>—</Empty> : (
              <ul className="timeline">
                {evs.map(({ e, d }) => (
                  <li key={`${e.txHash}-${e.logIndex}`} className={d!.tone}><span className="ic">{d!.icon}</span><div>{d!.text}<div className="muted small">{date(e.time, true)}</div></div></li>
                ))}
              </ul>
            );
          })()}
        </Card>
      )}
    </>
  );
}

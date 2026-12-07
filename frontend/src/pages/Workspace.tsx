import { useMemo, useState, type ReactNode } from "react";
import { createWalletClient, http, isAddress, keccak256, stringToHex, toBytes, type Address, type Hex } from "viem";
import { foundry } from "viem/chains";
import QRCode from "qrcode";
import { useSession } from "../lib/session";
import { actorName, useSnapshot, type BatchRow, type Snapshot } from "../lib/data";
import { pharmaBatchAbi, pharmaLogisticsAbi, pharmaRegistryAbi } from "../generated/abis";
import { CHAINS, chainNow, publicClientFor } from "../config";
import { Badge, BatchLink, Card, Collapse, Empty, Field, PageHead, TxButton, Who } from "../components/ui";
import { BatchTable } from "./Batches";
import { OrdersTable, ShipmentsTable } from "./Logistics";
import { ACTOR_TYPES, CAPS, INDICATORS, PLAN_TYPE, gtin } from "../lib/format";
import { decodeHandover, encodeHandover, handoverTypedData, makeReport, type Report } from "../lib/handover";
import { manifestFor, proofFromManifest, saveManifest } from "../lib/manifests";
import { serialManifest } from "../lib/merkle";

const b32 = (s: string) => stringToHex(s.slice(0, 31).toUpperCase().replace(/\s+/g, "_"), { size: 32 });
const HOLDERS = [4, 5, 6, 7, 9, 10, 11, 13];
const SELLERS = [4, 5, 6, 7];
const BUYERS = [6, 7, 9, 10, 11];
const DISPENSERS = [9, 11];
const nm = (s: Snapshot, a: string) => actorName(s, a) ?? `${a.slice(0, 8)}…`;

export default function Workspace() {
  const { chainId, account } = useSession();
  const { data: s } = useSnapshot(chainId);
  if (!s) return <PageHead kicker="Workspace" title="Reading the chain…" />;
  if (!account)
    return (
      <PageHead kicker="Workspace" title="No account selected" lead="Choose who you are acting as in the panel on the left: a demonstration account on the local network, or your wallet on Sepolia. The workspace then shows exactly what that licence permits." />
    );
  const me = [...s.actors.values()].find((a) => a.address.toLowerCase() === account.toLowerCase());
  if (!me) return <Onboarding s={s} />;
  if (me.status !== 2) return <PageHead kicker="Workspace" title={me.status === 1 ? "Application under review" : "Licence not active"} lead={me.status === 1 ? "The medicines authority has your application. Your workspace opens once the licence is granted." : "This licence is suspended or revoked; no operation is permitted."} />;
  const t = me.actorType;
  const myBatches = [...s.batches.values()].filter((b) => (b.holders.get(account) ?? [...b.holders.entries()].find(([a]) => a.toLowerCase() === account.toLowerCase())?.[1] ?? 0n) > 0n);
  return (
    <>
    <PageHead
      kicker={`Workspace · ${ACTOR_TYPES[t]} · GLN ${String(me.gln)}`}
      title={actorName(s, account) ?? ACTOR_TYPES[t]}
      lead={<>Certified for: {CAPS.filter(([b]) => me.capabilities & b).map(([, n]) => n).join(", ") || "no storage activity"}. Every action below is simulated against the contracts before you sign.</>}
    />
    <div className="grid">
      {t === 1 && <RegulatorPanel s={s} />}
      {t === 5 && <ManufacturerPanel s={s} />}
      {t === 2 && <QcPanel s={s} />}
      {t === 3 && <CustomsPanel s={s} />}
      {t === 8 && <CarrierPanel s={s} me={account} />}
      {t === 7 && <PlannerPanel s={s} />}
      {HOLDERS.includes(t) && (
        <Card title="Stock held" className="span3">
          <BatchTable s={s} rows={myBatches} me={account} />
          {myBatches.length > 0 && <StockActions s={s} me={account} batches={myBatches} actorType={t} />}
        </Card>
      )}
      {SELLERS.includes(t) && <SellerPanel s={s} me={account} batches={myBatches} />}
      {BUYERS.includes(t) && <BuyerPanel s={s} me={account} />}
      {DISPENSERS.includes(t) && <DispensePanel s={s} me={account} batches={myBatches} />}
      {t === 13 && <DisposalPanel s={s} batches={myBatches} />}
      {HOLDERS.includes(t) && <PolicyPanel s={s} me={account} batches={myBatches} />}
    </div>
    </>
  );
}

// ================================================================== onboarding

function Onboarding({ s }: { s: Snapshot }) {
  const { write } = useSession();
  const [type, setType] = useState(9);
  const [gln, setGln] = useState("6110000000099");
  return (
    <Card title="Apply for a licence">
      <p className="muted">This account is not registered. Send a registration request; the regulator approves it and certifies your storage capabilities.</p>
      <div className="form">
        <Field label="Stakeholder type">
          <select value={type} onChange={(e) => setType(Number(e.target.value))}>
            {ACTOR_TYPES.map((n, i) => (i > 1 ? <option key={i} value={i}>{n}</option> : null))}
          </select>
        </Field>
        <Field label="GLN (13 digits)"><input value={gln} onChange={(e) => setGln(e.target.value)} /></Field>
        <TxButton onClick={() => write({ address: s.deployment.contracts.registry, abi: pharmaRegistryAbi, functionName: "requestRegistration", args: [type, BigInt(gln || "0"), ""], label: "Registration request" })}>Request registration</TxButton>
      </div>
    </Card>
  );
}

// ================================================================== regulator

function RegulatorPanel({ s }: { s: Snapshot }) {
  const { write } = useSession();
  const reg = s.deployment.contracts.registry;
  const [addr, setAddr] = useState("");
  const [type, setType] = useState(11);
  const [gln, setGln] = useState("6110000000100");
  const [caps, setCaps] = useState(2 | 8 | 16);
  const [years, setYears] = useState(3);
  const [batch, setBatch] = useState("");
  const [why, setWhy] = useState("");
  const pending = [...s.actors.values()].filter((a) => a.status === 1);
  const pendingProducts = [...s.products.values()].filter((p) => p.status === 1);
  const expiry = () => BigInt(Math.floor(Date.now() / 1000) + years * 365 * 86400);
  const breaches = s.events.filter((e) => e.eventName === "ConditionBreach");
  return (
    <>
      <Card title="License an actor" className="span2">
        <div className="form">
          <Field label="Account address"><input value={addr} onChange={(e) => setAddr(e.target.value)} placeholder="0x…" /></Field>
          <Field label="Type">
            <select value={type} onChange={(e) => setType(Number(e.target.value))}>{ACTOR_TYPES.map((n, i) => (i > 0 ? <option key={i} value={i}>{n}</option> : null))}</select>
          </Field>
          <Field label="GLN"><input value={gln} onChange={(e) => setGln(e.target.value)} /></Field>
          <Field label="Licence (years)"><input type="number" value={years} min={1} max={10} onChange={(e) => setYears(Number(e.target.value))} /></Field>
        </div>
        <div className="checks">
          {CAPS.map(([bit, name]) => (
            <label key={bit}><input type="checkbox" checked={(caps & bit) !== 0} onChange={() => setCaps(caps ^ bit)} /> {name}</label>
          ))}
        </div>
        <TxButton onClick={() => isAddress(addr) && write({ address: reg, abi: pharmaRegistryAbi, functionName: "registerActor", args: [addr, type, BigInt(gln || "0"), caps, expiry(), ""], label: "License actor" })}>Register and license</TxButton>
      </Card>
      <Card title="Approvals" className="span1">
        <h3>Pending actors</h3>
        {pending.length === 0 ? <Empty>None.</Empty> : pending.map((a) => (
          <div key={a.address} className="row">
            <Who s={s} a={a.address} link={false} /> · {ACTOR_TYPES[a.actorType]}
            <TxButton onClick={() => write({ address: reg, abi: pharmaRegistryAbi, functionName: "approveActor", args: [a.address, caps, expiry()], label: "Approve actor" })}>Approve</TxButton>
          </div>
        ))}
        <h3>Pending products</h3>
        {pendingProducts.length === 0 ? <Empty>None.</Empty> : pendingProducts.map((p) => (
          <div key={p.gtin.toString()} className="row">
            {p.name}
            <TxButton onClick={() => write({ address: reg, abi: pharmaRegistryAbi, functionName: "approveProduct", args: [p.gtin], label: "Approve product" })}>Grant marketing authorisation</TxButton>
          </div>
        ))}
      </Card>
      <Card title="Market surveillance" className="span3">
        <div className="form">
          <Field label="Batch"><BatchSelect s={s} value={batch} onChange={setBatch} rows={[...s.batches.values()].filter((b) => !b.recalled)} /></Field>
          <Field label="Reason"><input value={why} onChange={(e) => setWhy(e.target.value)} placeholder="e.g. DISSOLUTION_OOS" /></Field>
          <TxButton tone="danger" onClick={() => batch && write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "recall", args: [BigInt(batch), b32(why || "RECALL")], label: "Recall" })}>Recall batch (blocks every transfer and dispensing)</TxButton>
          <TxButton tone="danger" onClick={() => batch && write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "quarantine", args: [BigInt(batch), b32(why || "INVESTIGATION")], label: "Quarantine" })}>Quarantine</TxButton>
        </div>
        <h3>Condition breaches</h3>
        {breaches.length === 0 ? <Empty>None.</Empty> : breaches.map((e) => (
          <div key={`${e.txHash}${e.logIndex}`} className="row">
            <BatchLink id={e.args.batchId} s={s} /> at <Who s={s} a={e.args.holder} link={false} />
            <TxButton onClick={() => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "clearConditionBreach", args: [e.args.batchId, e.args.holder, keccak256(toBytes("lab-test-ok"))], label: "Clear breach" })}>Clear after lab test</TxButton>
          </div>
        ))}
      </Card>
    </>
  );
}

// ================================================================== manufacturer

const PRESETS: Record<string, { label: string; profile: Record<string, number> }> = {
  cold: { label: "Refrigerated +2…+8 °C (vaccines, insulin, biologics)", profile: { storageClass: 2, segregation: 0, minTempCx100: 200, maxTempCx100: 800, minExcursionTempCx100: 0, maxExcursionTempCx100: 2500, mktLimitCx100: 800, minRhBp: 0, maxRhBp: 10000, torBudgetMinutes: 120, shelfLifeLossPerTorMinute: 600, inUseShelfLifeHours: 672, deltaHJPerMol: 83144, handlingFlags: 1 | 2 | 64 } },
  room: { label: "Controlled room +15…+25 °C, ≤ 65 %RH (oral solids)", profile: { storageClass: 4, segregation: 0, minTempCx100: 1500, maxTempCx100: 2500, minExcursionTempCx100: 0, maxExcursionTempCx100: 3000, mktLimitCx100: 0, minRhBp: 0, maxRhBp: 6500, torBudgetMinutes: 1440, shelfLifeLossPerTorMinute: 0, inUseShelfLifeHours: 0, deltaHJPerMol: 0, handlingFlags: 32 } },
  frozen: { label: "Frozen −25…−15 °C (mRNA vaccines, plasma)", profile: { storageClass: 1, segregation: 0, minTempCx100: -2500, maxTempCx100: -1500, minExcursionTempCx100: -9000, maxExcursionTempCx100: -500, mktLimitCx100: 0, minRhBp: 0, maxRhBp: 10000, torBudgetMinutes: 60, shelfLifeLossPerTorMinute: 1200, inUseShelfLifeHours: 0, deltaHJPerMol: 0, handlingFlags: 0 } },
  narcotic: { label: "Narcotic, controlled room, tamper seal", profile: { storageClass: 4, segregation: 1, minTempCx100: 1500, maxTempCx100: 2500, minExcursionTempCx100: 0, maxExcursionTempCx100: 3000, mktLimitCx100: 0, minRhBp: 0, maxRhBp: 10000, torBudgetMinutes: 1440, shelfLifeLossPerTorMinute: 0, inUseShelfLifeHours: 0, deltaHJPerMol: 0, handlingFlags: 16 } },
};

function ManufacturerPanel({ s }: { s: Snapshot }) {
  const { write, account, chainId } = useSession();
  const [name, setName] = useState("Amoxicillin 1 g x12");
  const [g, setG] = useState("3400000000062");
  const [preset, setPreset] = useState("room");
  const mine = [...s.products.values()].filter((p) => p.manufacturer.toLowerCase() === account?.toLowerCase() && p.status === 2);
  const [prod, setProd] = useState("");
  const [lot, setLot] = useState(`LOT-${new Date().getFullYear()}-${String(Math.floor(Math.random() * 900) + 100)}`);
  const [qty, setQty] = useState(10);
  const [serialized, setSerialized] = useState(true);
  const [imported, setImported] = useState(false);
  const [months, setMonths] = useState(24);

  const createBatch = async () => {
    const gt = BigInt(prod || mine[0]?.gtin || 0n);
    if (!gt) return;
    const id = (await publicClientFor(chainId).readContract({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "batchIdOf", args: [gt, lot] })) as bigint;
    const serials = serialized ? Array.from({ length: qty }, (_, i) => `${lot}/SN${100001 + i}`) : [];
    const root = serialized ? serialManifest(id, serials).root : (("0x" + "0".repeat(64)) as Hex);
    const now = Math.floor(Date.now() / 1000);
    const ok = await write({
      address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "createBatch", label: "Create batch",
      args: [{ gtin: gt, lot, manufacturingDate: BigInt(now - 86400), labelExpiry: BigInt(now + months * 30 * 86400), quantity: BigInt(qty), serialRoot: root, imported, documentHash: keccak256(toBytes(`CoA-${lot}`)), uri: "" }],
    });
    if (ok && serialized) saveManifest({ chainId, batchId: id.toString(), serials });
  };

  return (
    <>
      <Card title="Register a product" className="span1">
        <div className="form col">
          <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="GTIN-13/14"><input value={g} onChange={(e) => setG(e.target.value)} /></Field>
          <Field label="Storage profile"><select value={preset} onChange={(e) => setPreset(e.target.value)}>{Object.entries(PRESETS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
          <TxButton onClick={() => write({ address: s.deployment.contracts.registry, abi: pharmaRegistryAbi, functionName: "registerProduct", args: [BigInt(g), name, keccak256(toBytes(`AMM-${g}`)), PRESETS[preset].profile, ""], label: "Register product" })}>Submit for marketing authorisation</TxButton>
        </div>
      </Card>
      <Card title="Manufacture a batch" className="span2">
        {mine.length === 0 ? <Empty>You have no approved product yet.</Empty> : (
          <>
            <div className="form">
              <Field label="Product"><select value={prod} onChange={(e) => setProd(e.target.value)}>{mine.map((p) => <option key={p.gtin.toString()} value={p.gtin.toString()}>{p.name}</option>)}</select></Field>
              <Field label="Lot"><input value={lot} onChange={(e) => setLot(e.target.value)} /></Field>
              <Field label="Units"><input type="number" min={1} max={512} value={qty} onChange={(e) => setQty(Number(e.target.value))} /></Field>
              <Field label="Shelf life (months)"><input type="number" value={months} onChange={(e) => setMonths(Number(e.target.value))} /></Field>
            </div>
            <div className="checks">
              <label><input type="checkbox" checked={serialized} onChange={() => setSerialized(!serialized)} /> Serialise every unit (GS1 serial, Merkle root on-chain)</label>
              <label><input type="checkbox" checked={imported} onChange={() => setImported(!imported)} /> Imported (needs customs clearance)</label>
            </div>
            <TxButton onClick={createBatch}>Mint batch</TxButton>
            <p className="muted small">Serial numbers are {lot}/SN100001…; only their Merkle root is stored on-chain. The manifest is kept in this browser and printed on the box labels.</p>
          </>
        )}
      </Card>
    </>
  );
}

// ================================================================== QC lab & customs

function QcPanel({ s }: { s: Snapshot }) {
  const { write } = useSession();
  const waiting = [...s.batches.values()].filter((b) => b.state === 1);
  return (
    <Card title="Batches awaiting QC release" className="span3">
      {waiting.length === 0 ? <Empty>Nothing to test.</Empty> : waiting.map((b) => (
        <div key={b.id.toString()} className="row">
          <BatchLink id={b.id} s={s} /> · {b.quantity.toString()} units
          <TxButton onClick={() => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "qcDecision", args: [b.id, true, keccak256(toBytes(`QC-${b.lot}`))], label: "QC release" })}>Release (certificate OK)</TxButton>
          <TxButton tone="danger" onClick={() => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "qcDecision", args: [b.id, false, keccak256(toBytes(`QC-FAIL-${b.lot}`))], label: "QC reject" })}>Reject</TxButton>
        </div>
      ))}
    </Card>
  );
}

function CustomsPanel({ s }: { s: Snapshot }) {
  const { write } = useSession();
  const waiting = [...s.batches.values()].filter((b) => b.imported && !b.customsCleared);
  return (
    <Card title="Imported batches awaiting clearance" className="span3">
      {waiting.length === 0 ? <Empty>Nothing pending.</Empty> : waiting.map((b) => (
        <div key={b.id.toString()} className="row">
          <BatchLink id={b.id} s={s} />
          <TxButton onClick={() => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "customsClear", args: [b.id, keccak256(toBytes(`DUM-${b.lot}`))], label: "Customs clearance" })}>Clear (declaration filed)</TxButton>
        </div>
      ))}
    </Card>
  );
}

// ================================================================== stock: transfer & condition evidence

function StockActions({ s, me, batches, actorType }: { s: Snapshot; me: Address; batches: BatchRow[]; actorType: number }) {
  const { write } = useSession();
  const [batch, setBatch] = useState(batches[0]?.id.toString() ?? "");
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState(1);
  const holders = [...s.actors.values()].filter((a) => a.status === 2 && HOLDERS.includes(a.actorType) && a.address.toLowerCase() !== me.toLowerCase());
  return (
    <>
      {[4, 5].includes(actorType) && (
        <Collapse title="Direct transfer to a licensed holder">
          <div className="form">
            <Field label="Batch"><BatchSelect s={s} value={batch} onChange={setBatch} rows={batches} /></Field>
            <Field label="To"><select value={to} onChange={(e) => setTo(e.target.value)}><option value="">—</option>{holders.map((a) => <option key={a.address} value={a.address}>{nm(s, a.address)} ({ACTOR_TYPES[a.actorType]})</option>)}</select></Field>
            <Field label="Units"><input type="number" min={1} value={amount} onChange={(e) => setAmount(Number(e.target.value))} /></Field>
            <TxButton onClick={() => to && batch && write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "safeTransferFrom", args: [me, to, BigInt(batch), BigInt(amount), "0x"], label: "Transfer" })}>Transfer (compliance-checked)</TxButton>
          </div>
        </Collapse>
      )}
      <Collapse title="Record storage-condition evidence (NFC logger / indicators / thermometer)">
        <ConditionForm onSubmit={(r) => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "recordCondition", args: [BigInt(batch), r], label: "Condition report" })}>
          <Field label="Batch"><BatchSelect s={s} value={batch} onChange={setBatch} rows={batches} /></Field>
        </ConditionForm>
      </Collapse>
    </>
  );
}

function ConditionForm({ onSubmit, children, submitLabel = "Record evidence on-chain", hours = 24 }: { onSubmit: (r: Report) => unknown; children?: ReactNode; submitLabel?: string; hours?: number }) {
  const { chainId } = useSession();
  const [minC, setMin] = useState(3.1);
  const [maxC, setMax] = useState(6.8);
  const [rh, setRh] = useState(45);
  const [exc, setExc] = useState(0);
  const [ind, setInd] = useState(0);
  const [h, setH] = useState(hours);
  const [ev, setEv] = useState("NFC logger dump TL-55821");
  const build = async () => {
    const end = (await chainNow(chainId)) - 1;
    return makeReport({ start: end - h * 3600, end, minC, maxC, rhPct: rh, excursion: exc, indicators: ind, evidence: ev });
  };
  return (
    <div>
      <div className="form">
        {children}
        <Field label="Period (hours)"><input type="number" value={h} onChange={(e) => setH(Number(e.target.value))} /></Field>
        <Field label="Min °C"><input type="number" step="0.1" value={minC} onChange={(e) => setMin(Number(e.target.value))} /></Field>
        <Field label="Max °C"><input type="number" step="0.1" value={maxC} onChange={(e) => setMax(Number(e.target.value))} /></Field>
        <Field label="Max %RH"><input type="number" value={rh} onChange={(e) => setRh(Number(e.target.value))} /></Field>
        <Field label="Minutes out of range"><input type="number" value={exc} onChange={(e) => setExc(Number(e.target.value))} /></Field>
        <Field label="Evidence reference"><input value={ev} onChange={(e) => setEv(e.target.value)} /></Field>
      </div>
      <div className="checks">
        {INDICATORS.map(([bit, n]) => <label key={bit}><input type="checkbox" checked={(ind & bit) !== 0} onChange={() => setInd(ind ^ bit)} /> {n}</label>)}
      </div>
      <TxButton onClick={async () => onSubmit(await build())}>{submitLabel}</TxButton>
    </div>
  );
}

// ================================================================== seller: orders in, dispatch

function SellerPanel({ s, me, batches }: { s: Snapshot; me: Address; batches: BatchRow[] }) {
  const { write } = useSession();
  const L = s.deployment.contracts.logistics;
  const incoming = s.orders.filter((o) => o.seller.toLowerCase() === me.toLowerCase());
  const carriers = [...s.actors.values()].filter((a) => a.actorType === 8 && a.status === 2);
  const plans = s.events.filter((e) => e.eventName === "PlanCommitted");
  const [carrier, setCarrier] = useState("");
  const [plan, setPlan] = useState("");
  const [picks, setPicks] = useState<Record<string, string>>({});
  const outgoing = s.shipments.filter((x) => x.from.toLowerCase() === me.toLowerCase());

  const dispatch = (orderId: bigint) => {
    const o = s.orders.find((x) => x.id === orderId)!;
    const items = o.lines
      .map((l) => ({ batchId: BigInt(picks[`${orderId}-${l.gtin}`] || batches.find((b) => b.gtin === l.gtin && !b.recalled)?.id || 0n), amount: l.quantity - l.shipped }))
      .filter((it) => it.batchId > 0n && it.amount > 0n);
    const c = (carrier || carriers[0]?.address) as Address;
    const sscc = ("0x" + BigInt(Date.now()).toString(16).padStart(64, "0")) as Hex;
    return write({ address: L, abi: pharmaLogisticsAbi, functionName: "dispatch", args: [{ to: o.buyer, carrier: c, orderId, sscc, planHash: (plan || "0x" + "0".repeat(64)) as Hex, items }], label: `Dispatch order ${orderId}` });
  };

  return (
    <Card title="Customer orders" className="span3">
      <div className="form">
        <Field label="Carrier"><select value={carrier} onChange={(e) => setCarrier(e.target.value)}>{carriers.map((c) => <option key={c.address} value={c.address}>{nm(s, c.address)}</option>)}</select></Field>
        <Field label="Executes plan (optional)"><select value={plan} onChange={(e) => setPlan(e.target.value)}><option value="">— none —</option>{plans.map((e) => <option key={e.args.planHash} value={e.args.planHash}>{PLAN_TYPE[e.args.planType]} {e.args.planHash.slice(0, 10)}…</option>)}</select></Field>
      </div>
      <OrdersTable
        s={s}
        rows={[...incoming].reverse()}
        actions={(o) =>
          o.status === 1 ? (
            <>
              <TxButton onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "acceptOrder", args: [o.id], label: `Accept order ${o.id}` })}>Accept</TxButton>
              <TxButton tone="danger" onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "rejectOrder", args: [o.id, b32("OUT_OF_STOCK")], label: `Reject order ${o.id}` })}>Reject</TxButton>
            </>
          ) : o.status === 2 && o.lines.some((l) => l.shipped < l.quantity) ? (
            <div className="col">
              {o.lines.filter((l) => l.shipped < l.quantity).map((l) => (
                <select key={l.gtin.toString()} value={picks[`${o.id}-${l.gtin}`] ?? ""} onChange={(e) => setPicks({ ...picks, [`${o.id}-${l.gtin}`]: e.target.value })}>
                  <option value="">FEFO: first expiring lot</option>
                  {batches.filter((b) => b.gtin === l.gtin).sort((a, b) => Number(a.labelExpiry - b.labelExpiry)).map((b) => <option key={b.id.toString()} value={b.id.toString()}>{b.lot}</option>)}
                </select>
              ))}
              <TxButton onClick={() => dispatch(o.id)}>Dispatch</TxButton>
            </div>
          ) : null
        }
      />
      <h3>Shipments I sent</h3>
      <ShipmentsTable s={s} rows={[...outgoing].reverse()} actions={(x) => x.status === 1 ? <TxButton tone="danger" onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "cancelShipment", args: [x.id, b32("CANCELLED")], label: "Cancel shipment" })}>Cancel</TxButton> : null} />
    </Card>
  );
}

// ================================================================== buyer: place orders, receive deliveries

function BuyerPanel({ s, me }: { s: Snapshot; me: Address }) {
  const { write, chainId, toast } = useSession();
  const L = s.deployment.contracts.logistics;
  const sellers = [...s.actors.values()].filter((a) => a.status === 2 && SELLERS.includes(a.actorType) && a.address.toLowerCase() !== me.toLowerCase());
  const products = [...s.products.values()].filter((p) => p.status === 2);
  const [seller, setSeller] = useState("");
  const [prod, setProd] = useState("");
  const [qty, setQty] = useState(10);
  const [code, setCode] = useState("");
  const mine = s.orders.filter((o) => o.buyer.toLowerCase() === me.toLowerCase());
  const inbound = s.shipments.filter((x) => x.to.toLowerCase() === me.toLowerCase());

  const deliverWith = async (text: string) => {
    try {
      const h = decodeHandover(text);
      await write({ address: L, abi: pharmaLogisticsAbi, functionName: "deliver", args: [h.shipmentId, h.report, h.signature], label: `Receive shipment ${h.shipmentId}` });
    } catch (e) {
      toast({ kind: "err", text: `Invalid handover code: ${(e as Error).message}` });
    }
  };

  // Local demo convenience: the (unlocked) demo carrier signs a nominal transit report for us.
  const demoHandover = async (shipmentId: bigint, carrier: Address, dispatchedAt: bigint) => {
    const now = (await chainNow(chainId)) - 1;
    const r = makeReport({ start: Number(dispatchedAt), end: now, minC: 3.4, maxC: 6.2, rhPct: 50, excursion: 0, indicators: 0, evidence: `carrier logger shipment ${shipmentId}` });
    const w = createWalletClient({ chain: foundry, transport: http(CHAINS[chainId].rpc), account: carrier });
    const sig = await w.signTypedData(handoverTypedData(chainId, L, shipmentId, r, me) as never);
    await deliverWith(encodeHandover(shipmentId, r, sig));
  };

  return (
    <Card title="Purchasing & receiving" className="span3">
      <div className="form">
        <Field label="Supplier"><select value={seller} onChange={(e) => setSeller(e.target.value)}><option value="">—</option>{sellers.map((a) => <option key={a.address} value={a.address}>{nm(s, a.address)} ({ACTOR_TYPES[a.actorType]})</option>)}</select></Field>
        <Field label="Product"><select value={prod} onChange={(e) => setProd(e.target.value)}><option value="">—</option>{products.map((p) => <option key={p.gtin.toString()} value={p.gtin.toString()}>{p.name}</option>)}</select></Field>
        <Field label="Quantity"><input type="number" min={1} value={qty} onChange={(e) => setQty(Number(e.target.value))} /></Field>
        <TxButton onClick={() => seller && prod && write({ address: L, abi: pharmaLogisticsAbi, functionName: "placeOrder", args: [seller, [BigInt(prod)], [BigInt(qty)], BigInt(Math.floor(Date.now() / 1000) + 3 * 86400 + 600), keccak256(toBytes("framework-contract-2026"))], label: "Place order" })}>Place order</TxButton>
      </div>
      <h3>Incoming shipments</h3>
      <ShipmentsTable
        s={s}
        rows={[...inbound].reverse()}
        actions={(x) =>
          x.status === 1 ? (
            <>
              {chainId === foundry.id && <TxButton onClick={() => demoHandover(x.id, x.carrier, x.dispatchedAt)}>Receive (demo carrier signs)</TxButton>}
              <TxButton tone="danger" onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "rejectDelivery", args: [x.id, b32("DAMAGED")], label: "Refuse delivery" })}>Refuse</TxButton>
            </>
          ) : null
        }
      />
      <div className="form">
        <Field label="Handover code from the carrier" hint="Shown by the carrier's app as a QR / NFC tag; contains the signed transit report."><textarea rows={2} value={code} onChange={(e) => setCode(e.target.value)} placeholder="PCH1:…" /></Field>
        <TxButton onClick={() => deliverWith(code)}>Accept delivery with this code</TxButton>
      </div>
      <h3>My orders</h3>
      <OrdersTable s={s} rows={[...mine].reverse()} actions={(o) => o.status === 1 ? <TxButton tone="danger" onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "cancelOrder", args: [o.id, b32("NOT_NEEDED")], label: "Cancel order" })}>Cancel</TxButton> : null} />
    </Card>
  );
}

// ================================================================== carrier

function CarrierPanel({ s, me }: { s: Snapshot; me: Address }) {
  const { write, signTyped, chainId } = useSession();
  const L = s.deployment.contracts.logistics;
  const mine = s.shipments.filter((x) => x.carrier.toLowerCase() === me.toLowerCase());
  const active = mine.filter((x) => x.status === 1);
  const [sel, setSel] = useState(active[0]?.id.toString() ?? "");
  const [gln, setGln] = useState("6110000000005");
  const [out, setOut] = useState<{ code: string; qr: string } | null>(null);
  const shp = active.find((x) => x.id.toString() === sel) ?? active[0];
  const sign = async (r: Report) => {
    if (!shp) return;
    const sig = await signTyped(handoverTypedData(chainId, L, shp.id, { ...r, periodStart: shp.dispatchedAt }, shp.to) as never);
    if (!sig) return;
    const code = encodeHandover(shp.id, { ...r, periodStart: shp.dispatchedAt }, sig);
    setOut({ code, qr: await QRCode.toDataURL(code, { margin: 1, width: 280 }) });
  };
  return (
    <Card title="My transport assignments" className="span3">
      <ShipmentsTable s={s} rows={[...mine].reverse()} />
      {active.length === 0 ? <Empty>No shipment in transit.</Empty> : (
        <>
          <div className="form">
            <Field label="Shipment"><select value={sel} onChange={(e) => setSel(e.target.value)}>{active.map((x) => <option key={x.id.toString()} value={x.id.toString()}>#{x.id.toString()} to {nm(s, x.to)}</option>)}</select></Field>
            <Field label="Checkpoint GLN"><input value={gln} onChange={(e) => setGln(e.target.value)} /></Field>
            <TxButton onClick={() => shp && write({ address: L, abi: pharmaLogisticsAbi, functionName: "checkpoint", args: [shp.id, BigInt(gln), keccak256(toBytes(`scan-${Date.now()}`))], label: "Checkpoint" })}>Scan checkpoint</TxButton>
          </div>
          <Collapse title="Handover at delivery: sign the transit report (EIP-712)" open>
            <ConditionForm onSubmit={sign} submitLabel="Sign handover (no gas)" hours={2} />
            {out && (
              <div className="handover">
                <img src={out.qr} alt="handover QR" />
                <div>
                  <p>Show this QR to the receiver, or send the code. It proves that you handed over these goods with this transit evidence.</p>
                  <textarea readOnly rows={4} value={out.code} onFocus={(e) => e.currentTarget.select()} />
                </div>
              </div>
            )}
          </Collapse>
        </>
      )}
    </Card>
  );
}

// ================================================================== dispensing & disposal

function DispensePanel({ s, me, batches }: { s: Snapshot; me: Address; batches: BatchRow[] }) {
  const { write } = useSession();
  const [batch, setBatch] = useState("");
  const [idx, setIdx] = useState(0);
  const [qty, setQty] = useState(1);
  const b = batches.find((x) => x.id.toString() === batch) ?? batches[0];
  const m = b ? manifestFor(s, b.id) : undefined;
  const serialized = b && b.serialRoot !== "0x" + "0".repeat(64);
  const dispense = () => {
    if (!b || !m) return;
    const { hash, proof } = proofFromManifest(m, idx);
    return write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "dispense", args: [b.id, BigInt(idx), hash, proof], label: `Dispense box #${idx}` });
  };
  void me;
  return (
    <Card title="Dispense to patients / care units" className="span3">
      {batches.length === 0 ? <Empty>No stock.</Empty> : (
        <div className="form">
          <Field label="Batch"><BatchSelect s={s} value={b?.id.toString() ?? ""} onChange={setBatch} rows={batches} /></Field>
          {serialized ? (
            <>
              <Field label="Box (serial)" hint={m ? "Scanned from the box DataMatrix" : "No serial manifest available in this browser"}>
                <select value={idx} onChange={(e) => setIdx(Number(e.target.value))}>{m?.serials.map((sn, i) => <option key={sn} value={i}>#{i} {sn}</option>)}</select>
              </Field>
              <TxButton onClick={dispense}>Dispense unit</TxButton>
            </>
          ) : (
            <>
              <Field label="Units"><input type="number" min={1} value={qty} onChange={(e) => setQty(Number(e.target.value))} /></Field>
              <TxButton onClick={() => b && write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "dispenseBulk", args: [b.id, BigInt(qty)], label: "Dispense" })}>Dispense units</TxButton>
            </>
          )}
        </div>
      )}
    </Card>
  );
}

function DisposalPanel({ s, batches }: { s: Snapshot; batches: BatchRow[] }) {
  const { write } = useSession();
  const [batch, setBatch] = useState("");
  const [qty, setQty] = useState(1);
  return (
    <Card title="Certified destruction" className="span3">
      {batches.length === 0 ? <Empty>No units received for destruction.</Empty> : (
        <div className="form">
          <Field label="Batch"><BatchSelect s={s} value={batch} onChange={setBatch} rows={batches} /></Field>
          <Field label="Units"><input type="number" min={1} value={qty} onChange={(e) => setQty(Number(e.target.value))} /></Field>
          <TxButton tone="danger" onClick={() => write({ address: s.deployment.contracts.batch, abi: pharmaBatchAbi, functionName: "destroy", args: [BigInt(batch || batches[0].id), BigInt(qty), keccak256(toBytes(`destruction-cert-${Date.now()}`))], label: "Destroy" })}>Destroy and certify</TxButton>
        </div>
      )}
    </Card>
  );
}

// ================================================================== planning: policies, reorder signals, plans

function PolicyPanel({ s, me, batches }: { s: Snapshot; me: Address; batches: BatchRow[] }) {
  const { write } = useSession();
  const L = s.deployment.contracts.logistics;
  const products = useMemo(() => [...s.products.values()].filter((p) => p.status === 2), [s]);
  const [prod, setProd] = useState(products[0]?.gtin.toString() ?? "");
  const [t, setT] = useState(2);
  const [sm, setSm] = useState(5);
  const [S, setS] = useState(20);
  const [Q, setQ] = useState(15);
  const [R, setR] = useState(7);
  const [lt, setLt] = useState(3);
  const [ss, setSs] = useState(3);
  const ids = batches.filter((b) => b.gtin.toString() === prod).map((b) => b.id).sort((a, b) => (a < b ? -1 : 1));
  return (
    <Card title="Replenishment policy (parameters from the pharmaopt optimizer)" className="span3">
      <div className="form">
        <Field label="Product"><select value={prod} onChange={(e) => setProd(e.target.value)}>{products.map((p) => <option key={p.gtin.toString()} value={p.gtin.toString()}>{p.name}</option>)}</select></Field>
        <Field label="Policy"><select value={t} onChange={(e) => setT(Number(e.target.value))}><option value={1}>(s, Q)</option><option value={2}>(s, S)</option><option value={3}>(R, S)</option></select></Field>
        <Field label="s"><input type="number" value={sm} onChange={(e) => setSm(Number(e.target.value))} /></Field>
        <Field label="S"><input type="number" value={S} onChange={(e) => setS(Number(e.target.value))} /></Field>
        <Field label="Q"><input type="number" value={Q} onChange={(e) => setQ(Number(e.target.value))} /></Field>
        <Field label="R (days)"><input type="number" value={R} onChange={(e) => setR(Number(e.target.value))} /></Field>
        <Field label="Lead time (d)"><input type="number" value={lt} onChange={(e) => setLt(Number(e.target.value))} /></Field>
        <Field label="Safety stock"><input type="number" value={ss} onChange={(e) => setSs(Number(e.target.value))} /></Field>
      </div>
      <TxButton onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "setPolicy", args: [BigInt(prod), { policyType: t, reorderPoint: BigInt(sm), orderUpTo: BigInt(S), orderQuantity: BigInt(Q), reviewPeriodDays: R, leadTimeDays: lt, safetyStock: BigInt(ss), modelHash: keccak256(toBytes(`pharmaopt:${t}:${prod}`)) }], label: "Set policy" })}>Publish policy</TxButton>{" "}
      <TxButton onClick={() => write({ address: L, abi: pharmaLogisticsAbi, functionName: "signalReorder", args: [me, BigInt(prod), ids], label: "Check reorder point" })}>Check my position & signal reorder</TxButton>
      <p className="muted small">Inventory position = available units of my lots of this product ({ids.length}) + units in transit to me. The signal is advisory; central supply turns signals into a committed plan.</p>
    </Card>
  );
}

function PlannerPanel({ s }: { s: Snapshot }) {
  const { write } = useSession();
  const [plan, setPlan] = useState('{"type":"routing","date":"2026-12-09","routes":[["Regional warehouse Casablanca","CHU Ibn Rochd","Pharmacie Al Amal"]],"solver":"ALNS","cost_mad":1145.37}');
  const [type, setType] = useState(2);
  const [days, setDays] = useState(2);
  const signals = s.events.filter((e) => e.eventName === "ReorderSignal").slice(-10).reverse();
  return (
    <>
      <Card title="Commit an optimization plan" className="span2">
        <p className="muted small">Paste the plan produced by <code>pharmaopt</code> (routes, quantities). Its keccak-256 hash goes on-chain; shipments that execute it reference the hash, so plan vs. execution can be audited.</p>
        <textarea rows={5} value={plan} onChange={(e) => setPlan(e.target.value)} />
        <div className="form">
          <Field label="Type"><select value={type} onChange={(e) => setType(Number(e.target.value))}>{PLAN_TYPE.map((n, i) => (i ? <option key={i} value={i}>{n}</option> : null))}</select></Field>
          <Field label="Valid (days)"><input type="number" value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
          <div className="muted small">hash <code>{keccak256(toBytes(plan)).slice(0, 18)}…</code></div>
          <TxButton onClick={() => { const now = BigInt(Math.floor(Date.now() / 1000)); return write({ address: s.deployment.contracts.logistics, abi: pharmaLogisticsAbi, functionName: "commitPlan", args: [keccak256(toBytes(plan)), type, now, now + BigInt(days * 86400), "ipfs://pending"], label: "Commit plan" }); }}>Commit plan hash</TxButton>
        </div>
      </Card>
      <Card title="Reorder signals across the network" className="span1">
        {signals.length === 0 ? <Empty>No signals.</Empty> : signals.map((e) => (
          <div key={`${e.txHash}${e.logIndex}`} className="small row">
            <Who s={s} a={e.args.holder} link={false} compact />: {s.products.get(e.args.gtin)?.name ?? gtin(e.args.gtin)}, suggested {String(e.args.suggestedQuantity)} units <Badge tone="amber">position {String(e.args.position)}</Badge>
          </div>
        ))}
      </Card>
    </>
  );
}

// ================================================================== shared

function BatchSelect({ s, value, onChange, rows }: { s: Snapshot; value: string; onChange: (v: string) => void; rows: BatchRow[] }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option>
      {rows.map((b) => <option key={b.id.toString()} value={b.id.toString()}>{s.products.get(b.gtin)?.name ?? gtin(b.gtin)} · {b.lot}</option>)}
    </select>
  );
}

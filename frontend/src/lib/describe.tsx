import type { ReactNode } from "react";
import { BatchLink, Who } from "../components/ui";
import type { Ev, Snapshot } from "./data";
import { ACTOR_STATUS, ACTOR_TYPES, ORDER_STATUS, PLAN_TYPE, POLICY_TYPE, PRODUCT_STATUS, SHIPMENT_STATUS, reason, shortHash, tempC } from "./format";

const ZERO = "0x0000000000000000000000000000000000000000";
const ZERO32 = "0x" + "0".repeat(64);

type Tone = "green" | "red" | "amber" | "blue" | "grey";
export interface Described { code: string; tone: Tone; text: ReactNode }

/** Register entry for an event: a short code (as in a pharmacy register) and a plain sentence. */
export function describe(e: Ev, s: Snapshot): Described | null {
  const a = e.args;
  const B = (id: bigint) => <BatchLink id={id} s={s} />;
  const W = (x: string) => <Who s={s} a={x} link={false} compact />;
  const P = (g: bigint) => s.products.get(g)?.name ?? String(g);
  const r = (code: string, tone: Tone, text: ReactNode): Described => ({ code, tone, text });
  switch (e.eventName) {
    case "ActorRegistered":
      return r("LICENCE", "blue", <>{W(a.account)} licensed as {ACTOR_TYPES[a.actorType].toLowerCase()}, GLN {String(a.gln)}</>);
    case "RegistrationRequested":
      return r("APPLICATION", "grey", <>{W(a.account)} applied for a licence as {ACTOR_TYPES[a.actorType].toLowerCase()}</>);
    case "ActorStatusChanged":
      return r("LICENCE", a.status === 2 ? "green" : "red", <>{W(a.account)}: licence {ACTOR_STATUS[a.status].toLowerCase()}</>);
    case "ProductRegistered":
      return r("DOSSIER", "grey", <>{a.name} filed for marketing authorisation by {W(a.manufacturer)}</>);
    case "ProductStatusChanged":
      return r("AUTHORISATION", a.status === 2 ? "green" : "amber", <>{P(a.gtin)}: {PRODUCT_STATUS[a.status].toLowerCase()}</>);
    case "BatchCreated":
      return r("MANUFACTURE", "blue", <>{B(a.batchId)}: {String(a.quantity)} units, held pending QC release{a.serialRoot !== ZERO32 ? ", serialised" : ""}{a.imported ? ", imported" : ""}</>);
    case "QcDecision":
      return r("QC", a.released ? "green" : "red", <>{B(a.batchId)} {a.released ? "released" : "rejected"} by {W(a.lab)}</>);
    case "CustomsCleared":
      return r("CUSTOMS", "green", <>{B(a.batchId)} cleared for import</>);
    case "Quarantined":
      return r("QUARANTINE", "red", <>{B(a.batchId)} placed in quarantine: {reason(a.reason)}</>);
    case "Recalled":
      return r("RECALL", "red", <>{B(a.batchId)} recalled: {reason(a.reason)}</>);
    case "TransferSingle":
      if (a.from === ZERO || a.to === ZERO) return null;
      return r("CUSTODY", "grey", <>{String(a.value)} × {B(a.id)}, {W(a.from)} to {W(a.to)}</>);
    case "ConditionRecorded": {
      const c = a.report;
      return r(
        "CONDITIONS", a.breached ? "red" : "grey",
        <>{W(a.holder)}, {B(a.batchId)}: {tempC(c.minTempCx100)} to {tempC(c.maxTempCx100)}, {c.excursionMinutes} min out of range, budget used {a.torUsedMinutes} min{a.breached ? "; units blocked" : ""}</>,
      );
    }
    case "ConditionBreach":
      return r("BREACH", "red", <>{B(a.batchId)} at {W(a.holder)}: {reason(a.reason).toLowerCase().replace(/_/g, " ")}</>);
    case "ConditionBreachCleared":
      return r("CLEARED", "green", <>{B(a.batchId)} at {W(a.holder)} cleared after investigation</>);
    case "Dispensed":
      return r("DISPENSE", "green", <>Unit {String(a.serialIndex)} of {B(a.batchId)} dispensed by {W(a.dispenser)}</>);
    case "DispensedBulk":
      return r("DISPENSE", "green", <>{String(a.amount)} units of {B(a.batchId)} issued by {W(a.dispenser)}</>);
    case "SerialCloneAlert":
      return r("CLONE", "red", <>Unit {String(a.serialIndex)} of {B(a.batchId)} presented a second time, at {W(a.scannedBy)}</>);
    case "Destroyed":
      return r("DESTRUCTION", "amber", <>{String(a.amount)} units of {B(a.batchId)} destroyed by {W(a.by)}</>);
    case "OrderPlaced":
      return r("ORDER", "blue", <>No. {String(a.orderId)}, {W(a.buyer)} from {W(a.seller)}</>);
    case "OrderStatusChanged":
      return r("ORDER", a.status === 3 || a.status === 4 ? "red" : "grey", <>No. {String(a.orderId)} {ORDER_STATUS[a.status].toLowerCase()}{reason(a.reason) ? `: ${reason(a.reason)}` : ""}</>);
    case "ShipmentDispatched":
      return r("DISPATCH", "blue", <>Consignment {String(a.shipmentId)}, {W(a.from)} to {W(a.to)}, carrier {W(a.carrier)}{a.planHash !== ZERO32 ? ", under a committed plan" : ""}</>);
    case "ShipmentCheckpoint":
      return r("CHECKPOINT", "grey", <>Consignment {String(a.shipmentId)} scanned at GLN {String(a.gln)}</>);
    case "ShipmentDelivered":
      return r("HANDOVER", a.custodyGap ? "red" : "green", <>Consignment {String(a.shipmentId)} received against the carrier's signed transit record{a.custodyGap ? "; custody gap in the cold chain" : ""}</>);
    case "ShipmentClosed":
      return r("CONSIGNMENT", "amber", <>Consignment {String(a.shipmentId)} {SHIPMENT_STATUS[a.status].toLowerCase()}: {reason(a.reason)}</>);
    case "PolicySet":
      return r("POLICY", "grey", <>{W(a.holder)}, {P(a.gtin)}: {POLICY_TYPE[a.policy.policyType]} with s = {String(a.policy.reorderPoint)}, S = {String(a.policy.orderUpTo)}, safety stock {String(a.policy.safetyStock)}</>);
    case "ReorderSignal":
      return r("REORDER", "amber", <>{W(a.holder)}, {P(a.gtin)}: position {String(a.position)}, suggested order {String(a.suggestedQuantity)}</>);
    case "PlanCommitted":
      return r("PLAN", "blue", <>{PLAN_TYPE[a.planType]} plan <code>{shortHash(a.planHash)}</code> committed by {W(a.planner)}</>);
    default:
      return null;
  }
}

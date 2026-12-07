import type { ReactNode } from "react";
import { BatchLink, Who } from "../components/ui";
import type { Ev, Snapshot } from "./data";
import { ACTOR_STATUS, ACTOR_TYPES, ORDER_STATUS, PLAN_TYPE, POLICY_TYPE, PRODUCT_STATUS, SHIPMENT_STATUS, reason, shortHash, tempC } from "./format";

const ZERO = "0x0000000000000000000000000000000000000000";

/** Human-readable sentence for an event; `tone` drives the colour in timelines. */
export function describe(e: Ev, s: Snapshot): { text: ReactNode; tone: "green" | "red" | "amber" | "blue" | "grey"; icon: string } | null {
  const a = e.args;
  const B = (id: bigint) => <BatchLink id={id} s={s} />;
  const W = (x: string) => <Who s={s} a={x} link={false} />;
  const P = (g: bigint) => s.products.get(g)?.name ?? String(g);
  switch (e.eventName) {
    case "ActorRegistered":
      return { icon: "🪪", tone: "blue", text: <>{W(a.account)} licensed as <b>{ACTOR_TYPES[a.actorType]}</b> (GLN {String(a.gln)})</> };
    case "RegistrationRequested":
      return { icon: "📝", tone: "grey", text: <>{W(a.account)} requested registration as {ACTOR_TYPES[a.actorType]}</> };
    case "ActorStatusChanged":
      return { icon: "🪪", tone: a.status === 2 ? "green" : "red", text: <>{W(a.account)} is now {ACTOR_STATUS[a.status]}</> };
    case "ProductRegistered":
      return { icon: "💊", tone: "grey", text: <>Product <b>{a.name}</b> registered by {W(a.manufacturer)}</> };
    case "ProductStatusChanged":
      return { icon: "💊", tone: a.status === 2 ? "green" : "amber", text: <>{P(a.gtin)}: marketing status {PRODUCT_STATUS[a.status]}</> };
    case "BatchCreated":
      return { icon: "🏭", tone: "blue", text: <>Batch {B(a.batchId)} manufactured — {String(a.quantity)} units{a.serialRoot !== "0x" + "0".repeat(64) ? ", serialized" : ""}{a.imported ? ", imported" : ""}</> };
    case "QcDecision":
      return { icon: "🧪", tone: a.released ? "green" : "red", text: <>QC {a.released ? "released" : "rejected"} {B(a.batchId)} ({W(a.lab)})</> };
    case "CustomsCleared":
      return { icon: "🛃", tone: "green", text: <>{B(a.batchId)} cleared by customs</> };
    case "Quarantined":
      return { icon: "⛔", tone: "red", text: <>{B(a.batchId)} quarantined — {reason(a.reason)}</> };
    case "Recalled":
      return { icon: "🚨", tone: "red", text: <>RECALL of {B(a.batchId)} — {reason(a.reason)}</> };
    case "TransferSingle":
      if (a.from === ZERO || a.to === ZERO) return null;
      return { icon: "📦", tone: "grey", text: <>{String(a.value)} × {B(a.id)} moved {W(a.from)} → {W(a.to)}</> };
    case "ConditionRecorded": {
      const r = a.report;
      return {
        icon: "🌡️", tone: a.breached ? "red" : "green",
        text: <>Storage evidence at {W(a.holder)} for {B(a.batchId)}: {tempC(r.minTempCx100)} … {tempC(r.maxTempCx100)}, excursion {r.excursionMinutes} min (TOR used {a.torUsedMinutes} min){a.breached ? " — BREACHED" : ""}</>,
      };
    }
    case "ConditionBreach":
      return { icon: "🔥", tone: "red", text: <>Condition breach at {W(a.holder)} for {B(a.batchId)} — {reason(a.reason)}</> };
    case "ConditionBreachCleared":
      return { icon: "✅", tone: "green", text: <>Breach cleared for {W(a.holder)} on {B(a.batchId)}</> };
    case "Dispensed":
      return { icon: "🧑‍⚕️", tone: "green", text: <>Box #{String(a.serialIndex)} of {B(a.batchId)} dispensed to a patient by {W(a.dispenser)}</> };
    case "DispensedBulk":
      return { icon: "🧑‍⚕️", tone: "green", text: <>{String(a.amount)} units of {B(a.batchId)} issued by {W(a.dispenser)}</> };
    case "SerialCloneAlert":
      return { icon: "🕵️", tone: "red", text: <>CLONE ALERT: box #{String(a.serialIndex)} of {B(a.batchId)} scanned again by {W(a.scannedBy)}</> };
    case "Destroyed":
      return { icon: "🗑️", tone: "amber", text: <>{String(a.amount)} units of {B(a.batchId)} destroyed by {W(a.by)}</> };
    case "OrderPlaced":
      return { icon: "🧾", tone: "blue", text: <>Order #{String(a.orderId)}: {W(a.buyer)} → {W(a.seller)}</> };
    case "OrderStatusChanged":
      return { icon: "🧾", tone: a.status === 3 || a.status === 4 ? "red" : "grey", text: <>Order #{String(a.orderId)} {ORDER_STATUS[a.status].toLowerCase()}{reason(a.reason) ? ` — ${reason(a.reason)}` : ""}</> };
    case "ShipmentDispatched":
      return { icon: "🚚", tone: "blue", text: <>Shipment #{String(a.shipmentId)} dispatched {W(a.from)} → {W(a.to)} with {W(a.carrier)}{a.planHash !== "0x" + "0".repeat(64) ? " (executes a committed plan)" : ""}</> };
    case "ShipmentCheckpoint":
      return { icon: "📍", tone: "grey", text: <>Shipment #{String(a.shipmentId)} checkpoint scanned at GLN {String(a.gln)}</> };
    case "ShipmentDelivered":
      return { icon: "🤝", tone: a.custodyGap ? "red" : "green", text: <>Shipment #{String(a.shipmentId)} delivered with carrier-signed transit evidence{a.custodyGap ? " — CUSTODY GAP" : ""}</> };
    case "ShipmentClosed":
      return { icon: "🚚", tone: "amber", text: <>Shipment #{String(a.shipmentId)} {SHIPMENT_STATUS[a.status].toLowerCase()} — {reason(a.reason)}</> };
    case "PolicySet":
      return { icon: "📐", tone: "grey", text: <>{W(a.holder)} set a {POLICY_TYPE[a.policy.policyType]} policy for {P(a.gtin)} (s={String(a.policy.reorderPoint)}, S={String(a.policy.orderUpTo)}, Q={String(a.policy.orderQuantity)})</> };
    case "ReorderSignal":
      return { icon: "🔔", tone: "amber", text: <>Reorder signal: {W(a.holder)} at position {String(a.position)} for {P(a.gtin)} → suggest {String(a.suggestedQuantity)} units</> };
    case "PlanCommitted":
      return { icon: "🗺️", tone: "blue", text: <>{PLAN_TYPE[a.planType]} plan {shortHash(a.planHash)} committed by {W(a.planner)}</> };
    default:
      return null;
  }
}

import { encodeAbiParameters, keccak256, toBytes, type Address, type Hex } from "viem";

/** ConditionReport as encoded on-chain (all static fields -> abi.encode(struct) == tuple encoding). */
export interface Report {
  periodStart: bigint; periodEnd: bigint; minTempCx100: number; maxTempCx100: number; mktCx100: number;
  maxRhBp: number; excursionMinutes: number; indicatorFlags: number; evidenceHash: Hex;
}

export const reportComponents = [
  { name: "periodStart", type: "uint64" }, { name: "periodEnd", type: "uint64" }, { name: "minTempCx100", type: "int32" },
  { name: "maxTempCx100", type: "int32" }, { name: "mktCx100", type: "int32" }, { name: "maxRhBp", type: "uint16" },
  { name: "excursionMinutes", type: "uint32" }, { name: "indicatorFlags", type: "uint16" }, { name: "evidenceHash", type: "bytes32" },
] as const;

export const reportHash = (r: Report): Hex => keccak256(encodeAbiParameters([{ type: "tuple", components: reportComponents }], [r]));

export function handoverTypedData(chainId: number, logistics: Address, shipmentId: bigint, r: Report, receiver: Address) {
  return {
    domain: { name: "PharmaChain Logistics", version: "1", chainId, verifyingContract: logistics },
    types: { Handover: [{ name: "shipmentId", type: "uint256" }, { name: "reportHash", type: "bytes32" }, { name: "receiver", type: "address" }] },
    primaryType: "Handover",
    message: { shipmentId, reportHash: reportHash(r), receiver },
  };
}

/** Handover code shown by the carrier (QR / NFC / copy-paste) and entered by the receiver. */
export interface HandoverCode { v: 1; shipmentId: string; report: Record<string, string | number>; signature: Hex }

export function encodeHandover(shipmentId: bigint, r: Report, signature: Hex): string {
  const code: HandoverCode = {
    v: 1, shipmentId: shipmentId.toString(), signature,
    report: { ...r, periodStart: r.periodStart.toString(), periodEnd: r.periodEnd.toString() },
  };
  return "PCH1:" + btoa(JSON.stringify(code));
}

export function decodeHandover(text: string): { shipmentId: bigint; report: Report; signature: Hex } {
  const raw = text.trim().replace(/^PCH1:/, "");
  const c = JSON.parse(atob(raw)) as HandoverCode;
  const r = c.report;
  return {
    shipmentId: BigInt(c.shipmentId),
    signature: c.signature,
    report: {
      periodStart: BigInt(r.periodStart), periodEnd: BigInt(r.periodEnd), minTempCx100: Number(r.minTempCx100),
      maxTempCx100: Number(r.maxTempCx100), mktCx100: Number(r.mktCx100), maxRhBp: Number(r.maxRhBp),
      excursionMinutes: Number(r.excursionMinutes), indicatorFlags: Number(r.indicatorFlags), evidenceHash: r.evidenceHash as Hex,
    },
  };
}

/** Build a report from form values (°C, %RH) and a free-text evidence reference (logger dump id, photo refs). */
export function makeReport(p: { start: number; end: number; minC: number; maxC: number; mktC?: number; rhPct: number; excursion: number; indicators: number; evidence: string }): Report {
  return {
    periodStart: BigInt(Math.floor(p.start)), periodEnd: BigInt(Math.floor(p.end)),
    minTempCx100: Math.round(p.minC * 100), maxTempCx100: Math.round(p.maxC * 100),
    mktCx100: Math.round((p.mktC ?? (p.minC + p.maxC) / 2) * 100), maxRhBp: Math.round(p.rhPct * 100),
    excursionMinutes: Math.max(0, Math.round(p.excursion)), indicatorFlags: p.indicators,
    evidenceHash: keccak256(toBytes(p.evidence || "no-evidence")),
  };
}

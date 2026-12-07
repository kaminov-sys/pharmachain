import { encodeAbiParameters, keccak256, type Hex } from "viem";
import type { Snapshot } from "./data";
import { manifestFor } from "./manifests";

export interface ScanTarget { chainId?: number; batchId: bigint; index: number; serial: string; proof?: Hex[] }

/** batchId = keccak256(abi.encode(uint64 gtin, string lot)) — mirrors PharmaBatch.batchIdOf. */
export function batchIdOf(gtin: bigint, lot: string): bigint {
  return BigInt(keccak256(encodeAbiParameters([{ type: "uint64" }, { type: "string" }], [gtin, lot])));
}

/** Parse GS1 element strings: "(01)…(10)…(21)…" human-readable form, or raw DataMatrix with FNC1/GS separators. */
export function parseGs1(raw: string): { gtin?: string; lot?: string; serial?: string; expiry?: string } | null {
  const out: Record<string, string> = {};
  const human = raw.match(/\((\d{2,4})\)([^(]*)/g);
  if (human) {
    for (const part of human) {
      const m = part.match(/\((\d{2,4})\)(.*)/);
      if (m) out[m[1]] = m[2].trim();
    }
  } else {
    let s = raw.replace(/^\]d2|^\]Q3/, "");
    const GS = String.fromCharCode(29);
    while (s.length) {
      const ai = s.slice(0, 2);
      if (ai === "01") { out["01"] = s.slice(2, 16); s = s.slice(16); }
      else if (ai === "17") { out["17"] = s.slice(2, 8); s = s.slice(8); }
      else if (ai === "10" || ai === "21") {
        const end = s.indexOf(GS, 2);
        out[ai] = end < 0 ? s.slice(2) : s.slice(2, end);
        s = end < 0 ? "" : s.slice(end + 1);
      } else break;
    }
  }
  if (!out["01"]) return null;
  return { gtin: out["01"], lot: out["10"], serial: out["21"], expiry: out["17"] };
}

/** Accepts a PharmaChain verify URL (QR), a GS1 code (DataMatrix), or an NDEF text record carrying either. */
export function parseScan(raw: string, s?: Snapshot): ScanTarget | null {
  const text = raw.trim();
  try {
    const u = new URL(text, window.location.origin);
    const b = u.searchParams.get("b");
    if (b) {
      const p = u.searchParams.get("p");
      return {
        chainId: Number(u.searchParams.get("c")) || undefined,
        batchId: BigInt(b),
        index: Number(u.searchParams.get("i") ?? 0),
        serial: u.searchParams.get("s") ?? "",
        proof: p ? (p.match(/.{64}/g) ?? []).map((h) => `0x${h}` as Hex) : undefined,
      };
    }
  } catch {
    /* not a URL */
  }
  const g = parseGs1(text);
  if (g?.gtin && g.lot && g.serial) {
    const batchId = batchIdOf(BigInt(g.gtin), g.lot);
    // the serial's index comes from the manufacturer's manifest (serial number strings are "<lot>/<serial>")
    const m = s ? manifestFor(s, batchId) : undefined;
    const full = g.serial.includes("/") ? g.serial : `${g.lot}/${g.serial}`;
    const index = m ? m.serials.indexOf(full) : -1;
    return { batchId, index: Math.max(index, 0), serial: full };
  }
  return null;
}

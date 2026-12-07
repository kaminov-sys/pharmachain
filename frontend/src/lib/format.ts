import { hexToString, type Hex } from "viem";

export const ACTOR_TYPES = [
  "None", "Regulator", "QC lab", "Customs", "API supplier", "Manufacturer", "Distributor / warehouse",
  "Central supply (DA)", "Carrier", "Hospital pharmacy", "Care unit", "Community pharmacy", "Payer",
  "Disposal contractor", "Auditor",
] as const;
export const ACTOR_STATUS = ["None", "Pending", "Active", "Suspended", "Revoked"] as const;
export const PRODUCT_STATUS = ["None", "Pending", "Approved", "Suspended", "Withdrawn"] as const;
export const BATCH_STATE = ["None", "Awaiting QC", "Released", "Rejected", "Quarantined"] as const;
export const STORAGE_CLASS = ["Unset", "Frozen (−25…−15 °C)", "Refrigerated (+2…+8 °C)", "Cool (+8…+15 °C)", "Controlled room (+15…+25 °C)", "Below +30 °C"] as const;
export const SEGREGATION = ["Standard", "Narcotic", "Cytotoxic", "Medical gas", "Radiopharmaceutical"] as const;
export const ORDER_STATUS = ["None", "Placed", "Accepted", "Rejected", "Cancelled", "Fulfilled"] as const;
export const SHIPMENT_STATUS = ["None", "In transit", "Delivered", "Rejected", "Cancelled"] as const;
export const POLICY_TYPE = ["None", "(s, Q)", "(s, S)", "(R, S)", "Newsvendor", "Lot-sizing plan"] as const;
export const PLAN_TYPE = ["None", "Replenishment", "Routing", "Transshipment", "Allocation"] as const;

export const CAPS: [number, string][] = [
  [1 << 0, "Frozen"], [1 << 1, "Refrigerated"], [1 << 2, "Cool"], [1 << 3, "Controlled room"], [1 << 4, "Below 30 °C"],
  [1 << 5, "Humidity control"], [1 << 6, "Light protection"], [1 << 7, "Narcotics"], [1 << 8, "Cytotoxic"],
  [1 << 9, "Medical gas"], [1 << 10, "Radiopharma"],
];
export const HANDLING: [number, string][] = [
  [1 << 0, "Do not freeze"], [1 << 1, "Protect from light"], [1 << 2, "Shock sensitive"], [1 << 3, "Keep upright"],
  [1 << 4, "Tamper seal"], [1 << 5, "Protect from humidity"], [1 << 6, "MKT limit"],
];
export const INDICATORS: [number, string][] = [
  [1 << 0, "Freeze indicator tripped"], [1 << 1, "TTI / VVM at discard point"], [1 << 2, "Humidity card tripped"],
  [1 << 3, "Shock indicator tripped"], [1 << 4, "Tamper seal broken"], [1 << 5, "Light exposure"], [1 << 6, "Wrong orientation"],
];

export const flagsToList = (v: number, table: [number, string][]) => table.filter(([b]) => (v & b) !== 0).map(([, s]) => s);

export const shortAddr = (a?: string) => (a ? `${a.slice(0, 6)}…${a.slice(-4)}` : "—");
export const shortHash = (h?: string) => (h ? `${h.slice(0, 10)}…${h.slice(-6)}` : "—");

export const tempC = (cx100: number | bigint) => `${(Number(cx100) / 100).toFixed(1)} °C`;
export const rh = (bp: number | bigint) => `${(Number(bp) / 100).toFixed(0)} %RH`;

export function date(ts?: number | bigint, withTime = false) {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  return withTime ? d.toLocaleString() : d.toLocaleDateString();
}

export function ago(ts?: number | bigint) {
  if (!ts) return "";
  const s = Math.floor(Date.now() / 1000) - Number(ts);
  if (s < 60) return `${Math.max(s, 0)} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** Decode short ASCII reasons stored as bytes32 ("RECALLED", "TEMP_HIGH"...). Falls back to the hex. */
export function reason(b?: Hex) {
  if (!b || /^0x0*$/.test(b)) return "";
  try {
    const s = hexToString(b, { size: 32 }).replace(/\0+$/, "");
    if (/^[\x20-\x7e]+$/.test(s)) return s;
  } catch {
    /* not text */
  }
  return shortHash(b);
}

export const gtin = (g: bigint | number) => String(g).padStart(14, "0");

/** Pretty-print a contract revert (custom error name + args) for toasts. */
export function errorText(e: unknown): string {
  const anyE = e as { shortMessage?: string; message?: string; cause?: { data?: { errorName?: string; args?: unknown[] } } };
  const data = anyE?.cause?.data;
  if (data?.errorName) {
    const args = (data.args ?? []).map((a) =>
      typeof a === "string" && a.startsWith("0x") && a.length === 66
        ? reason(a as Hex) || shortHash(a)
        : typeof a === "bigint" && a > 10n ** 18n
          ? `batch ${shortHash("0x" + a.toString(16).padStart(64, "0"))}`
          : String(a),
    );
    return `${data.errorName}(${args.join(", ")})`;
  }
  return anyE?.shortMessage || anyE?.message || String(e);
}

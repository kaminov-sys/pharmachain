import type { Hex } from "viem";
import type { Snapshot } from "./data";
import { proofFor, serialManifest } from "./merkle";

/** Serial manifest of a serialized batch: the list of serial numbers in index order. The manufacturer publishes it
 *  (IPFS in production; here: the deployment file for demo batches, browser storage for batches created in the UI).
 *  Only serial *hashes* go on-chain (as a Merkle root), so the chain never reveals unused serials. */
export interface Manifest { chainId: number; batchId: string; serials: string[] }

const KEY = "pc.manifests";

function stored(): Manifest[] {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
}

export function saveManifest(m: Manifest) {
  const all = stored().filter((x) => !(x.chainId === m.chainId && x.batchId === m.batchId));
  localStorage.setItem(KEY, JSON.stringify([...all, m]));
}

export function manifestFor(s: Snapshot, batchId: bigint): Manifest | undefined {
  if (s.deployment.batches.insulin === batchId.toString()) {
    return { chainId: s.chainId, batchId: batchId.toString(), serials: s.deployment.insulinSerials };
  }
  return stored().find((m) => m.chainId === s.chainId && m.batchId === batchId.toString());
}

/** Proof that serial `index` belongs to the batch's on-chain root. */
export function proofFromManifest(m: Manifest, index: number): { hash: Hex; proof: Hex[]; root: Hex } {
  const { hashes, levels, root } = serialManifest(BigInt(m.batchId), m.serials);
  return { hash: hashes[index], proof: proofFor(levels, index), root };
}

/** Compact verification payload printed in the box QR code (works without any manifest server):
 *  <origin>/verify?c=<chain>&b=<batchId>&i=<index>&s=<serial>&p=<proof nodes concatenated, hex> */
export function labelUrl(origin: string, chainId: number, m: Manifest, index: number) {
  const { proof } = proofFromManifest(m, index);
  const p = proof.map((h) => h.slice(2)).join("");
  return `${origin}/verify?c=${chainId}&b=${m.batchId}&i=${index}&s=${encodeURIComponent(m.serials[index])}&p=${p}`;
}

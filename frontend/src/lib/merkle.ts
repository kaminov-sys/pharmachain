import { encodeAbiParameters, keccak256, toBytes, concat, type Hex } from "viem";

/** serialHash = keccak256(utf8(serial number string)), as printed in the GS1 DataMatrix (AI 21). */
export const serialHash = (serial: string): Hex => keccak256(toBytes(serial));

/** Same leaf as PharmaBatch.serialLeaf (OpenZeppelin StandardMerkleTree double hashing). */
export function serialLeaf(batchId: bigint, index: bigint, hash: Hex): Hex {
  return keccak256(keccak256(encodeAbiParameters([{ type: "uint256" }, { type: "uint256" }, { type: "bytes32" }], [batchId, index, hash])));
}

const hashPair = (a: Hex, b: Hex): Hex => (BigInt(a) < BigInt(b) ? keccak256(concat([a, b])) : keccak256(concat([b, a])));

/** Merkle tree over leaves in index order with sorted pair hashing (OpenZeppelin MerkleProof). Odd nodes are
 *  carried up unchanged, so any number of serials works; for 2^k leaves it equals the on-chain seed script. */
export function buildTree(leaves: Hex[]): Hex[][] {
  const levels: Hex[][] = [leaves.slice()];
  while (levels[levels.length - 1].length > 1) {
    const prev = levels[levels.length - 1];
    const next: Hex[] = [];
    for (let i = 0; i < prev.length; i += 2) next.push(i + 1 < prev.length ? hashPair(prev[i], prev[i + 1]) : prev[i]);
    levels.push(next);
  }
  return levels;
}

export function proofFor(levels: Hex[][], index: number): Hex[] {
  const proof: Hex[] = [];
  for (let l = 0; l < levels.length - 1; l++) {
    const sib = index ^ 1;
    if (sib < levels[l].length) proof.push(levels[l][sib]);
    index = Math.floor(index / 2);
  }
  return proof;
}

export function serialManifest(batchId: bigint, serials: string[]) {
  const hashes = serials.map(serialHash);
  const levels = buildTree(hashes.map((h, i) => serialLeaf(batchId, BigInt(i), h)));
  return { root: levels[levels.length - 1][0], hashes, levels };
}

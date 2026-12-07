import { useQuery } from "@tanstack/react-query";
import { parseEventLogs, type Address, type Hex, type Log, type PublicClient } from "viem";
import { pharmaBatchAbi, pharmaLogisticsAbi, pharmaRegistryAbi } from "../generated/abis";
import { CHAINS, deploymentFor, publicClientFor } from "../config";
import type { Deployment } from "../generated/deployments";

/** Decoded event from any of the three contracts, with block time. */
export interface Ev {
  contract: "registry" | "batch" | "logistics";
  eventName: string;
  args: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  blockNumber: bigint;
  logIndex: number;
  txHash: Hex;
  time: number;
}

export interface ActorRow { address: Address; actorType: number; status: number; gln: bigint; licenceExpiry: bigint; capabilities: number; uri: string }
export interface ProductRow {
  gtin: bigint; manufacturer: Address; status: number; marketingAuthorization: Hex; name: string; uri: string;
  profile: {
    storageClass: number; segregation: number; minTempCx100: number; maxTempCx100: number; minExcursionTempCx100: number;
    maxExcursionTempCx100: number; mktLimitCx100: number; minRhBp: number; maxRhBp: number; torBudgetMinutes: number;
    shelfLifeLossPerTorMinute: number; inUseShelfLifeHours: number; deltaHJPerMol: number; handlingFlags: number;
  };
}
export interface BatchRow {
  id: bigint; gtin: bigint; manufacturer: Address; state: number; recalled: boolean; imported: boolean; customsCleared: boolean;
  manufacturingDate: bigint; labelExpiry: bigint; serialRoot: Hex; documentHash: Hex; lot: string;
  quantity: bigint; holders: Map<Address, bigint>; dispensed: bigint; destroyed: bigint;
}
export interface ShipmentRow {
  id: bigint; from: Address; to: Address; carrier: Address; status: number; dispatchedAt: bigint; closedAt: bigint;
  checkpoints: number; orderId: bigint; sscc: Hex; planHash: Hex; items: { batchId: bigint; gtin: bigint; amount: bigint }[];
}
export interface OrderRow {
  id: bigint; buyer: Address; seller: Address; status: number; createdAt: bigint; deliverBy: bigint; termsHash: Hex;
  lines: { gtin: bigint; quantity: bigint; shipped: bigint; delivered: bigint }[];
}

export interface Snapshot {
  chainId: number;
  deployment: Deployment;
  block: bigint;
  events: Ev[];
  actors: Map<Address, ActorRow>;
  products: Map<bigint, ProductRow>;
  batches: Map<bigint, BatchRow>;
  shipments: ShipmentRow[];
  orders: OrderRow[];
}

// ------------------------------------------------------------------ incremental log cache per chain

const logCache: Record<number, { to: bigint; events: Ev[]; times: Map<bigint, number> }> = {};
const CHUNK = 9_000n; // public RPCs cap eth_getLogs ranges

async function fetchEvents(client: PublicClient, chainId: number, d: Deployment, head: bigint): Promise<Ev[]> {
  const c = (logCache[chainId] ??= { to: BigInt(Math.max(0, d.deployBlock - 1)), events: [], times: new Map() });
  const addrs = [d.contracts.registry, d.contracts.batch, d.contracts.logistics];
  for (let from = c.to + 1n; from <= head; from += CHUNK) {
    const to = from + CHUNK - 1n > head ? head : from + CHUNK - 1n;
    const logs: Log[] = await client.getLogs({ address: addrs, fromBlock: from, toBlock: to });
    const decode = (abi: readonly unknown[], addr: Address, name: Ev["contract"]) =>
      parseEventLogs({ abi: abi as never, logs: logs.filter((l) => l.address.toLowerCase() === addr.toLowerCase()) }).map(
        (l: any) => ({ contract: name, eventName: l.eventName, args: l.args, blockNumber: l.blockNumber, logIndex: l.logIndex, txHash: l.transactionHash, time: 0 }) as Ev,
      );
    const evs = [
      ...decode(pharmaRegistryAbi, d.contracts.registry, "registry"),
      ...decode(pharmaBatchAbi, d.contracts.batch, "batch"),
      ...decode(pharmaLogisticsAbi, d.contracts.logistics, "logistics"),
    ];
    const blocks = [...new Set(evs.map((e) => e.blockNumber))].filter((b) => !c.times.has(b));
    await Promise.all(blocks.map(async (b) => c.times.set(b, Number((await client.getBlock({ blockNumber: b })).timestamp))));
    for (const e of evs) e.time = c.times.get(e.blockNumber) ?? 0;
    c.events.push(...evs);
    c.to = to;
  }
  c.events.sort((a, b) => (a.blockNumber === b.blockNumber ? a.logIndex - b.logIndex : Number(a.blockNumber - b.blockNumber)));
  return c.events;
}

async function load(chainId: number): Promise<Snapshot> {
  const d = deploymentFor(chainId);
  if (!d) throw new Error(`No PharmaChain deployment for chain ${chainId}`);
  const client = publicClientFor(chainId);
  const head = await client.getBlockNumber();
  const events = await fetchEvents(client, chainId, d, head);
  const read = <T,>(address: Address, abi: readonly unknown[], functionName: string, args: unknown[]) =>
    client.readContract({ address, abi: abi as never, functionName: functionName as never, args: args as never }) as Promise<T>;

  const actorAddrs = new Set<Address>();
  const gtins = new Set<bigint>();
  const batchIds = new Set<bigint>();
  const holders = new Map<bigint, Map<Address, bigint>>();
  const minted = new Map<bigint, bigint>();
  let maxShipment = 0n;
  let maxOrder = 0n;
  const ZERO = "0x0000000000000000000000000000000000000000";
  for (const e of events) {
    const a = e.args;
    if (e.eventName === "ActorRegistered" || e.eventName === "RegistrationRequested") actorAddrs.add(a.account);
    if (e.eventName === "ProductRegistered") gtins.add(a.gtin);
    if (e.eventName === "BatchCreated") batchIds.add(a.batchId);
    if (e.eventName === "ShipmentDispatched" && a.shipmentId > maxShipment) maxShipment = a.shipmentId;
    if (e.eventName === "OrderPlaced" && a.orderId > maxOrder) maxOrder = a.orderId;
    if (e.contract === "batch" && (e.eventName === "TransferSingle" || e.eventName === "TransferBatch")) {
      const ids: bigint[] = e.eventName === "TransferSingle" ? [a.id] : a.ids;
      const vals: bigint[] = e.eventName === "TransferSingle" ? [a.value] : a.values;
      ids.forEach((id, i) => {
        const h = holders.get(id) ?? new Map<Address, bigint>();
        if (a.from !== ZERO) h.set(a.from, (h.get(a.from) ?? 0n) - vals[i]);
        else minted.set(id, (minted.get(id) ?? 0n) + vals[i]);
        if (a.to !== ZERO) h.set(a.to, (h.get(a.to) ?? 0n) + vals[i]);
        holders.set(id, h);
      });
    }
  }

  const [actorList, productList, batchList, shipmentList, orderList] = await Promise.all([
    Promise.all([...actorAddrs].map(async (addr) => ({ address: addr, ...(await read<any>(d.contracts.registry, pharmaRegistryAbi, "getActor", [addr])) }) as ActorRow)),
    Promise.all([...gtins].map(async (g) => read<any>(d.contracts.registry, pharmaRegistryAbi, "getProduct", [g]) as Promise<ProductRow>)),
    Promise.all(
      [...batchIds].map(async (id) => {
        const [b, dispensed, destroyed] = await Promise.all([
          read<any>(d.contracts.batch, pharmaBatchAbi, "getBatch", [id]),
          read<bigint>(d.contracts.batch, pharmaBatchAbi, "dispensedOf", [id]),
          read<bigint>(d.contracts.batch, pharmaBatchAbi, "destroyedOf", [id]),
        ]);
        const h = new Map([...(holders.get(id) ?? new Map()).entries()].filter(([, v]) => v > 0n));
        return { id, ...b, quantity: minted.get(id) ?? 0n, holders: h, dispensed, destroyed } as BatchRow;
      }),
    ),
    Promise.all(
      Array.from({ length: Number(maxShipment) }, (_, i) => BigInt(i + 1)).map(async (id) => {
        const [s, items] = await read<any>(d.contracts.logistics, pharmaLogisticsAbi, "getShipment", [id]);
        return { id, ...s, items } as ShipmentRow;
      }),
    ),
    Promise.all(
      Array.from({ length: Number(maxOrder) }, (_, i) => BigInt(i + 1)).map(async (id) => {
        const [o, lines] = await read<any>(d.contracts.logistics, pharmaLogisticsAbi, "getOrder", [id]);
        return { id, ...o, lines } as OrderRow;
      }),
    ),
  ]);

  return {
    chainId, deployment: d, block: head, events,
    actors: new Map(actorList.map((a) => [a.address, a])),
    products: new Map(productList.map((p) => [p.gtin, p])),
    batches: new Map(batchList.map((b) => [b.id, b])),
    shipments: shipmentList, orders: orderList,
  };
}

export function useSnapshot(chainId: number) {
  return useQuery({
    queryKey: ["snapshot", chainId],
    queryFn: () => load(chainId),
    refetchInterval: CHAINS[chainId]?.pollMs ?? 5000,
    enabled: !!deploymentFor(chainId),
  });
}

/** Events concerning one batch (lifecycle, custody, conditions, shipments). */
export function batchEvents(s: Snapshot, id: bigint): Ev[] {
  const shipIds = new Set(s.events.filter((e) => e.eventName === "ShipmentItemAdded" && e.args.batchId === id).map((e) => e.args.shipmentId as bigint));
  return s.events.filter((e) => {
    const a = e.args;
    if (a.batchId === id || a.id === id) return true;
    if (e.eventName === "TransferBatch") return (a.ids as bigint[]).includes(id);
    if (a.shipmentId !== undefined && shipIds.has(a.shipmentId)) return e.eventName !== "ShipmentItemAdded";
    return false;
  });
}

export const actorName = (s: Snapshot | undefined, a?: string) => {
  if (!a) return "—";
  const d = s?.deployment.actors ?? {};
  const label = Object.entries(d).find(([, v]) => v.toLowerCase() === a.toLowerCase())?.[0];
  return label ? DEMO_LABELS[label] ?? label : undefined;
};

export const DEMO_LABELS: Record<string, string> = {
  regulator: "Regulator (DMP)", manufacturer: "Maghreb Pharma (manufacturer)", qcLab: "LNCM QC lab", customs: "Customs Casablanca",
  distributor: "Regional warehouse Casablanca", centralSupply: "Division of Supply (DA)", coldCarrier: "FrigoTrans (cold carrier)",
  hospital: "CHU Ibn Rochd pharmacy", pharmacy: "Pharmacie Al Amal", disposal: "EcoMed disposal",
};

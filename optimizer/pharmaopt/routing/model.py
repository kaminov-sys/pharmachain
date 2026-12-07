"""Heterogeneous-fleet VRP with time windows and cold-chain constraints (HF-VRPTW-CC).

Customers (hospitals, pharmacies) receive a volume of goods; part of it may be cold-chain
(+2..+8 C) and can only travel in refrigerated vehicles. Vehicle types differ in capacity,
refrigeration, fixed and per-km cost, and availability. Objective:

    fixed vehicle costs + per-km costs + exposure_cost * sum(cold litres x minutes in transit)

The exposure term pushes cold-chain deliveries early in routes (less time out of the depot cold
room), the routing analogue of the time-out-of-refrigeration budget enforced on-chain.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class VehicleType:
    name: str
    capacity_l: float
    refrigerated: bool
    fixed_cost: float
    cost_per_km: float
    count: int


@dataclass
class VRPInstance:
    name: str
    coords: np.ndarray  # (n+1, 2) for plotting; node 0 = depot
    dist: np.ndarray  # km
    time: np.ndarray  # minutes
    demand: np.ndarray  # total litres per node (demand[0] = 0)
    cold: np.ndarray  # cold-chain litres per node (<= demand)
    tw_a: np.ndarray  # earliest service start (minutes)
    tw_b: np.ndarray  # latest service start (minutes); tw_b[0] = depot closing time
    service: np.ndarray  # minutes
    vehicles: list[VehicleType]
    exposure_cost: float = 0.002  # MAD per cold litre-minute in transit
    labels: list[str] = field(default_factory=list)  # e.g. site names / GLNs

    @property
    def n(self) -> int:
        return len(self.demand) - 1

    def is_cold(self, i: int) -> bool:
        return self.cold[i] > 0


def default_fleet(refrigerated: int = 3, ambient: int = 3) -> list[VehicleType]:
    return [
        VehicleType("refrigerated truck", 2000.0, True, 600.0, 6.0, refrigerated),
        VehicleType("ambient van", 1500.0, False, 350.0, 4.0, ambient),
    ]


def sized_fleet(demand: np.ndarray, cold: np.ndarray, slack: float = 1.5, stops_per_route: int = 8) -> list[VehicleType]:
    """Fleet sized with slack: refrigerated trucks must carry the *whole* delivery of every
    cold-chain customer (one visit per customer), ambient vans the rest. Besides capacity, time
    windows bound the stops a vehicle can make in a day, so each type also gets at least one
    vehicle per `stops_per_route` customers it must serve."""
    is_cold = cold > 0
    n_cold = int(is_cold[1:].sum())
    n_other = len(demand) - 1 - n_cold
    cap_ref = int(np.ceil(slack * demand[is_cold].sum() / 2000.0)) + 1
    cap_amb = int(np.ceil(slack * demand[~is_cold].sum() / 1500.0)) + 1
    return default_fleet(
        refrigerated=max(1, cap_ref, int(np.ceil(n_cold / stops_per_route))),
        ambient=max(1, cap_amb, int(np.ceil(n_other / stops_per_route))),
    )


def generate_instance(
    n: int,
    seed: int,
    cold_share: float = 0.4,
    tw_width: float = 180.0,
    clustered: bool = False,
    fleet: list[VehicleType] | None = None,
) -> VRPInstance:
    """Seeded synthetic instance on a 120 x 120 km region around a regional warehouse.
    Travel at 60 km/h (minutes = km). Windows are placed so each customer is reachable alone."""
    rng = np.random.default_rng(seed)
    if clustered:
        k = max(2, n // 12)
        centers = rng.uniform(15, 105, size=(k, 2))
        pts = np.clip(centers[rng.integers(0, k, n)] + rng.normal(0, 8, (n, 2)), 0, 120)
    else:
        pts = rng.uniform(0, 120, size=(n, 2))
    coords = np.vstack([[60.0, 60.0], pts])
    diff = coords[:, None, :] - coords[None, :, :]
    dist = np.sqrt((diff**2).sum(axis=2)) * 1.3
    time = dist.copy()
    demand = np.concatenate([[0.0], rng.uniform(40, 260, n).round()])
    cold = np.zeros(n + 1)
    is_cold = rng.random(n) < cold_share
    cold[1:][is_cold] = (demand[1:][is_cold] * rng.uniform(0.2, 0.7, is_cold.sum())).round()
    start, close = 6 * 60, 20 * 60
    earliest = start + time[0, 1:]
    latest_start = close - time[1:, 0] - 30 - tw_width
    a = np.maximum(earliest, rng.uniform(8 * 60, np.maximum(8 * 60 + 1, latest_start)))
    b = a + tw_width
    tw_a = np.concatenate([[start], a]).round()
    tw_b = np.concatenate([[close], b]).round()
    service = np.concatenate([[0.0], rng.choice([10.0, 20.0, 30.0], n)])
    if fleet is None:
        fleet = sized_fleet(demand, cold)
    return VRPInstance(
        name=f"synthetic-n{n}-s{seed}{'-clu' if clustered else ''}",
        coords=coords, dist=dist, time=time, demand=demand, cold=cold,
        tw_a=tw_a, tw_b=tw_b, service=service, vehicles=fleet,
        labels=["depot"] + [f"c{i}" for i in range(1, n + 1)],
    )


def instance_from_network(net, depot_site: int, orders: dict[int, tuple[float, float]], fleet=None) -> VRPInstance:
    """Build a routing instance from a pharmaopt.network.Network.
    orders: site idx -> (total litres, cold litres) to deliver from depot_site."""
    nodes = [depot_site] + list(orders.keys())
    idx = np.array(nodes)
    dist = net.dist_km[np.ix_(idx, idx)]
    time = net.time_min[np.ix_(idx, idx)]
    sites = [net.sites[i] for i in nodes]
    demand = np.array([0.0] + [orders[i][0] for i in nodes[1:]])
    cold = np.array([0.0] + [orders[i][1] for i in nodes[1:]])
    tw_a = np.array([s.tw_open_min for s in sites], dtype=float)
    tw_b = np.array([s.tw_close_min for s in sites], dtype=float)
    service = np.array([0.0] + [float(s.service_min) for s in sites[1:]])
    coords = np.array([[s.lon, s.lat] for s in sites])
    if fleet is None:
        fleet = sized_fleet(demand, cold)
    return VRPInstance(
        name=f"network-{net.sites[depot_site].city}", coords=coords, dist=dist, time=time,
        demand=demand, cold=cold, tw_a=tw_a, tw_b=tw_b, service=service, vehicles=fleet,
        labels=[f"{s.name} (GLN {s.gln})" for s in sites],
    )

"""Realistic synthetic pharmaceutical supply network for Morocco.

Public flow: central store of the Division of Supply (near Casablanca/Berrechid) -> regional
warehouses -> hospital pharmacies. Private flow: wholesalers -> community pharmacies.
Coordinates are real city locations with sites scattered around them; road distances are
haversine x road factor. Everything is seeded and reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

EARTH_RADIUS_KM = 6371.0
ROAD_FACTOR = 1.3  # road distance / great-circle distance (typical for Moroccan inter-city roads)
AVG_SPEED_KMH = 60.0

# (name, latitude, longitude)
CITIES: list[tuple[str, float, float]] = [
    ("Casablanca", 33.5731, -7.5898),
    ("Rabat", 34.0209, -6.8416),
    ("Fes", 34.0181, -5.0078),
    ("Marrakech", 31.6295, -7.9811),
    ("Tanger", 35.7595, -5.8340),
    ("Agadir", 30.4278, -9.5981),
    ("Oujda", 34.6814, -1.9086),
    ("Meknes", 33.8935, -5.5473),
    ("Kenitra", 34.2610, -6.5802),
    ("Tetouan", 35.5889, -5.3626),
    ("Beni Mellal", 32.3373, -6.3498),
    ("El Jadida", 33.2316, -8.5007),
    ("Nador", 35.1681, -2.9335),
    ("Safi", 32.2994, -9.2372),
    ("Errachidia", 31.9314, -4.4246),
    ("Laayoune", 27.1253, -13.1625),
]
CENTRAL_STORE = ("DA central store (Berrechid)", 33.2650, -7.5870)


@dataclass(frozen=True)
class Product:
    gtin: int
    name: str
    cold: bool  # refrigerated (+2..+8 C) cold-chain product
    unit_volume_l: float  # litres per dispensing unit (box) including packaging
    unit_cost: float  # MAD per unit
    order_cost: float  # MAD per replenishment order
    holding_rate: float  # annual holding cost as a fraction of unit cost
    shelf_life_days: int
    ven: str  # Vital / Essential / Non-essential (WHO)
    narcotic: bool = False
    cytotoxic: bool = False


@dataclass(frozen=True)
class Site:
    idx: int
    name: str
    kind: str  # central | regional | hospital | pharmacy
    city: str
    lat: float
    lon: float
    gln: int
    tw_open_min: int  # receiving window, minutes after midnight
    tw_close_min: int
    service_min: int  # unloading + checks (QR scans, signatures)
    region: int  # index of the serving regional warehouse (-1 for central/regional)


@dataclass
class Network:
    sites: list[Site]
    products: list[Product]
    dist_km: np.ndarray
    time_min: np.ndarray
    demand: dict[tuple[int, int], np.ndarray] = field(default_factory=dict)  # (site idx, gtin) -> daily units
    seed: int = 0

    def sites_of(self, kind: str) -> list[Site]:
        return [s for s in self.sites if s.kind == kind]

    def product(self, gtin: int) -> Product:
        return next(p for p in self.products if p.gtin == gtin)


def default_products() -> list[Product]:
    """Representative essential-medicines list with realistic magnitudes (MAD)."""
    return [
        Product(3400000000017, "Insulin glargine 100 IU/ml pen", True, 0.15, 180.0, 400.0, 0.25, 730, "V"),
        Product(3400000000048, "Measles-rubella vaccine 10-dose vial", True, 0.05, 95.0, 400.0, 0.25, 540, "V"),
        Product(3400000000055, "Epoetin alfa 4000 IU syringe", True, 0.10, 420.0, 400.0, 0.25, 540, "E"),
        Product(3400000000024, "Paracetamol 500 mg x16", False, 0.12, 9.0, 250.0, 0.20, 1095, "E"),
        Product(3400000000062, "Amoxicillin 1 g x12", False, 0.18, 32.0, 250.0, 0.20, 1095, "V"),
        Product(3400000000079, "Ceftriaxone 1 g vial", False, 0.08, 28.0, 250.0, 0.20, 1095, "V"),
        Product(3400000000086, "Omeprazole 20 mg x14", False, 0.06, 25.0, 250.0, 0.20, 1095, "N"),
        Product(3400000000093, "Salbutamol inhaler 100 ug", False, 0.10, 35.0, 250.0, 0.20, 730, "E"),
        Product(3400000000109, "Metformin 850 mg x30", False, 0.10, 18.0, 250.0, 0.20, 1095, "E"),
        Product(3400000000031, "Morphine 10 mg/ml ampoule", False, 0.03, 15.0, 600.0, 0.30, 1095, "V", narcotic=True),
        Product(3400000000116, "Cisplatin 50 mg vial", False, 0.05, 210.0, 600.0, 0.30, 730, "V", cytotoxic=True),
        Product(3400000000123, "Oral rehydration salts sachet", False, 0.03, 2.5, 250.0, 0.20, 1095, "E"),
    ]


def haversine_km(lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = p2 - p1
    dlmb = np.radians(lon2 - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def _distance_matrices(sites: list[Site]) -> tuple[np.ndarray, np.ndarray]:
    lat = np.array([s.lat for s in sites])
    lon = np.array([s.lon for s in sites])
    d = haversine_km(lat[:, None], lon[:, None], lat[None, :], lon[None, :]) * ROAD_FACTOR
    np.fill_diagonal(d, 0.0)
    t = d / AVG_SPEED_KMH * 60.0
    return d, t


def _demand_series(rng: np.random.Generator, pattern: str, mean: float, days: int, seasonal: bool) -> np.ndarray:
    """Daily demand with a Syntetos-Boylan pattern: smooth, erratic, intermittent or lumpy."""
    t = np.arange(days)
    season = 1.0 + (0.35 * np.cos(2 * np.pi * (t - 15) / 365.0) if seasonal else np.zeros(days))
    if pattern == "smooth":
        x = rng.poisson(mean * season)
    elif pattern == "erratic":
        x = rng.negative_binomial(2, 2 / (2 + mean * season))
    elif pattern == "intermittent":
        occur = rng.random(days) < 0.3
        x = occur * rng.poisson(mean / 0.3 * season)
    else:  # lumpy
        occur = rng.random(days) < 0.15
        x = occur * np.ceil(rng.gamma(0.8, mean / 0.15 / 0.8 * season))
    return np.asarray(x, dtype=float)


def generate_network(
    seed: int = 0,
    n_regions: int = 4,
    hospitals_per_region: int = 4,
    pharmacies_per_region: int = 6,
    days: int = 365,
    products: list[Product] | None = None,
) -> Network:
    """Build a seeded network: 1 central store, n_regions regional warehouses (one per city),
    hospitals and community pharmacies scattered around each regional city, plus one year of
    daily demand per (site, product)."""
    rng = np.random.default_rng(seed)
    products = products or default_products()
    if n_regions > len(CITIES):
        raise ValueError("too many regions")
    sites: list[Site] = []
    gln = 6110000000001

    def add(name, kind, city, lat, lon, tw, service, region):
        nonlocal gln
        sites.append(Site(len(sites), name, kind, city, lat, lon, gln, tw[0], tw[1], service, region))
        gln += 1

    add(CENTRAL_STORE[0], "central", "Berrechid", CENTRAL_STORE[1], CENTRAL_STORE[2], (5 * 60, 22 * 60), 0, -1)
    region_cities = CITIES[:n_regions]
    for r, (city, lat, lon) in enumerate(region_cities):
        add(f"Regional warehouse {city}", "regional", city, lat, lon, (6 * 60, 20 * 60), 30, -1)
    for r, (city, lat, lon) in enumerate(region_cities):
        reg_idx = 1 + r
        for h in range(hospitals_per_region):
            dlat, dlon = rng.normal(0, 0.12, 2)
            open_ = int(rng.choice([7 * 60, 8 * 60, 9 * 60]))
            add(f"Hospital {city} {h + 1}", "hospital", city, lat + dlat, lon + dlon,
                (open_, open_ + int(rng.choice([360, 480]))), 20, reg_idx)
        for p in range(pharmacies_per_region):
            dlat, dlon = rng.normal(0, 0.10, 2)
            open_ = int(rng.choice([8 * 60 + 30, 9 * 60, 10 * 60]))
            add(f"Pharmacy {city} {p + 1}", "pharmacy", city, lat + dlat, lon + dlon,
                (open_, open_ + int(rng.choice([180, 240]))), 10, reg_idx)

    dist, tmin = _distance_matrices(sites)
    net = Network(sites=sites, products=products, dist_km=dist, time_min=tmin, seed=seed)

    patterns = ["smooth", "erratic", "intermittent", "lumpy"]
    for s in sites:
        if s.kind not in ("hospital", "pharmacy"):
            continue
        for pr in products:
            if s.kind == "pharmacy" and (pr.narcotic or pr.cytotoxic or pr.gtin == 3400000000055):
                continue  # hospital-only products
            base = {"hospital": 6.0, "pharmacy": 3.0}[s.kind]
            mean = base * float(rng.lognormal(0.0, 0.6)) * (0.3 if pr.unit_cost > 150 else 1.0)
            pattern = patterns[int(rng.choice(4, p=[0.45, 0.2, 0.25, 0.1]))]
            seasonal = pr.gtin in (3400000000093, 3400000000062)  # respiratory products peak in winter
            net.demand[(s.idx, pr.gtin)] = _demand_series(rng, pattern, mean, days, seasonal)
    return net

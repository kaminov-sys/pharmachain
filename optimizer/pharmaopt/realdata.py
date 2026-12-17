"""Loaders for the real public datasets in ``pharmachain/data/real`` (see its README for sources and licences).

* OpenStreetMap hospitals and pharmacies of the Fès-Meknès region, with OSRM road distances and times;
* the Moroccan medicines list of CNOPS (data.gov.ma): real EAN-13 codes and public / hospital prices;
* USAID SCMS shipment history: empirical lead times, delays and freight costs;
* openFDA drug recall reports;
* Kaggle point-of-sale data of a pharmacy (if the file has been added): real daily demand.

Raw files are read as data only. Network results are cached next to the raw data (``osrm/``) so that every
study is reproducible offline after the first run.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .network import Network, Product, Site, haversine_km

DATA = Path(__file__).resolve().parents[2] / "data" / "real"
UA = "pharmachain-research/1.0 (academic study; contact via repository)"

# --------------------------------------------------------------------------------------------- products

# (CNOPS code, display name, cold, unit volume L, shelf life days, VEN, narcotic, cytotoxic)
CNOPS_SELECTION: list[tuple[int, str, bool, float, int, str, bool, bool]] = [
    (6118001080427, "Insulin glargine 100 IU/ml (Lantus) vial", True, 0.05, 730, "V", False, False),
    (6118001080113, "Measles vaccine (Rouvax) vial", True, 0.05, 540, "V", False, False),
    (6118001181032, "Epoetin alfa 2000 IU/ml (Eprex) x6 syringes", True, 0.10, 540, "E", False, False),
    (6118001120857, "Oxytocin 5 IU (Syntocinon) x3 ampoules", True, 0.03, 730, "V", False, False),
    (6118000081579, "Paracetamol 500 mg (Andol) x20", False, 0.10, 1095, "E", False, False),
    (6118000160038, "Amoxicillin 1 g (Amoxil) x12", False, 0.18, 1095, "V", False, False),
    (6118001050413, "Ceftriaxone 1 g (Rocephin) vial", False, 0.08, 1095, "V", False, False),
    (6118000092421, "Omeprazole 20 mg (Omiz) x14", False, 0.06, 1095, "N", False, False),
    (6118001000258, "Salbutamol 100 ug inhaler (Bulmol)", False, 0.10, 730, "E", False, False),
    (6118000081135, "Metformin 850 mg (Biguan) x30", False, 0.10, 1095, "E", False, False),
    (6118001200146, "Morphine 10 mg/ml (Meram) x100 ampoules", False, 0.30, 1095, "V", True, False),
    (6118001200573, "Cisplatin 50 mg (Ebewe) vial", False, 0.05, 730, "V", False, True),
]


def ean13_to_gtin14(code: int) -> int:
    """GTIN-14 of a GS1 EAN-13 code (indicator digit 0); the numeric value is unchanged."""
    return int(f"{int(code):014d}")


def gtin_check_digit_ok(code: int) -> bool:
    digits = [int(c) for c in f"{int(code):013d}"]
    total = sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits[:-1]))
    return (10 - total % 10) % 10 == digits[-1]


def load_cnops() -> pd.DataFrame:
    return pd.read_excel(DATA / "ma_medicines" / "ref-des-medicaments-cnops-2014.xlsx")


def cnops_products(order_cost: float = 250.0, cold_order_cost: float = 400.0) -> list[Product]:
    """The 12 study medicines with real Moroccan codes and prices.

    Unit cost = hospital price (PH) when listed, otherwise the public price (PPV) times the median PH/PPV ratio
    of the list. Order and holding costs remain modelling assumptions.
    """
    df = load_cnops()
    both = df[(df.PPV > 0) & (df.PH > 0)]
    ratio = float((both.PH / both.PPV).median())
    out = []
    for code, name, cold, vol, shelf, ven, narc, cyto in CNOPS_SELECTION:
        row = df[df.CODE == code]
        if row.empty:
            raise KeyError(f"CNOPS code {code} not found")
        r = row.iloc[0]
        unit = float(r.PH) if r.PH > 0 else round(float(r.PPV) * ratio, 2)
        oc = 600.0 if (narc or cyto) else (cold_order_cost if cold else order_cost)
        out.append(Product(ean13_to_gtin14(code), name, cold, vol, unit, oc, 0.30 if (narc or cyto) else 0.25 if cold else 0.20,
                           shelf, ven, narcotic=narc, cytotoxic=cyto))
    return out


# --------------------------------------------------------------------------------------------- OSM sites

_HOSPITAL_WORDS = re.compile(r"h[oô]pital|hospital|centre hospitalier|chu|chp|chr|centre de sant|مستشفى|المركز الصحي|clinique|clinic|polyclinique|mohemed v|mohamed v", re.I)
_EXCLUDE_WORDS = re.compile(r"radiolog|kin[ée]sith|rheumatolog|cabinet|croix rouge|croissant rouge|gyn[ée]colog|addictolog|docteur", re.I)


@dataclass(frozen=True)
class OsmPlace:
    osm_id: str
    name: str
    kind: str  # hospital | pharmacy
    lat: float
    lon: float
    city: str


def _elements(fname: str) -> list[dict]:
    return json.load(open(DATA / "osm" / fname, encoding="utf-8"))["elements"]


def _coords(e: dict) -> tuple[float, float]:
    c = e.get("center") or {"lat": e.get("lat"), "lon": e.get("lon")}
    return float(c["lat"]), float(c["lon"])


def _dedupe(places: list[OsmPlace], min_m: float = 150.0) -> list[OsmPlace]:
    kept: list[OsmPlace] = []
    for p in places:
        if all(haversine_km(np.array(p.lat), np.array(p.lon), np.array(q.lat), np.array(q.lon)) * 1000 >= min_m for q in kept):
            kept.append(p)
    return kept


def osm_hospitals() -> list[OsmPlace]:
    """Hospitals, clinics and health centres of the Fès-Meknès region (named, filtered, de-duplicated)."""
    out = []
    for e in _elements("hospitals_fes_meknes.json"):
        t = e.get("tags", {})
        name = t.get("name:fr") or t.get("name") or ""
        if not name or not _HOSPITAL_WORDS.search(name) or _EXCLUDE_WORDS.search(name):
            continue
        lat, lon = _coords(e)
        city = "Meknes" if haversine_km(np.array(lat), np.array(lon), np.array(33.8935), np.array(-5.5473)) < 15 else (
            "Fes" if haversine_km(np.array(lat), np.array(lon), np.array(34.0181), np.array(-5.0078)) < 15 else "region")
        out.append(OsmPlace(f"{e['type']}/{e['id']}", name.strip(), "hospital", lat, lon, city))
    out.sort(key=lambda p: p.osm_id)
    return _dedupe(out)


def osm_pharmacies() -> list[OsmPlace]:
    out = []
    for e in _elements("pharmacies_meknes.json"):
        t = e.get("tags", {})
        name = t.get("name:fr") or t.get("name") or ""
        lat, lon = _coords(e)
        out.append(OsmPlace(f"{e['type']}/{e['id']}", name.strip() or "Pharmacy", "pharmacy", lat, lon, "Meknes"))
    out.sort(key=lambda p: p.osm_id)
    return _dedupe(out, 60.0)


# Regional store of the public network: placed at the Mohammed V hospital of Meknès (OSM node), an assumption
# documented in the paper (the actual location of the provincial pharmacy store is not in OSM).
REGIONAL_STORE = ("Regional pharmacy store (at Hôpital Mohammed V, Meknès)", 33.9039, -5.5404)


# --------------------------------------------------------------------------------------------- OSRM

def osrm_table(name: str, points: list[tuple[float, float]], base: str = "https://router.project-osrm.org") -> tuple[np.ndarray, np.ndarray]:
    """Road distance (km) and duration (min) matrices from OSRM, cached in data/real/osrm/<name>.json."""
    cache = DATA / "osrm" / f"{name}.json"
    if cache.exists():
        d = json.load(open(cache, encoding="utf-8"))
        if d["points"] == [list(p) for p in points]:
            return np.array(d["distances_km"]), np.array(d["durations_min"])
    if len(points) > 100:
        raise ValueError("the public OSRM server accepts at most 100 points per table")
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    url = f"{base}/table/v1/driving/{coords}?annotations=distance,duration"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
        res = json.load(r)
    if res.get("code") != "Ok":
        raise RuntimeError(f"OSRM error: {res.get('code')} {res.get('message')}")
    dist = np.array(res["distances"], dtype=float) / 1000.0
    dur = np.array(res["durations"], dtype=float) / 60.0
    cache.parent.mkdir(parents=True, exist_ok=True)
    json.dump({"source": base, "fetched": time.strftime("%Y-%m-%d"), "points": [list(p) for p in points],
               "distances_km": dist.round(3).tolist(), "durations_min": dur.round(2).tolist()},
              open(cache, "w", encoding="utf-8"))
    time.sleep(1.0)  # public server usage policy: at most one request per second
    return dist, dur


# --------------------------------------------------------------------------------------------- networks

def meknes_network(n_pharmacies: int = 30, seed: int = 0, products: list[Product] | None = None,
                   include_region: bool = False) -> Network:
    """Real network: regional store + hospitals and health centres (Meknès, or the whole Fès-Meknès region)
    + a seeded sample of real Meknès pharmacies, with OSRM road distances and times. Demand is attached
    separately (``attach_demand``)."""
    rng = np.random.default_rng(seed)
    hosp = [h for h in osm_hospitals() if include_region or h.city == "Meknes"]
    pharm = osm_pharmacies()
    idx = sorted(rng.choice(len(pharm), size=min(n_pharmacies, len(pharm)), replace=False).tolist())
    pharm = [pharm[i] for i in idx]
    sites: list[Site] = []
    gln = 6110000100001

    def add(name, kind, city, lat, lon, tw, service, region):
        nonlocal gln
        sites.append(Site(len(sites), name, kind, city, lat, lon, gln, tw[0], tw[1], service, region))
        gln += 1

    add(REGIONAL_STORE[0], "regional", "Meknes", REGIONAL_STORE[1], REGIONAL_STORE[2], (6 * 60, 20 * 60), 30, -1)
    for h in hosp:
        add(h.name, "hospital", h.city, h.lat, h.lon, (8 * 60, 15 * 60), 20, 0)
    for p in pharm:
        add(p.name, "pharmacy", p.city, p.lat, p.lon, (9 * 60, 13 * 60), 10, 0)
    name = f"meknes_{'region' if include_region else 'city'}_{len(hosp)}h_{len(pharm)}p_s{seed}"
    dist, dur = osrm_table(name, [(s.lat, s.lon) for s in sites])
    return Network(sites=sites, products=products or cnops_products(), dist_km=dist, time_min=dur, seed=seed)


# --------------------------------------------------------------------------------------------- SCMS

def load_scms() -> pd.DataFrame:
    s = pd.read_csv(DATA / "scms" / "SCMS_Delivery_History_Dataset.csv")
    for c in ["scheduled delivery date", "delivered to client date", "po sent to vendor date", "pq first sent to client date"]:
        s[c] = pd.to_datetime(s[c], errors="coerce", format="mixed")
    s["delay_days"] = (s["delivered to client date"] - s["scheduled delivery date"]).dt.days
    s["lead_time_days"] = (s["delivered to client date"] - s["po sent to vendor date"]).dt.days
    s["weight_kg"] = pd.to_numeric(s["weight (kilograms)"], errors="coerce")
    s["freight_usd"] = pd.to_numeric(s["freight cost (usd)"], errors="coerce")
    return s


def scms_lead_time_samples(mode: str | None = None) -> np.ndarray:
    """Empirical purchase-order-to-delivery lead times in days (positive, finite)."""
    s = load_scms()
    if mode:
        s = s[s["shipment mode"] == mode]
    lt = s["lead_time_days"].dropna()
    return lt[(lt > 0) & (lt < 730)].to_numpy(dtype=float)


def scms_delay_samples() -> np.ndarray:
    """Delivered minus scheduled date, in days (negative = early)."""
    d = load_scms()["delay_days"].dropna()
    return d[(d > -365) & (d < 365)].to_numpy(dtype=float)


def scms_summary() -> dict:
    s = load_scms()
    lt = scms_lead_time_samples()
    d = scms_delay_samples()
    fk = s[(s.weight_kg > 0) & (s.freight_usd > 0)]
    by_mode = {}
    for m, g in fk.groupby("shipment mode"):
        by_mode[m] = round(float((g.freight_usd / g.weight_kg).median()), 2)
    return {"shipments": int(len(s)), "lead_time_n": int(len(lt)), "lead_time_median": float(np.median(lt)),
            "lead_time_mean": round(float(lt.mean()), 1), "lead_time_p90": float(np.quantile(lt, 0.9)),
            "lead_time_cv": round(float(lt.std() / lt.mean()), 3), "late_share": round(float((d > 0).mean()), 3),
            "delay_p90": float(np.quantile(d, 0.9)), "freight_usd_per_kg_median_by_mode": by_mode}


# --------------------------------------------------------------------------------------------- openFDA

def load_recalls() -> pd.DataFrame:
    z = zipfile.ZipFile(DATA / "openfda" / "drug-enforcement.json.zip")
    df = pd.DataFrame(json.loads(z.read(z.namelist()[0]))["results"])
    df["initiated"] = pd.to_datetime(df["recall_initiation_date"], format="%Y%m%d", errors="coerce")
    df["temperature_related"] = df["reason_for_recall"].str.contains(r"temperatur|cold chain|refrigerat|storage condition", case=False, na=False)
    return df


def recall_summary() -> dict:
    df = load_recalls()
    events = df.groupby("event_id").agg(initiated=("initiated", "min"), cls=("classification", "first"),
                                         products=("recall_number", "count"), temp=("temperature_related", "max"))
    years = events.initiated.dt.year
    recent = events[(years >= 2015) & (years <= 2025)]
    return {"records": int(len(df)), "events": int(len(events)),
            "events_per_year_2015_2025": round(len(recent) / 11, 1),
            "products_per_event_median": float(events.products.median()),
            "products_per_event_p90": float(events.products.quantile(0.9)),
            "class_shares": {k: round(float(v), 3) for k, v in events.cls.value_counts(normalize=True).items()},
            "temperature_related_events": int(events.temp.sum())}


# --------------------------------------------------------------------------------------------- Kaggle demand

KAGGLE_DIR = DATA / "kaggle_pharma_sales"
ATC_CLASSES = ["M01AB", "M01AE", "N02BA", "N02BE", "N05B", "N05C", "R03", "R06"]


def kaggle_available() -> bool:
    return (KAGGLE_DIR / "salesdaily.csv").exists()


def load_kaggle_daily() -> pd.DataFrame:
    """Daily sales per ATC class of one pharmacy (columns M01AB … R06), indexed by date."""
    df = pd.read_csv(KAGGLE_DIR / "salesdaily.csv")
    df["date"] = pd.to_datetime(df["datum"], format="mixed")
    return df.set_index("date")[ATC_CLASSES].astype(float)


def attach_kaggle_demand(net: Network, days: int = 365, seed: int = 0, start: str | None = None) -> Network:
    """Attach real daily demand: each (site, product) receives the series of one ATC class over the same
    calendar window, scaled by a seeded site size factor so that sites differ while keeping the real
    day-to-day pattern (intermittency, seasonality, weekly cycle)."""
    rng = np.random.default_rng(seed)
    daily = load_kaggle_daily()
    if start is None:
        start = str(daily.index[len(daily) - days - 1].date())
    window = daily.loc[start:].iloc[:days]
    if len(window) < days:
        raise ValueError("not enough days in the Kaggle series")
    mapping = {  # study product -> ATC class with a comparable demand profile
        "Paracetamol": "N02BE", "Amoxicillin": "R06", "Ceftriaxone": "R06", "Omeprazole": "M01AE",
        "Salbutamol": "R03", "Metformin": "N05B", "Insulin": "N05C", "Measles": "R03", "Epoetin": "N05C",
        "Oxytocin": "M01AB", "Morphine": "N02BA", "Cisplatin": "N02BA",
    }
    net.demand = {}
    for s in net.sites:
        if s.kind not in ("hospital", "pharmacy"):
            continue
        size = float(rng.lognormal(0.0, 0.5)) * (1.6 if s.kind == "hospital" else 1.0)
        for pr in net.products:
            if s.kind == "pharmacy" and (pr.narcotic or pr.cytotoxic or "Epoetin" in pr.name):
                continue
            atc = next(v for k, v in mapping.items() if k in pr.name)
            base = window[atc].to_numpy()
            scale = size * (0.3 if pr.unit_cost > 150 else 1.0)
            net.demand[(s.idx, pr.gtin)] = np.round(np.clip(base * scale, 0, None))
    return net

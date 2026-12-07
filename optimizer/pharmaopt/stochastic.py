"""Two-stage stochastic and robust prepositioning of a vital cold-chain product (ARCHITECTURE.md §6.3).

Decision before uncertainty (first stage): how many units x_r to preposition at each regional
warehouse r for the coming period. Then a scenario s reveals hospital demand D_hs (including
outbreak surges) and warehouse availability a_rs (cold-chain failures make part of the stock
unusable). Recourse (second stage): ship y_rhs from warehouses to hospitals, use limited emergency
supply e_hs from the central store, leave u_hs unmet.

    min  c'x + Risk_s[ Q(x, s) ]
    Q(x,s) = min sum_rh t_rh y_rh + sum_h (c_em_h e_h + p u_h) + w sum_r (a_rs x_r - sum_h y_rh)
             s.t. sum_r y_rh + e_h + u_h = D_hs        (every demand is served, expedited or lost)
                  sum_h y_rh <= a_rs x_r               (only usable stock can be shipped)
                  sum_h e_h <= E_max                   (emergency capacity)

Risk measures compared: expectation (risk-neutral SAA), mean-CVaR_alpha (Rockafellar-Uryasev),
and min-max over the scenario set (robust). Reported for the paper: value of the stochastic
solution (VSS = EEV - RP), expected value of perfect information (EVPI = RP - WS), SAA optimality
gap bounds (Mak, Morton & Wood 1999), and out-of-sample cost, CVaR, worst case and fill rate.
All LPs are solved by HiGHS through scipy.optimize.linprog in extensive form with sparse matrices.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.optimize import linprog
from scipy.stats import t as student_t


@dataclass
class PrepositionInstance:
    name: str
    regions: list[str]
    hospitals: list[str]
    region_of: np.ndarray  # (H,) home region of each hospital
    base_demand: np.ndarray  # (H,) mean demand per period (units)
    cap: np.ndarray  # (R,) storage capacity
    c_pre: np.ndarray  # (R,) cost per prepositioned unit (purchase share + cold storage)
    t: np.ndarray  # (R, H) transport cost per unit
    c_em: np.ndarray  # (H,) emergency cost per unit from the central store
    E_max: float
    penalty: float  # per unmet unit (vital product)
    waste: float  # per unused usable unit at the end of the period (short shelf life)
    sigma: float = 0.3  # lognormal demand noise
    p_outbreak: float = 0.15
    surge: tuple[float, float] = (2.0, 4.0)
    p_failure: float = 0.10
    failure_loss: tuple[float, float] = (0.3, 0.7)

    @property
    def R(self) -> int:
        return len(self.regions)

    @property
    def H(self) -> int:
        return len(self.hospitals)


@dataclass
class Scenarios:
    demand: np.ndarray  # (N, H)
    avail: np.ndarray  # (N, R)

    @property
    def N(self) -> int:
        return self.demand.shape[0]


def sample(inst: PrepositionInstance, N: int, seed: int) -> Scenarios:
    rng = np.random.default_rng(seed)
    mu = inst.base_demand
    noise = rng.lognormal(-inst.sigma**2 / 2, inst.sigma, (N, inst.H))  # mean 1
    D = mu[None, :] * noise
    outbreak = rng.random(N) < inst.p_outbreak
    where = rng.integers(inst.R, size=N)
    mult = rng.uniform(*inst.surge, N)
    for s in np.flatnonzero(outbreak):
        D[s, inst.region_of == where[s]] *= mult[s]
    a = np.ones((N, inst.R))
    fail = rng.random(N) < inst.p_failure
    wh = rng.integers(inst.R, size=N)
    a[fail, wh[fail]] = 1.0 - rng.uniform(*inst.failure_loss, fail.sum())
    return Scenarios(np.round(D, 2), a)


def mean_scenario(inst: PrepositionInstance, sc: Scenarios) -> Scenarios:
    return Scenarios(sc.demand.mean(axis=0, keepdims=True), sc.avail.mean(axis=0, keepdims=True))


def preposition_instance(net=None, gtin: int = 3400000000048, seed: int = 0, period_days: int = 30) -> PrepositionInstance:
    """From the network: hospitals' demand for one vital cold-chain product over a period."""
    from .network import generate_network

    net = net or generate_network(seed=seed, n_regions=4, hospitals_per_region=4, pharmacies_per_region=6)
    p = net.product(gtin)
    regs = net.sites_of("regional")
    hosp = [s for s in net.sites if s.kind in ("hospital", "pharmacy") and (s.idx, gtin) in net.demand]
    base = np.array([net.demand[(s.idx, gtin)].mean() * period_days for s in hosp])
    region_of = np.array([[r.idx for r in regs].index(s.region) for s in hosp])
    d_rh = net.dist_km[np.ix_([r.idx for r in regs], [s.idx for s in hosp])]
    d_ch = net.dist_km[0, [s.idx for s in hosp]]
    total = base.sum()
    return PrepositionInstance(
        name=f"preposition-{p.name.split()[0].lower()}-s{seed}",
        regions=[r.city for r in regs], hospitals=[s.name for s in hosp], region_of=region_of, base_demand=base,
        cap=np.full(len(regs), 1.2 * total / len(regs) * 2.0),
        c_pre=np.full(len(regs), p.unit_cost * p.holding_rate * period_days / 365.0 + 2.0),
        t=0.5 + 0.01 * d_rh,  # cold-box share per unit + distance
        c_em=20.0 + 0.03 * d_ch,  # express cold courier from the central store
        E_max=0.15 * total, penalty=5.0 * p.unit_cost, waste=0.25 * p.unit_cost,
    )


# ============================================================ extensive-form LP


def _build(inst: PrepositionInstance, sc: Scenarios, mode: str, alpha: float, lam: float,
           fixed_x: np.ndarray | None = None, per_scenario_x: bool = False):
    """Variables: x (R, or N*R if per_scenario_x), then per scenario [y (R*H), e (H), u (H)],
    then mode extras: CVaR -> eta, xi (N); minmax -> theta."""
    R, H, N = inst.R, inst.H, sc.N
    nx = R * (N if per_scenario_x else 1)
    ns = R * H + 2 * H
    n = nx + N * ns
    extra = 0
    if mode == "cvar":
        extra = 1 + N
    elif mode == "minmax":
        extra = 1
    nvar = n + extra
    c = np.zeros(nvar)
    # second-stage cost vector for one scenario
    q = np.concatenate([(inst.t - inst.waste).ravel(), inst.c_em, np.full(H, inst.penalty)])
    rows_eq, cols_eq, vals_eq, b_eq = [], [], [], []
    rows_ub, cols_ub, vals_ub, b_ub = [], [], [], []
    req = rub = 0
    w_scen = np.full(N, 1.0 / N)
    for s in range(N):
        off = nx + s * ns
        xoff = R * s if per_scenario_x else 0
        # scenario cost: q'(y,e,u) + w * a_s' x   (the x part folds into first-stage coefficients)
        if mode == "expect" or per_scenario_x:
            c[off:off + ns] += w_scen[s] * q
            c[xoff:xoff + R] += w_scen[s] * inst.waste * sc.avail[s]
        elif mode == "cvar":
            c[off:off + ns] += (1 - lam) * w_scen[s] * q
            c[:R] += (1 - lam) * w_scen[s] * inst.waste * sc.avail[s]
        # demand rows
        for h in range(H):
            idx = [off + r * H + h for r in range(R)] + [off + R * H + h, off + R * H + H + h]
            rows_eq += [req] * len(idx)
            cols_eq += idx
            vals_eq += [1.0] * len(idx)
            b_eq.append(sc.demand[s, h])
            req += 1
        # availability rows: sum_h y_rh - a_rs x_r <= 0
        for r in range(R):
            idx = [off + r * H + h for h in range(H)]
            rows_ub += [rub] * (H + 1)
            cols_ub += idx + [xoff + r]
            vals_ub += [1.0] * H + [-sc.avail[s, r]]
            b_ub.append(0.0)
            rub += 1
        # emergency capacity
        rows_ub += [rub] * H
        cols_ub += list(range(off + R * H, off + R * H + H))
        vals_ub += [1.0] * H
        b_ub.append(inst.E_max)
        rub += 1
        if mode in ("cvar", "minmax"):
            # scenario cost - (eta | theta) - xi_s <= -(first-stage cost handled outside)
            # Q_s = q'z_s + w a_s'x
            idx = list(range(off, off + ns)) + list(range(xoff, xoff + R))
            vals = list(q) + list(inst.waste * sc.avail[s])
            if mode == "cvar":
                idx += [n, n + 1 + s]
                vals += [-1.0, -1.0]
            else:
                idx += [n]
                vals += [-1.0]
            rows_ub += [rub] * len(idx)
            cols_ub += idx
            vals_ub += vals
            b_ub.append(0.0)
            rub += 1
    # first-stage cost
    for k in range(N if per_scenario_x else 1):
        c[R * k:R * k + R] += inst.c_pre * (1.0 / N if per_scenario_x else 1.0)
    if mode == "cvar":
        c[n] += lam
        c[n + 1:n + 1 + N] += lam / ((1 - alpha) * N)
    elif mode == "minmax":
        c[n] += 1.0
    bounds = [(0, None)] * nvar
    for k in range(N if per_scenario_x else 1):
        for r in range(R):
            lo_hi = (0, float(inst.cap[r])) if fixed_x is None else (float(fixed_x[r]), float(fixed_x[r]))
            bounds[R * k + r] = lo_hi
    if mode == "cvar":
        bounds[n] = (None, None)
    elif mode == "minmax":
        bounds[n] = (None, None)
    A_eq = sp.csr_matrix((vals_eq, (rows_eq, cols_eq)), shape=(req, nvar))
    A_ub = sp.csr_matrix((vals_ub, (rows_ub, cols_ub)), shape=(rub, nvar))
    return c, A_ub, np.array(b_ub), A_eq, np.array(b_eq), bounds


def solve(inst: PrepositionInstance, sc: Scenarios, mode: str = "expect", alpha: float = 0.95, lam: float = 0.5,
          fixed_x: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Solve the extensive form. Returns (x, objective)."""
    c, A_ub, b_ub, A_eq, b_eq, bounds = _build(inst, sc, mode, alpha, lam, fixed_x)
    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if res.status != 0:
        raise RuntimeError(f"LP failed: {res.message}")
    return np.asarray(res.x[:inst.R]), float(res.fun)


def wait_and_see(inst: PrepositionInstance, sc: Scenarios) -> float:
    """WS: every scenario solved with its own first-stage decision (perfect information)."""
    c, A_ub, b_ub, A_eq, b_eq, bounds = _build(inst, sc, "expect", 0.95, 0.0, per_scenario_x=True)
    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    return float(res.fun)


@dataclass
class Evaluation:
    expected: float
    ci95: float
    cvar95: float
    worst: float
    fill_rate: float  # share of demand served from prepositioned stock or emergency supply
    expected_unmet: float


def evaluate(inst: PrepositionInstance, x: np.ndarray, sc: Scenarios, chunk: int = 400) -> Evaluation:
    """Out-of-sample: total cost per scenario with x fixed (second stage solved exactly)."""
    costs, unmet, dem = [], [], []
    R, H = inst.R, inst.H
    ns = R * H + 2 * H
    for k in range(0, sc.N, chunk):
        part = Scenarios(sc.demand[k:k + chunk], sc.avail[k:k + chunk])
        c, A_ub, b_ub, A_eq, b_eq, bounds = _build(inst, part, "expect", 0.95, 0.0, fixed_x=x)
        res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
        if res.status != 0:
            raise RuntimeError(res.message)
        z = res.x[R:].reshape(part.N, ns)
        q = np.concatenate([(inst.t - inst.waste).ravel(), inst.c_em, np.full(H, inst.penalty)])
        sc_cost = z @ q + inst.waste * (part.avail @ x) + inst.c_pre @ x
        costs.append(sc_cost)
        unmet.append(z[:, R * H + H:].sum(axis=1))
        dem.append(part.demand.sum(axis=1))
    costs = np.concatenate(costs)
    unmet = np.concatenate(unmet)
    dem = np.concatenate(dem)
    k95 = max(1, int(np.ceil(0.05 * len(costs))))
    return Evaluation(float(costs.mean()), float(1.96 * costs.std(ddof=1) / np.sqrt(len(costs))),
                      float(np.sort(costs)[-k95:].mean()), float(costs.max()),
                      float(1.0 - unmet.sum() / dem.sum()), float(unmet.mean()))


def saa_bounds(inst: PrepositionInstance, N: int = 100, M: int = 10, N_eval: int = 4000, seed: int = 0) -> dict:
    """Mak-Morton-Wood: lower bound = mean of M SAA optima (N scenarios each); upper bound =
    out-of-sample cost of the best candidate on an independent sample."""
    vals, cands = [], []
    for m in range(M):
        sc = sample(inst, N, seed=1000 * (seed + 1) + m)
        x, v = solve(inst, sc, "expect")
        vals.append(v)
        cands.append(x)
    vals = np.array(vals)
    tq = float(student_t.ppf(0.975, M - 1))
    lb, lb_hw = float(vals.mean()), float(tq * vals.std(ddof=1) / np.sqrt(M))
    screen = sample(inst, max(200, N_eval // 8), seed=888_888 + seed)  # pick the candidate on a screening sample
    best = int(np.argmin([evaluate(inst, x, screen).expected for x in cands]))
    ub = evaluate(inst, cands[best], sample(inst, N_eval, seed=999_999 + seed))
    return {"N": N, "M": M, "N_eval": N_eval, "lower_bound": lb, "lower_bound_hw95": lb_hw,
            "upper_bound": ub.expected, "upper_bound_hw95": ub.ci95,
            "gap_pct": 100.0 * (ub.expected - lb) / ub.expected,
            "best_x": cands[best].tolist()}

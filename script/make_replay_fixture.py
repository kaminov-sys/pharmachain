"""Build test/fixtures/real_replay.json for test/RealReplay.t.sol from the real datasets.

* 90 days (2019-01-01 .. 2019-03-31) of daily sales of the Kaggle pharmacy, per ATC class, rounded to whole
  boxes: each box is one serialized dispensing on-chain.
* The number of products per recall event for the FDA recall events initiated in 2019 (openFDA).

Run from the repository root:  python script/make_replay_fixture.py
"""

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "optimizer"))
from pharmaopt import realdata as R  # noqa: E402

ATC = ["M01AB", "M01AE", "N02BA", "N02BE", "N05B", "N05C", "R03", "R06"]


def main():
    daily = R.load_kaggle_daily().loc["2019-01-01":"2019-03-31", ATC]
    boxes = daily.round().clip(lower=0).astype(int)
    rec = R.load_recalls()
    ev = rec[rec.initiated.dt.year == 2019].groupby("event_id").recall_number.count()
    out = {
        "source": "Kaggle pharma sales data (daily, 2019-01-01..2019-03-31); openFDA drug enforcement (events of 2019)",
        "license": "Sales counts derived from the Kaggle 'Pharma sales data' dataset, CC BY-NC 4.0 (attribution, non-commercial use only); "
                   "openFDA data public domain (CC0)",
        "atc": ATC,
        "days": int(len(boxes)),
        # dispensing[d][k] = boxes of class k dispensed on day d
        "dispensing": boxes.to_numpy().tolist(),
        "totalPerClass": boxes.sum().astype(int).tolist(),
        # products recalled per event, for the 2019 events (sorted by event id)
        "recallProductsPerEvent": ev.sort_index().astype(int).tolist(),
    }
    dst = ROOT / "test" / "fixtures" / "real_replay.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    json.dump(out, open(dst, "w"), indent=1)
    print(f"wrote {dst}: {out['days']} days, {sum(out['totalPerClass'])} boxes, "
          f"{len(out['recallProductsPerEvent'])} recall events / {sum(out['recallProductsPerEvent'])} products")


if __name__ == "__main__":
    main()

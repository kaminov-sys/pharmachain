# Real public datasets (downloaded 2026-12-16)

Raw files are kept as downloaded. They are data, never code: the loaders live in `optimizer/pharmaopt/realdata.py`.

| Folder | Source | Content | Licence / terms | Use in PharmaChain |
|---|---|---|---|---|
| `scms/` | USAID Supply Chain Management System, "Supply Chain Shipment Pricing Data" (dataset a3rc-nmf6). Official portal data.usaid.gov is offline; copy from the Internet Archive snapshot of 2025-01-29 of the official CSV URL | 10,324 shipment lines of HIV/AIDS medicines and test kits, 2006–2015: country, vendor, shipment mode, scheduled vs. delivered dates, weight, freight and insurance costs | U.S. Government open data (public domain) | Real lead times, delays, shipment sizes, freight cost |
| `openfda/` | U.S. FDA openFDA, drug enforcement reports (`download.open.fda.gov/drug/enforcement`), export of 2026-12-16 | 18,207 drug recall records: product, reason, classification (I/II/III), dates, distribution | openFDA data: public domain (CC0) | Replay of real recalls on-chain |
| `osm/` | OpenStreetMap via Overpass API (overpass.kumi.systems) | 68 hospital/clinic objects in the Fès-Meknès region (ISO 3166-2 MA-03); 293 pharmacies in Meknès | ODbL 1.0, attribution "© OpenStreetMap contributors" | Real locations of the regional network |
| `osrm/` | OSRM routing engine (project-osrm.org demo server) on OpenStreetMap data | Road driving distances and times between the selected sites | ODbL (derived from OSM) | Real distance and time matrices for routing, IRP, location |
| `ma_medicines/` | data.gov.ma, "Référentiel des médicaments" (CNOPS), file `ref-des-medicaments-cnops-2014.xlsx` | 5,917 medicines sold in Morocco: EAN-13 code, name, INN (DCI), dosage, form, presentation, public price (PPV), hospital price (PH), reimbursement rate | ODbL | Real product catalogue: GTINs and prices |
| `unicef/` | UNICEF Supply Division, *Procurement Guidelines: Vaccine Carriers and Cold Boxes* (2016) | Cold-box classes: capacity 5–25 L; short range ≥ 48 h, long range ≥ 96 h cold life at +43 °C; carriers 0.1–5 L | UNICEF publication (cited, not redistributed) | Shipper types for the packing model |
| `kaggle_pharma_sales/` | Kaggle "Pharma sales data" by Milan Zdravković (downloaded by the author 2026-12-17; built from about 600,000 point-of-sale transactions) | Point-of-sale sales of one pharmacy, 57 drugs aggregated in 8 ATC classes (M01AB, M01AE, N02BA, N02BE, N05B, N05C, R03, R06): daily 2014-01-02 to 2019-10-08 (2,106 days, no missing day), weekly, monthly | **CC BY-NC 4.0** (Attribution-NonCommercial 4.0 International): attribution required, no commercial use; derived files (e.g. `test/fixtures/real_replay.json`) carry the same terms | Real demand for forecasting and inventory policies; on-chain dispensing replay |

Notes
- Kaggle: the hourly file in the downloaded `archive.zip` does not decompress (damaged archive) and is not used.
  Daily totals differ from the monthly file in some months (up to 1,439 units in January 2017); the dataset
  author describes outlier treatment and imputation, which explains this. The daily file is used.
- The UNICEF online catalogue pages (individual cold-box models) are behind a bot check and were not scraped.
- The CNOPS list dates from 2014; prices have changed since and serve as order-of-magnitude values.
- OSM data quality varies: entries are filtered (hospitals and health centres, duplicates within 150 m merged) by the loader.

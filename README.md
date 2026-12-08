# VoltValue — EV Battery Health & Trade-in Valuation

> Team Tektonic · Tekion TEK-QUBIT: Women of Impact 2026

Used EV buyers and dealerships rarely know the true condition of the battery, which is the most expensive
part of the car. VoltValue reads the paperwork that usually exists — a battery diagnostic report and the
service history — extracts the battery information with its source quote, estimates the battery's
**State of Health (SoH) as a range (P10 / P50 / P90)**, and turns it into an **itemised, indicative
trade-in offer** with clear risk flags.

> [!IMPORTANT]
> The SoH model is trained and evaluated on **synthetic, simulator-generated data**. Its reported accuracy
> shows calibration against that simulator, **not validated real-world accuracy**. Pricing values are
> **prototype assumptions**, not market prices. VoltValue is a hackathon prototype and must not be used
> for real trade-in decisions until it is validated with technician-measured SoH.

---

## Contents

- [Key features](#key-features)
- [Technology stack](#technology-stack)
- [System architecture](#system-architecture)
- [Machine learning approach](#machine-learning-approach)
- [Document extraction pipeline](#document-extraction-pipeline)
- [Trade-in pricing engine](#trade-in-pricing-engine)
- [Project structure](#project-structure)
- [Installation and local setup (Windows)](#installation-and-local-setup-windows)
- [API documentation](#api-documentation)
- [Screenshots](#screenshots)
- [Testing](#testing)
- [Limitations and roadmap](#limitations-and-roadmap)

---

## Key features

**Documents and extraction**
- Upload up to **5 PDFs per appraisal** (diagnostic reports and service histories, 20 MB each), or enter vehicle details manually with no documents.
- Text-based PDFs are parsed by a **deterministic rule parser** that works with no API key; **Gemini** cross-checks every document and reads **scanned PDFs**.
- Every extracted field carries its **source quote, source (parser / LLM / both / manual) and a confidence score**; disagreements are flagged for review.
- Multiple documents are **merged and cross-checked**: odometer rollback, odometer below a service record, service before registration, capacity or chemistry that doesn't match the model, and conflicting values between documents.

**Human review**
- Editable **evidence review** table: correct a value, confirm fields, add a reviewer name, then re-run the estimate and price.
- **Technician verification**: record a measured SoH, which re-runs the appraisal and feeds **live model monitoring**.
- Full **audit trail** of every estimate, review and verification.

**Battery health**
- SoH estimate as a **P10–P90 range with P50 median**, a **confidence score** and an **evidence tier** (A: measured SoH, B: usage records, C: basic data only).
- **Explainable drivers**: how distance and energy throughput, age, climate, DC fast charging, faults and vehicle type move the estimate.
- **Degradation rate** and a **6-year SoH projection** with the warranty floor.
- **Risk flags** (critical / warning / info) with a recommended action for each.

**Valuation**
- **Itemised trade-in offer** shown as a waterfall that reconciles to the rupee, plus a negotiation range.
- Battery condition adjustment relative to **similar vehicles**, a downside reserve for uncertainty, **fault reserves** and **warranty** relief.
- **Value of information**: estimates how much reserve a ₹2,500 battery test would release.
- All commercial assumptions live in one **configurable JSON file**.

**Portfolio and transparency**
- Saved **appraisal history** with search, filters, sorting, delete and **side-by-side comparison** of up to three appraisals.
- **Model & trust** page: hold-out accuracy and calibration by evidence tier, method, limitations, feature importance, live monitoring and pricing assumptions.
- **36 synthetic demo cases**, clearly labelled DEMO and kept separate from real appraisals.
- Printable **battery health certificate** (browser print → PDF).

---

## Technology stack

Versions below are the ones installed and verified in the development environment.

| Area | Technologies |
|---|---|
| **Frontend** | Next.js 16.5.1 (App Router, Turbopack), React 19.3.1, TypeScript 5.5.3, Tailwind CSS 3.4.4 + custom CSS, hand-built SVG charts (no chart library) |
| **Backend** | Python 3.12, FastAPI 0.165, Uvicorn 0.56, Pydantic 2.14 + pydantic-settings, python-multipart |
| **Machine learning** | LightGBM 4.7, scikit-learn 1.8, NumPy 2.5, pandas 3.1, joblib 1.6 |
| **Document processing** | PyMuPDF (text extraction), rule-based parser (`doc_parser.py`), Google Gemini via `google-genai` 3.8 (structured JSON output, PDF vision) |
| **Database and storage** | PostgreSQL 16 (Docker), SQLAlchemy 2.1, psycopg 3; SQLite for tests; model artefacts saved with joblib |
| **External APIs** | Google Gemini (optional; default model `gemini-3.5-flash-lite`) |
| **Development tools** | pytest 9, Docker Compose, ReportLab / Pillow / Matplotlib (synthetic test-document generation) |

---

## System architecture

1. The user uploads a diagnostic report and/or service history (or types the details).
2. The backend reads each PDF with PyMuPDF; documents are analysed in parallel.
3. The rule parser and Gemini extract battery information; the results are reconciled per field.
4. Documents are merged into one validated `BatteryProfile` and consistency checks raise flags.
5. The ML engine estimates SoH (P10/P50/P90), drivers, peer benchmark and projection.
6. The pricing engine builds the itemised offer, risk flags and decision.
7. The appraisal, documents, extracted fields, prediction and audit events are stored in PostgreSQL.
8. The frontend shows the results, evidence review, appraisal history and model transparency.

```mermaid
flowchart LR
    subgraph FE["Frontend · Next.js"]
        UI_IN["New appraisal<br/>upload · quick entry · demo cases"]
        UI_DASH["Results dashboard<br/>SoH · offer · drivers · flags · review"]
        UI_PORT["Portfolio<br/>history · compare"]
        UI_TRUST["Model & trust"]
    end

    subgraph BE["Backend · FastAPI"]
        ROUTES["Appraisal API<br/>appraisal_routes.py"]
        PDF["PDF reader<br/>PyMuPDF"]
        RULES["Rule parser<br/>doc_parser.py"]
        LLM["Gemini extractor<br/>extraction.py"]
        REC["Reconcile · merge<br/>consistency checks"]
        PRICE["Pricing engine<br/>pricing.py + pricing_config.json"]
    end

    subgraph ML["ML engine · ml/"]
        ENG["engine.py<br/>imputation · quantiles · fusion<br/>drivers · projection"]
        ART[("Model bundle<br/>ml/artifacts")]
    end

    GEM(["Google Gemini API"])
    DB[("PostgreSQL<br/>appraisals · documents · fields<br/>predictions · verifications · audit")]

    UI_IN -->|PDFs / profile| ROUTES
    ROUTES --> PDF --> RULES
    PDF --> LLM
    LLM <-->|optional| GEM
    RULES --> REC
    LLM --> REC
    REC -->|BatteryProfile| ENG
    ART --> ENG
    ENG -->|SoH range + explanations| PRICE
    PRICE --> ROUTES
    ROUTES <--> DB
    ROUTES -->|report| UI_DASH
    ROUTES -->|portfolio| UI_PORT
    ROUTES -->|model card · monitoring| UI_TRUST
    UI_DASH -->|review · verification| ROUTES
```

The `BatteryProfile` schema in `backend/app/schemas.py` is the single contract shared by extraction, the
model, pricing and the UI (JSON copy in `docs/profile.schema.json`).

---

## Machine learning approach

### Training data
- **5,000 synthetic vehicles** generated by `ml/simulate_fleet.py` (simulator `synthetic-physics-v1.1`, fixed seed) across six Indian EV models: Tata Nexon EV, MG ZS EV, Hyundai Kona Electric, Tata Tiago EV, MG Comet EV and BYD Atto 3.
- The simulator applies a semi-empirical ageing model (calendar fade ~ √age plus cycle fade ~ equivalent full cycles, with chemistry, climate, fast-charging and fault effects) and adds **hidden per-vehicle variation** that no input reveals, so the model cannot look artificially perfect.
- Split: **3,500 train / 750 calibration / 750 test**.
- **Target:** battery SoH (%).

### Features (`ml/features.py`)
Vehicle age, odometer, **equivalent full cycles** (energy throughput ÷ pack size), DC fast-charge share, pack
capacity, counts of thermal / isolation / imbalance / other faults, and one-hot vehicle model, chemistry and
climate. A **measured SoH is deliberately not a feature**: it is fused afterwards, so the model learns
degradation from usage alone.

### Model (`ml/train.py`, `ml/engine.py`)
| Component | What it does |
|---|---|
| **Monotonic LightGBM centre model** (Huber loss) | SoH can never rise with age, distance, energy throughput, fast charging or faults. Constraints are verified after training. |
| **Residual quantile models** | Two LightGBM quantile models trained on 5-fold out-of-fold residuals give the P10 and P90 spread around the centre. (LightGBM doesn't allow monotone constraints with a quantile objective, hence this two-stage design.) |
| **Multiple imputation** | Missing inputs are sampled 64 times from fleet statistics; the predictions are combined into one distribution, so **unknown data widens the range** instead of being guessed. |
| **Split-conformal calibration** | A scale factor (1.0881) calibrated on held-out data targets 80% P10–P90 coverage for both full and basic evidence. |
| **Measured-SoH fusion** | A measured SoH is combined with the usage estimate by Bayesian precision weighting; a strong disagreement (z > 2.5) is flagged as an evidence conflict and widens the range. |
| **Out-of-distribution guard** | Inputs outside the training envelope (age, odometer, annual distance) widen the range and cap confidence. |
| **Explanations** | LightGBM per-feature contributions (`pred_contrib`), grouped into readable drivers in SoH points. |
| **Extras** | Peer benchmark (same model, age and distance), 6-year projection, evidence tier A/B/C, value of information. |

### Evaluation (hold-out test set, synthetic)
Read from `ml/artifacts/metrics.json`, produced by `python -m ml.train`:

| Evidence tier | n | MAE (SoH pts) | P10–P90 coverage (target 80%) | Mean range width |
|---|---|---|---|---|
| A · measured SoH fused | 295 | 0.60 | 90.8% | 2.6 pts |
| B · usage records | 750 | 1.98 | 79.1% | 6.2 pts |
| C · model, year, odometer only | 750 | 2.13 | 80.4% | 6.9 pts |
| Baseline: linear age + odometer | 750 | 2.26 | — | — |

Monotonic constraints verified: **yes**.

> [!WARNING]
> These numbers measure how well the model recovers the simulator's own labels. They are **not** evidence
> of real-world accuracy. The project's ±3% target can only be claimed after evaluation on
> technician-measured vehicles, which the **Live monitoring** panel is designed to collect.

---

## Document extraction pipeline

```mermaid
flowchart TD
    A["PDF upload"] --> B["PyMuPDF: read text, count pages"]
    B -->|has text| C["Rule parser<br/>regex + layout rules"]
    B -->|has text| D["Gemini: text + PDF<br/>JSON matching BatteryProfile"]
    B -->|scanned, no text| E["Gemini vision only"]
    C --> F["Reconcile each field"]
    D --> F
    E --> F
    F --> G["Merge documents<br/>diagnostic first, max odometer,<br/>union of faults and events"]
    G --> H["Consistency checks → risk flags"]
    H --> I["Validated BatteryProfile<br/>+ per-field evidence and confidence"]
```

- **Text PDFs:** PyMuPDF extracts the text. `doc_parser.py` detects the document type and reads fields such as model, chemistry, capacity, registration date, odometer (km or miles, Indian digit grouping), DC fast-charge share, charging sessions, climate, measured SoH, fault codes, service visits and battery events. It understands "Not recorded" / "N/A" as missing.
- **Gemini:** `extraction.py` sends the text and the PDF to Gemini with `response_schema=BatteryProfile` and temperature 0, with a 60-second timeout. `LLM_MODE` controls its use: `auto` (cross-check every document), `fallback` (only for scanned or sparse documents) or `off` (no network).
- **Scanned PDFs:** with no text layer, only Gemini's PDF vision can read them; those values get confidence 0.70 and are marked for review. Without a Gemini key, scanned documents are skipped with a clear warning, and the appraisal still runs from the readable documents.
- **Reconciliation and confidence:**

  | Situation | Source | Confidence |
  |---|---|---|
  | Parser and Gemini agree | `rules+llm` | 0.98 |
  | Parser only, Gemini didn't confirm | `rules` | parser score − 0.08 |
  | Gemini only, value found verbatim in the text | `llm` | 0.80 |
  | Gemini vision on a scanned page | `llm_vision` | 0.70, needs review |
  | Parser and Gemini disagree | `rules` | 0.55, needs review |

- **Missing or conflicting data:** missing fields stay empty (the model widens its range instead of guessing). Conflicts between documents are listed and raised as flags; the user resolves them in the evidence review table.

---

## Trade-in pricing engine

Implemented in `backend/app/pricing.py`; every commercial value is read from
**`backend/app/pricing_config.json`**, so it can be changed without code changes.

```
  base vehicle value                (used-car guide price, entered by the user or found in the documents)
+ battery condition vs peers        pack cost × (P50 SoH − expected SoH of similar vehicles) / 100
                                    (a deduction; or a premium × premium share, capped at a % of base value)
− downside reserve                  pack cost × (P50 − P10) / 100 × reserve rate × (1 − warranty relief)
− fault reserves                    fixed amount per distinct fault category
= recommended offer                 (never below 0)
```

- **Pack cost** = capacity (kWh) × cost per kWh, unless a per-model cost is configured. If capacity is missing, the model's reference capacity is used and flagged.
- **Pricing basis:** `peer_relative` (default) prices only the difference from similar vehicles, because a used-car guide price already assumes a typical battery. `absolute` deducts the full gap from 100% SoH; it is used automatically when no peer benchmark exists.
- **Warranty relief:** the remaining share of the battery warranty (years, km, SoH floor) reduces the downside reserve, up to a configured maximum.
- **Offer range:** the offer recomputed at the P10 and P90 SoH.
- **Grade** (A ≥ 90%, B ≥ 80%, C ≥ 70%, D) and a **decision**: *hold* if any critical flag, *inspect* if any warning, low confidence or tier C, otherwise *proceed*.
- If no base value is available, the SoH estimate is still produced and the offer is marked pending.

| Assumption (`pricing_config.json`) | Prototype value |
|---|---|
| `default_pack_cost_per_kwh_inr` | ₹18,000 / kWh |
| `pricing_basis` | `peer_relative` |
| `premium_share` / `premium_cap_pct_of_base` | 50% / 3% of base value |
| `uncertainty_reserve_rate` | 60% |
| `fault_reserve_inr` | thermal ₹25,000 · isolation ₹30,000 · imbalance ₹15,000 · other ₹5,000 |
| `warranty_default` | 8 years / 1,60,000 km / 70% SoH |
| `warranty_reserve_relief_max` | 40% |
| `battery_test_cost_inr` | ₹2,500 |
| `grade_thresholds` | A 90 · B 80 · C 70 |

These values are illustrative. They must be replaced with verified OEM, supplier and dealership figures
before any real use. Vehicle reference specs (capacity, chemistry, base values) are in `ml/vehicle_specs.py`
and are illustrative too.

---

## Project structure

```
voltvalue/
├── backend/
│   ├── app/
│   │   ├── main.py                # FastAPI app, lifespan, CORS, health
│   │   ├── appraisal_routes.py    # appraise, review, verification, portfolio, model card, demo samples
│   │   ├── extraction_routes.py   # /extract (single document)
│   │   ├── estimate_routes.py     # /estimate (SoH only)
│   │   ├── extraction.py          # PDF reading, Gemini, reconcile, merge, consistency checks
│   │   ├── doc_parser.py          # deterministic rule parser
│   │   ├── pricing.py             # pricing engine
│   │   ├── pricing_config.json    # commercial assumptions
│   │   ├── schemas.py             # BatteryProfile and request schemas
│   │   ├── models.py              # SQLAlchemy tables
│   │   ├── db.py                  # engine, sessions, additive schema upgrade
│   │   └── config.py              # settings from .env
│   ├── scripts/
│   │   ├── appraise_cli.py        # run an appraisal against the API from a terminal
│   │   └── test_gemini.py         # check the Gemini key and model
│   ├── tests/                     # pytest suite (SQLite, no network)
│   └── requirements.txt
├── ml/
│   ├── simulate_fleet.py          # synthetic fleet generator
│   ├── check_simulator.py         # simulator sanity checks
│   ├── vehicle_specs.py           # reference specs + ageing curve
│   ├── features.py                # feature engineering
│   ├── train.py                   # training, calibration, evaluation
│   ├── engine.py                  # runtime estimate
│   ├── predict.py                 # bundle loading
│   ├── evaluate.py
│   ├── artifacts/                 # trained bundle + metrics.json (generated, not committed)
│   └── requirements.txt
├── frontend/
│   ├── app/
│   │   ├── page.tsx               # shell, navigation, homepage
│   │   ├── layout.tsx
│   │   ├── globals.css
│   │   ├── lib/api.ts             # API client, types, formatters
│   │   └── components/            # Intake, Dashboard, Portfolio, ModelTrust, charts
│   ├── public/                    # Tekion logo
│   ├── next.config.mjs            # proxies /api to the backend
│   └── package.json
├── data/
│   ├── generated/                 # synthetic fleet (CSV, JSONL, metadata)
│   ├── test_docs/                 # 36 synthetic cases (VV-001 … VV-036): PDFs + answer keys
│   ├── generate_test_docs.py      # builds the test PDFs
│   ├── run_batch_extraction.py    # extraction benchmark
│   ├── score_extraction.py        # scores extraction against answer keys
│   └── reference_curves.csv       # published fleet-average comparison anchors
├── docs/                          # profile schema and phase notes
├── docker-compose.yml             # PostgreSQL 16
└── .env.example
```

---

## Installation and local setup (Windows)

### Prerequisites
- Python 3.11 or newer (developed on 3.12)
- Node.js 20 or newer
- Docker Desktop (for PostgreSQL)
- Optional: a Google Gemini API key

### 1. Clone and configure

```powershell
git clone <your-repository-url> voltvalue
cd voltvalue
Copy-Item .env.example .env
notepad .env
```

Set the variables in `.env` (never commit this file):

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Enables Gemini extraction and scanned-PDF reading. Leave empty to use the rule parser only. |
| `GEMINI_MODEL` | Gemini model name (default `gemini-3.5-flash-lite`). |
| `DATABASE_URL` | PostgreSQL connection string (the default matches `docker-compose.yml`). |
| `CORS_ORIGINS` | Allowed frontend origins (default `http://localhost:3000`). |
| `LLM_MODE` | `auto`, `fallback` or `off` (see [extraction](#document-extraction-pipeline)). |

The frontend reads `API_URL` (default `http://localhost:8000`, see `frontend/.env.example`).

### 2. Start PostgreSQL

```powershell
docker compose up -d db
```

Tables are created automatically when the backend starts. Upgrades only add new tables and columns;
no data is dropped.

### 3. Backend

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r ..\ml\requirements.txt
```

Train the model once (about 75 seconds; writes `ml/artifacts/`). Run it from the repository root:

```powershell
cd ..
python -m ml.train
cd backend
```

Start the API:

```powershell
uvicorn app.main:app --reload --port 8000
```

Check it at http://localhost:8000/api/health, and browse the interactive API docs at http://localhost:8000/docs.

### 4. Frontend (new terminal)

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:3000. For a production build: `npm run build` then `npm start`.

> If PowerShell blocks `Activate.ps1`, run
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or call `.\venv\Scripts\python.exe` directly.

---

## API documentation

Base URL `http://localhost:8000`. The frontend proxies `/api/*` through Next.js. Full interactive docs are at `/docs`.

### Appraisals

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/appraise` (also `/appraise`) | Extract, estimate and price from 1–5 PDFs |
| `POST` | `/api/appraisals/quick` | Appraise from typed vehicle data (no documents) |
| `GET` | `/api/appraisals/{id}/report` | Full report: profile, evidence, estimate, pricing, flags, history, audit |
| `PUT` | `/api/appraisals/{id}/review` | Save a reviewed profile and re-run estimate + price |
| `POST` | `/api/appraisals/{id}/verification` | Record a technician-measured SoH |
| `DELETE` | `/api/appraisals/{id}` | Delete an appraisal and its documents |
| `GET` | `/api/portfolio` | Appraisal list with summary KPIs (`limit`, `include_demo`) |

**`POST /api/appraise`** — `multipart/form-data`
- `files`: one or more PDFs (max 5, 20 MB each); a single `file` is also accepted
- `kinds` (optional): comma-separated `diagnostic`, `service_history`, `other` or `auto`, in file order
- `label`, `vin` (17 characters), `base_value_inr`, `battery_capacity_kwh` (all optional)

```powershell
curl.exe -X POST http://localhost:8000/api/appraise `
  -F "files=@data/test_docs/VV-001/diagnostic.pdf" `
  -F "files=@data/test_docs/VV-001/service_history.pdf" `
  -F "kinds=diagnostic,service_history" `
  -F "label=Nexon trade-in" -F "base_value_inr=650000"
```

The response is the full report. Important fields:
- `appraisal_id`, `status`, `profile` and `field_meta` (value, source, confidence and evidence for each field), `documents`
- `estimate`: `soh_p10`, `soh_p50`, `soh_p90`, `confidence`, `confidence_score`, `evidence.tier`, `drivers`, `peer_benchmark`, `projection`, `what_if_measured`
- `pricing`: `offer_inr`, `offer_range_inr`, `waterfall`, `grade`, `decision`, `risk_flags`, `warranty`, `assumptions`
- `pricing_error` (when no base value is available), `history`, `audit`, `verifications`

**`POST /api/appraisals/quick`** — JSON

```powershell
curl.exe -X POST http://localhost:8000/api/appraisals/quick -H "Content-Type: application/json" `
  -d '{\"label\":\"Walk-in Tiago\",\"profile\":{\"model\":\"tiago\",\"registration_year\":2021,\"odometer_km\":52000,\"base_value_inr\":500000}}'
```

**`PUT /api/appraisals/{id}/review`** — JSON `{ "profile": {...}, "actor": "name", "note": "...", "verified_fields": ["odometer_km"] }`

**`POST /api/appraisals/{id}/verification`** — JSON `{ "measured_soh_pct": 88.5, "method": "OBD / BMS read-out", "technician": "name", "notes": "...", "apply_to_profile": true }`

### Estimation, extraction and pricing (stateless)

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/estimate` (also `/estimate`) | SoH estimate from a `BatteryProfile` JSON |
| `POST` | `/extract` (also `/api/extract`) | Extract a profile from one PDF (`file`, optional `kind`, optional `appraisal_id` to merge into) |
| `POST` | `/api/reprice` | Recalculate an offer from `{ "profile": {...}, "estimate": {...} }` |

### Model, demo data and system

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/api/model/card` | Training data, method, metrics per evidence tier, limitations, pricing config |
| `GET` | `/api/model/monitoring` | Prediction error on technician-verified appraisals |
| `GET` | `/api/samples` | List the synthetic demo cases |
| `POST` | `/api/samples/{case_id}/appraise` | Run the full pipeline on a demo case (e.g. `VV-007`); saved as DEMO |
| `GET` | `/api/health` | Database status, model readiness, Gemini key present (true/false), `llm_mode`, extractors |
| `GET` | `/api/profile-schema` | JSON schema of `BatteryProfile` |
| `GET` | `/appraisals`, `/api/appraisals`, `/api/appraisals/{id}` | Earlier-format listing endpoints, kept for compatibility |

---

## Screenshots

Save images in `docs/screenshots/` with these names and they will appear below.

| Homepage | New appraisal / document upload |
|---|---|
| ![Homepage](docs/screenshots/homepage.png) | ![New appraisal](docs/screenshots/new-appraisal.png) |

| Battery health results | Trade-in valuation |
|---|---|
| ![Results dashboard](docs/screenshots/results-dashboard.png) | ![Trade-in valuation](docs/screenshots/trade-in-valuation.png) |

| Portfolio dashboard | Model & trust |
|---|---|
| ![Portfolio](docs/screenshots/portfolio.png) | ![Model and trust](docs/screenshots/model-trust.png) |

---

## Testing

```powershell
# Backend: 30 tests, SQLite, LLM_MODE=off (no network or API key needed)
cd backend
.\venv\Scripts\python.exe -m pytest -q

# Frontend: type check and production build
cd ..\frontend
npx tsc --noEmit
npm run build
```

The tests cover the rule parser, the extraction API (with Gemini substituted), multi-document appraisal,
consistency flags, the estimate API, pricing (including waterfall reconciliation and fault de-duplication)
and the review / verification workflow.

Rebuilding the synthetic data and test documents is described in `data/README.md`.

---

## Limitations and roadmap

**Current limitations**
- The model is trained and evaluated only on synthetic data; real-world accuracy is unknown.
- Pricing values, warranty terms and vehicle specs are illustrative prototype assumptions.
- Six EV models are supported; others are flagged and use generic behaviour.
- The rule parser is tuned to the synthetic report layouts; unfamiliar layouts rely more on Gemini.
- Scanned PDFs need a Gemini API key. On Gemini's free tier, inputs may be used for training, so use a paid tier or `LLM_MODE=off` for customer documents.
- No user authentication or role-based access yet.

**Next steps**
1. Collect technician-measured SoH through the verification workflow and retrain / recalibrate on real data.
2. Replace the pricing and vehicle assumptions with OEM, supplier and dealership data.
3. Add more vehicle models and real report layouts.
4. Add authentication and dealership-level access control before deployment.

---

Built by **Team Tektonic** for the Tekion TEK-QUBIT: Women of Impact 2026 hackathon.

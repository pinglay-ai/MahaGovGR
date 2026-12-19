# Daily Operations Manual

> **Operational Guide for Government Banking Relationship Managers (RMs), Zonal Heads, and Product Specialists (Maharashtra & Pune Regional Watch).**

---

## 1. Morning Briefing Routine (08:00 AM IST)

1. **Automated Morning Email (08:00 AM IST)**:
   Every morning at **08:00 AM IST**, the worker ingests the latest Maharashtra Government Resolutions (GRs), extracts multimodal Marathi PDF tables via **Gemini 3.8 Flash** (`ai_extractor.py`), updates the shared Turso database, and emails new **RED** and **ORANGE** banking leads.
   - Each GR is deduplicated by its unique `gr_code`, `pdf_sha256`, and `emailed_at` timestamp so teams never receive duplicate alerts on subsequent mornings.
   - If `.gov.in` or the mirror experiences an outage, a plain-text **Connectivity / Dead-Man Alert** is sent immediately instead of silent failure or synthetic numbers.

2. **Open the Shared Cloud Dashboard**:
   - **LIVE Badge (Default)**: Displays verified Maharashtra GRs, real sanctioned tranche releases, and grounded IAS officer transfers shared across all team members.
   - **Preview Demo Dataset Toggle**: Switches **only your current browser tab** into an isolated showcase sandbox for walkthroughs without altering live Turso records or morning emails.

---

## 2. Reading Financial Proofs & Corrigendum Guards

| Dashboard Field | Banking Meaning |
| :--- | :--- |
| **Current Sanctioned Release (`₹ Cr`)** | Actual funds authorized for immediate disbursement today — drives all pipeline totals and RED/ORANGE alert triggers. |
| **Total Scheme Outlay (`₹ Cr`)** | Multi-year cabinet envelope or administrative approval ceiling (tracked separately to prevent inflated pipeline numbers). |
| **Corrigendum (`Shuddhipatrak`)** | Typo fix or revalidation of an earlier GR; automatically pinned to `₹0.0 Cr` new release so funds are never double-counted. |
| **Verbatim Financial Proof & Page #** | Exact Marathi/English sentence extracted from the GR PDF with page number. Check PDFs marked `Verify_PDF` before pitching. |

---

## 3. Mapping Maharashtra GRs to Banking Products

| Trigger Pattern | Target Implementing Body | Recommended Product |
| :--- | :--- | :--- |
| **Centrally Sponsored Scheme Tranche** | State Nodal Department / SARTHI Pune | **`SNA-SPARSH` / `Single Nodal Account`** |
| **Central Sector / Autonomous Grant** | State Corporations / Universities | **`CNA` (Central Nodal Account)** |
| **Ring Road, Metro, MIDC Land / Capex** | PMRDA, MahaMetro Pune, MIDC Chakan/Hinjawadi | **`Escrow/SPV` & Landowner Payout CMS** |
| **Municipal Grant / Tax Modernization** | PMC, PCMC, Pune Smart City, ZP Pune | **`CASA Float` & Digital Tax Collection PG** |
| **Farmer / Scholarship Welfare Release** | Agriculture Dept, Social Justice, SARTHI | **`DBT Mandate` & Bulk API Disbursement** |
| **GAD IAS / Commissioner Transfer** | Incoming Commissioner / Collector / ZP CEO | **`Signatory Transition` & Courtesy Outreach** |

---

## 4. Assigning Leads & Live PDF Workbench

- **Assigning an RM (`Executive Overview`)**: Selecting an RM from the roster saves ownership to the shared cloud database.
- **Analyzing an Ad-Hoc GR (`Live AI Workbench`)**: Upload a scanned Marathi `.pdf` (up to 20 MB on Cloud Run), paste a `.gov.in` PDF URL, or paste Marathi/English text to extract instant outlay vs. release figures, verbatim proof, and product fit without modifying production records.
- **Dispatching a Test Briefing (`Daily Email Briefing`)**: Click `Send Test Briefing` and enter `TEAM_ACCESS_PASSCODE` to authorize live email delivery.

---

## 5. Historical Backfill (e.g., From Nov 1) & Automatic Daily Incremental Mode

- **One-Time / Resumable Historical Backfill (From Nov 1 Onwards)**:
  - **Via Terminal:**
    ```bash
    # Actionable financial, scheme, IAS & Pune GRs since Nov 1 (resumable in chunks; skips any existing gr_code)
    .venv/bin/python processor.py --since 2026-11-01 --financial-only --max-items 100
    # Or process ALL unseen GRs since Nov 1 in one pass:
    .venv/bin/python processor.py --since 2026-11-01 --financial-only --all
    ```
  - **Via GitHub Cloud UI (No Terminal Needed):** Open **GitHub -> Actions -> Daily Maharashtra Government Intelligence Run -> Run workflow**, enter `2026-11-01` in `since_date` (and e.g. `150` in `max_items`), and click **Run workflow**.
  - Historical GRs older than 2 days are automatically archived in `emailed_at` + `data/run_ledger.json` so they populate the dashboard immediately **without** spamming the next morning's 08:00 AM email.
- **Automatic Incremental Runs Thereafter (`python processor.py` / 08:00 AM Cron / `Sync Latest GRs`)**:
  - Every subsequent run with no `--since` flag automatically computes `since_date = last_completed_run_date - 1 day` (catching late-evening `.gov.in` uploads AND automatically healing multi-day outages/weekends) while excluding every `gr_code` already stored in Turso before downloading PDFs or calling Gemini.

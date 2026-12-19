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

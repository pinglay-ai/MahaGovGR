from __future__ import annotations

"""
ingestion.py
================================================================================
3-Tier Live Data Ingestion Waterfall for Maharashtra Government Resolutions (GRs).
- Tier 1 (`tier1_playwright`): Headless Chromium scrape of gr.maharashtra.gov.in
  (optional runtime import so Vercel serverless never bundles Playwright).
- Tier 2 (`tier2_orgpedia`): GitHub REST & raw content mirror from orgpedia/mahGRs
  and org:orgpedia Maharashtra GR department/index repositories.
- Zero synthetic or mock fallback data: if all live tiers fail, returns
  `([], last_commit_hash or "", "failed", exact_error_message)`.
================================================================================
"""

import datetime
import hashlib
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
import urllib3
import yaml

from ai_extractor import safe_fetch_pdf_bytes
from database import ist_today

try:
    import certifi

    _CA_BUNDLE: bool | str = certifi.where()
except ImportError:  # pragma: no cover
    _CA_BUNDLE = True

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ingestion")

GOV_PORTAL_URL = "https://gr.maharashtra.gov.in/1145/Government-Resolutions"
GOV_BASE_URL = "https://gr.maharashtra.gov.in"
MAHAIAS_PORTAL_URL = "https://mahaias.maharashtra.gov.in/mahaias/public/notification"
MAHAIAS_NOTICE_API = "https://mahaias.maharashtra.gov.in/mahaias/appcontroller/notice/{month_year}"
MAX_INGEST_PDF_BYTES = 15 * 1024 * 1024  # 15 MB cap per ingested PDF

_DEPT_CODE_MAP: Dict[str, Tuple[str, str]] = {
    "urban development": ("UDD", "Urban Development Department"),
    "mahurb": ("UDD", "Urban Development Department"),
    "public works": ("PWD", "Public Works Department"),
    "mahpwd": ("PWD", "Public Works Department"),
    "rural development": ("RDD", "Rural Development Department"),
    "mahrdd": ("RDD", "Rural Development Department"),
    "mahrural": ("RDD", "Rural Development Department"),
    "water resources": ("WRD", "Water Resources Department"),
    "mahwater": ("WRD", "Water Resources Department"),
    "water supply": ("WSSD", "Water Supply & Sanitation Department"),
    "mahsanit": ("WSSD", "Water Supply & Sanitation Department"),
    "agriculture": ("AGR", "Agriculture & Farmers Welfare"),
    "mahagri": ("AGR", "Agriculture & Farmers Welfare"),
    "medical education": ("MED", "Medical Education & Drugs"),
    "mahmed": ("MED", "Medical Education & Drugs"),
    "public health": ("PHD", "Public Health Department"),
    "mahhea": ("PHD", "Public Health Department"),
    "school education": ("EDU", "School Education & Sports"),
    "mahedu": ("EDU", "School Education & Sports"),
    "higher and technical": ("HTE", "Higher & Technical Education"),
    "mahtech": ("HTE", "Higher & Technical Education"),
    "industries": ("IND", "Industries, Energy & Labour"),
    "energy": ("IND", "Industries, Energy & Labour"),
    "labour": ("IND", "Industries, Energy & Labour"),
    "mahind": ("IND", "Industries, Energy & Labour"),
    "mahenergy": ("IND", "Industries, Energy & Labour"),
    "social justice": ("SJD", "Social Justice & Special Assistance"),
    "mahsoc": ("SJD", "Social Justice & Special Assistance"),
    "tribal development": ("TRD", "Tribal Development Department"),
    "mahtrib": ("TRD", "Tribal Development Department"),
    "home department": ("HOM", "Home Department"),
    "mahhome": ("HOM", "Home Department"),
    "finance": ("FIN", "Finance Department"),
    "mahfin": ("FIN", "Finance Department"),
    "planning": ("PLN", "Planning Department"),
    "mahplan": ("PLN", "Planning Department"),
    "general administration": ("GAD", "General Administration Department"),
    "mahadmin": ("GAD", "General Administration Department"),
    "revenue": ("RFD", "Revenue & Forest Department"),
    "mahrev": ("RFD", "Revenue & Forest Department"),
}

_ORGPEDIA_PRIORITY_DEPTS = (
    "mahurb",
    "mahfin",
    "mahplan",
    "mahadmin",
    "mahpwd",
    "mahrural",
    "mahwater",
    "mahsanit",
    "mahagri2026",
    "mahind2026",
    "mahenergy2026",
    "mahmed2026",
    "mahhea",
    "mahtech",
    "mahrev",
    "mahsoc",
    "mahtrib",
    "mahhome",
    "mahedu2026",
)

_FINANCIAL_SIGNAL_KEYWORDS = (
    "crore",
    "lakh",
    "fund",
    "sanction",
    "release",
    "disbursement",
    "grant",
    "subsidy",
    "approval",
    "outlay",
    "budget",
    "escrow",
    "nodal",
    "ias",
    "transfer",
    "posting",
    "posted",
    "promotion",
    "collector",
    "commissioner",
    "pune",
    "pmrda",
    "pmc",
    "pcmc",
    "pimpri",
    "sarthi",
    "midc",
    "mahametro",
    "निधी",
    "कोटी",
    "लक्ष",
    "लाख",
    "मंजुरी",
    "वितरित",
    "अनुदान",
    "बदली",
    "पदस्थापना",
    "नियुक्ती",
    "जिल्हाधिकारी",
    "आयुक्त",
    "मुख्य कार्यकारी",
    "भा.प्र.से",
    "पुणे",
    "सारथी",
    "पिंपरी",
)


def _in_date_window(gr_date: str, since_date: Optional[str], until_date: Optional[str]) -> bool:
    if since_date and gr_date < since_date:
        return False
    if until_date and gr_date > until_date:
        return False
    return True


def _matches_financial_signal(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _FINANCIAL_SIGNAL_KEYWORDS)


def normalize_gr_code(raw_code: Optional[str], fallback_seed: str = "") -> str:
    """
    Returns official 14-to-22 digit Maharashtra GR unique code if present;
    otherwise deterministic `ORG-<sha1[:14]>`.
    """
    probe = f"{raw_code or ''} {fallback_seed or ''}"
    digit_match = re.search(r"(?<!\d)(\d{14,22})(?!\d)", probe)
    if digit_match:
        return digit_match.group(1)

    cleaned = (raw_code or "").strip()
    if cleaned and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-]{3,60}", cleaned) and not cleaned.lower().endswith(
        (".txt", ".pdf", ".json")
    ):
        if cleaned.upper().startswith(("ORG-", "GR-", "DEMO-")):
            return cleaned[:64]

    seed = (fallback_seed or cleaned or "maharashtra-gr").encode("utf-8", errors="ignore")
    digest = hashlib.sha1(seed).hexdigest()[:14]
    return f"ORG-{digest}"


def normalize_date_str(raw_date: Optional[str]) -> str:
    """Normalizes YYYY-MM-DD, DD-MM-YYYY, DD/MM/YYYY, or DD-Mon-YYYY into ISO YYYY-MM-DD."""
    if not raw_date:
        return datetime.date.today().isoformat()
    text = raw_date.strip()
    iso_m = re.search(r"\b(\d{4})[-/](\d{2})[-/](\d{2})\b", text)
    if iso_m:
        return f"{iso_m.group(1)}-{iso_m.group(2)}-{iso_m.group(3)}"
    dmy_m = re.search(r"\b(\d{2})[-/](\d{2})[-/](\d{4})\b", text)
    if dmy_m:
        return f"{dmy_m.group(3)}-{dmy_m.group(2)}-{dmy_m.group(1)}"
    for fmt in ("%d %b %Y", "%d-%b-%Y", "%d %B %Y"):
        try:
            return datetime.datetime.strptime(text[:20], fmt).date().isoformat()
        except ValueError:
            continue
    code_m = re.search(r"(?<!\d)(20\d{2})(0[1-9]|1[0-2])([0-2]\d|3[01])\d{6,}", text)
    if code_m:
        return f"{code_m.group(1)}-{code_m.group(2)}-{code_m.group(3)}"
    return datetime.date.today().isoformat()


def resolve_dept_info(raw_dept: Optional[str]) -> Tuple[str, str]:
    """Maps raw department strings or slugs to (code, clean_name)."""
    cleaned = (raw_dept or "").replace("_", " ").strip()
    lower = cleaned.lower()
    for key, val in _DEPT_CODE_MAP.items():
        if key in lower:
            return val
    if cleaned:
        alpha_only = re.sub(r"\([^)]*\)", " ", cleaned)
        words = [w for w in re.split(r"[^A-Za-z]+", alpha_only) if w and w.lower() not in ("department", "of", "and")]
        code = "".join(w[0] for w in words[:4]).upper() or "GEN"
        clean_title = re.sub(r"\s*\(\d{4}[^)]*\)\s*", "", cleaned).strip() or cleaned
        return code[:10], clean_title
    return "GAD", "General Administration Department"


class BaseIngestionSource(ABC):
    """Abstract Base Class for Government Intelligence ingestion sources."""

    @abstractmethod
    def fetch_latest_updates(
        self,
        last_commit_hash: Optional[str] = None,
        max_items: int = 25,
        allow_playwright: bool = True,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str, str, Optional[str]]:
        """Returns `(records, new_cursor, tier_used, error_detail)`."""


class MahGRsGitHubSource(BaseIngestionSource):
    """
    3-Tier Live Ingestion Engine for Maharashtra Government Resolutions:
      - Tier 1 (`tier1_playwright`): Direct `gr.maharashtra.gov.in` Chromium scraper.
      - Tier 2 (`tier2_orgpedia`): GitHub REST API + raw mirror (`orgpedia/mahGRs` & `org:orgpedia` repos).
      - Tier 3 (`failed`): Clean failure telemetry with zero synthetic records.
    """

    def __init__(self, config_path: str = "config.yaml"):
        self.config = self._load_config(config_path)
        ing_cfg = self.config.get("ingestion", {})
        prim_cfg = ing_cfg.get("primary_source", {})
        portal_cfg = ing_cfg.get("gov_portal", {})

        self.gov_portal_url = portal_cfg.get("url", GOV_PORTAL_URL)
        self.mahaias_portal_url = ing_cfg.get("mahaias_portal", {}).get("url", MAHAIAS_PORTAL_URL)
        self.owner = prim_cfg.get("repo_owner", "orgpedia")
        self.repo = prim_cfg.get("repo_name", "mahGRs")
        self.live_index_repo = prim_cfg.get("live_index_repo", "mahgetNewGRs3")
        self.branch = prim_cfg.get("branch", "main")
        self.batch_size = int(prim_cfg.get("batch_size", 25))
        self.github_token = (os.getenv("GITHUB_TOKEN") or "").strip() or None

    def _load_config(self, path: str) -> Dict[str, Any]:
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        return {}

    def _get_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Kotak-GBD-Maharashtra-Intel-Monitor/2.0",
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        if extra:
            headers.update(extra)
        return headers

    def fetch_latest_updates(
        self,
        last_commit_hash: Optional[str] = None,
        max_items: int = 25,
        allow_playwright: bool = True,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str, str, Optional[str]]:
        """
        Executes 3-Tier Live Ingestion Waterfall with date-window filtering and upfront `gr_code` deduplication.
        Returns `(records, new_cursor, tier_used, error_detail)`.
        NEVER returns synthetic or sample GRs.
        """
        limit = max(1, int(max_items or self.batch_size or 25))
        seen_skip = set(exclude_codes or set())
        errors: List[str] = []
        is_historical_backfill = bool(
            since_date and since_date < (datetime.date.today() - datetime.timedelta(days=5)).isoformat()
        )

        # ------------------------------------------------------------------
        # Tier 1: Direct gr.maharashtra.gov.in via headless Playwright
        # (Skip front-page-only scrape when backfilling multi-week historical ranges)
        # ------------------------------------------------------------------
        if allow_playwright and not is_historical_backfill:
            t1_records, t1_cursor, t1_err = self._fetch_tier1_playwright(
                last_cursor=last_commit_hash,
                max_items=limit,
                since_date=since_date,
                until_date=until_date,
                exclude_codes=seen_skip,
                financial_only=financial_only,
            )
            if t1_err is None and t1_records:
                logger.info("Tier 1 (Playwright .gov.in) ingested %d live unseen GRs.", len(t1_records))
                return t1_records, t1_cursor, "tier1_playwright", None
            if t1_err:
                errors.append(f"Tier1(gov.in): {t1_err}")
                logger.warning("Tier 1 fallback triggered: %s", t1_err)

        # ------------------------------------------------------------------
        # Tier 2: Orgpedia GitHub mirror (mahgetNewGRs3 + mahGRs)
        # ------------------------------------------------------------------
        t2_records, t2_cursor, t2_err, t2_truncated = self._fetch_tier2_orgpedia(
            last_commit_hash=last_commit_hash,
            max_items=limit,
            since_date=since_date,
            until_date=until_date,
            exclude_codes=seen_skip,
            financial_only=financial_only,
        )
        if t2_err is None:
            tier_label = "partial_window" if t2_truncated else "tier2_orgpedia"
            logger.info(
                "Tier 2 (Orgpedia GitHub) completed with %d unseen GRs (tier=%s, since=%s, until=%s, cursor=%s).",
                len(t2_records),
                tier_label,
                since_date or "latest",
                until_date or "today",
                t2_cursor[:12],
            )
            return t2_records, t2_cursor, tier_label, None

        errors.append(f"Tier2(orgpedia): {t2_err}")
        combined_error = " | ".join(errors)
        logger.error("All live ingestion tiers failed: %s", combined_error)
        return [], last_commit_hash or "", "failed", combined_error

    # ==========================================================================
    # Direct Official GAD MahaIAS Transfer Portal (JSON, 0 Playwright, 0 tokens)
    # ==========================================================================
    def fetch_mahaias_transfer_notices(
        self,
        months_back: int = 1,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """
        Fetches official Maharashtra IAS transfer notices from the public GAD
        MahaIAS JSON endpoint (`/mahaias/appcontroller/notice/{Month-YYYY}`).
        Returns `(notices, error_detail)`.
        """
        today = ist_today()
        target_months: List[datetime.date] = []
        base_first = today.replace(day=1)

        if since_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", since_date.strip()[:10]):
            start_d = datetime.date.fromisoformat(since_date.strip()[:10]).replace(day=1)
            end_d = (
                datetime.date.fromisoformat(until_date.strip()[:10]).replace(day=1)
                if until_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", until_date.strip()[:10])
                else base_first
            )
            cur = end_d
            while cur >= start_d and len(target_months) < 12:
                target_months.append(cur)
                cur = (cur - datetime.timedelta(days=1)).replace(day=1)
        else:
            count = max(1, months_back + (1 if today.day <= 5 else 0))
            cur = base_first
            for _ in range(count):
                target_months.append(cur)
                cur = (cur - datetime.timedelta(days=1)).replace(day=1)

        notices: List[Dict[str, Any]] = []
        errors: List[str] = []
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json,text/plain,*/*",
            "Referer": self.mahaias_portal_url,
        }

        for m_date in target_months:
            month_year = m_date.strftime("%B-%Y")
            url = MAHAIAS_NOTICE_API.format(month_year=month_year)
            resp = None
            last_err: Optional[Exception] = None
            # Scoped certifi-first TLS fallback matching `*.maharashtra.gov.in` policy
            for verify_ssl in (_CA_BUNDLE, False):
                try:
                    resp = requests.get(url, headers=headers, timeout=(4.0, 15.0), verify=verify_ssl)
                    last_err = None
                    break
                except requests.exceptions.SSLError as exc:
                    last_err = exc
                    continue
                except requests.RequestException as exc:
                    last_err = exc
                    break
            if resp is None:
                errors.append(f"{month_year}: {type(last_err).__name__}: {last_err}")
                continue
            if resp.status_code != 200:
                errors.append(f"{month_year}: HTTP {resp.status_code}")
                continue
            try:
                payload = resp.json()
            except ValueError as exc:
                errors.append(f"{month_year}: invalid JSON ({exc})")
                continue
            if not isinstance(payload, list):
                errors.append(f"{month_year}: unexpected JSON shape")
                continue

            for entry in payload:
                if not isinstance(entry, dict):
                    continue
                n_date = normalize_date_str(str(entry.get("date") or entry.get("title") or ""))
                if not _in_date_window(n_date, since_date, until_date):
                    continue
                notices.append(
                    {
                        "date": n_date,
                        "title": str(entry.get("title") or f"IAS Transfer order {n_date}").strip(),
                        "details": str(entry.get("details") or "").strip(),
                        "transferpdf": str(entry.get("transferpdf") or "").strip(),
                        "noticepdf": str(entry.get("noticepdf") or "").strip(),
                        "source_url": self.mahaias_portal_url,
                        "source_type": "MahaIAS_GAD",
                    }
                )

        if errors and not notices:
            err_msg = "MahaIAS fetch failed: " + "; ".join(errors)
            logger.warning(err_msg)
            return [], err_msg
        if errors:
            logger.warning("MahaIAS partial errors: %s", "; ".join(errors))
        return notices, ("; ".join(errors) if errors else None)

    # ==========================================================================
    # Tier 1: Headless Chromium on gr.maharashtra.gov.in
    # ==========================================================================
    def _fetch_tier1_playwright(
        self,
        last_cursor: Optional[str],
        max_items: int,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except ImportError:
            return [], "", "Playwright package not installed in current runtime"

        records: List[Dict[str, Any]] = []
        seen_codes: set[str] = set(exclude_codes or set())

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
                )
                try:
                    context = browser.new_context(
                        ignore_https_errors=True,
                        user_agent=(
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
                        ),
                    )
                    page = context.new_page()
                    resp = page.goto(self.gov_portal_url, wait_until="domcontentloaded", timeout=25000)
                    if resp and resp.status >= 400:
                        return [], "", f"gr.maharashtra.gov.in returned HTTP {resp.status}"

                    try:
                        page.wait_for_selector("table tr, a[href*='.pdf']", timeout=8000)
                    except Exception:
                        pass

                    raw_rows = page.evaluate(
                        """() => {
                            const out = [];
                            const rows = Array.from(document.querySelectorAll('table tr'));
                            for (const tr of rows) {
                                const link = tr.querySelector("a[href*='.pdf'], a[href*='Upload']");
                                const cells = Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || '').trim());
                                if (!link && cells.length < 3) continue;
                                out.push({
                                    cells,
                                    text: (tr.innerText || '').trim(),
                                    href: link ? (link.getAttribute('href') || '') : ''
                                });
                            }
                            return out;
                        }"""
                    )

                    for row in raw_rows or []:
                        if len(records) >= max_items:
                            break
                        href = (row.get("href") or "").strip()
                        row_text = (row.get("text") or "").strip()
                        cells: List[str] = row.get("cells") or []
                        if not href and not re.search(r"\d{14,22}", row_text):
                            continue

                        pdf_url = urljoin(GOV_BASE_URL, href) if href else ""
                        gr_code = normalize_gr_code(pdf_url or row_text, fallback_seed=row_text)
                        if last_cursor and last_cursor == f"gov-{gr_code}":
                            break
                        if gr_code in seen_codes:
                            continue
                        seen_codes.add(gr_code)

                        dept_raw = cells[1] if len(cells) > 2 else "Government of Maharashtra"
                        subj_raw = cells[2] if len(cells) > 2 else row_text[:300]
                        date_raw = next((c for c in cells if re.search(r"\d{2}[-/]\d{2}[-/]\d{4}", c)), gr_code)

                        dept_code, dept_name = resolve_dept_info(dept_raw)
                        gr_date = normalize_date_str(date_raw)
                        if not _in_date_window(gr_date, since_date, until_date):
                            continue
                        if financial_only and not _matches_financial_signal(f"{dept_name} {subj_raw}"):
                            continue
                        if not pdf_url and re.fullmatch(r"\d{14,22}", gr_code):
                            pdf_url = f"{GOV_BASE_URL}/Site/Upload/Government%20Resolutions/English/{gr_code}.pdf"

                        pdf_bytes: Optional[bytes] = None
                        if pdf_url:
                            try:
                                pdf_bytes, pdf_url = safe_fetch_pdf_bytes(
                                    pdf_url, gr_code=gr_code, max_bytes=MAX_INGEST_PDF_BYTES, timeout=(3.5, 10.0)
                                )
                            except Exception:
                                pdf_bytes = None
                        sha256_hex = (
                            hashlib.sha256(pdf_bytes).hexdigest()
                            if pdf_bytes
                            else hashlib.sha256(f"{gr_code}:{subj_raw}".encode("utf-8")).hexdigest()
                        )

                        records.append(
                            {
                                "gr_code": gr_code,
                                "gr_number": f"GR-{dept_code}-{gr_code[-8:]}",
                                "gr_date": gr_date,
                                "department_code": dept_code,
                                "department_name": dept_name,
                                "subject_en": subj_raw or f"Maharashtra Government Resolution {gr_code}",
                                "subject_mr": subj_raw if re.search(r"[\u0900-\u097F]", subj_raw) else "",
                                "raw_text_en": subj_raw,
                                "raw_text_mr": subj_raw if re.search(r"[\u0900-\u097F]", subj_raw) else "",
                                "file_path": f"gov_portal/{dept_code}/{gr_code}.pdf",
                                "source_url": pdf_url,
                                "pdf_bytes": pdf_bytes,
                                "pdf_sha256": sha256_hex,
                            }
                        )
                finally:
                    browser.close()

            if not records:
                return [], "", "No GR rows extracted from gr.maharashtra.gov.in portal"
            cursor = f"gov-{records[0]['gr_code']}"
            return records, cursor, None
        except Exception as exc:
            return [], "", f"{type(exc).__name__}: {exc}"

    # ==========================================================================
    # Tier 2: Orgpedia GitHub Mirror (orgpedia/mahGRs + org:orgpedia repos)
    # ==========================================================================
    def _fetch_tier2_orgpedia(
        self,
        last_commit_hash: Optional[str],
        max_items: int,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str, Optional[str], bool]:
        http_errors: List[str] = []
        any_api_ok = False
        records_by_code: Dict[str, Dict[str, Any]] = {}
        latest_cursor = ""
        skip_codes = set(exclude_codes or set())

        # 2A. Check live daily Orgpedia index (`orgpedia/mahgetNewGRs3`) first for 2025/2026 GRs
        idx_sha, idx_status, idx_err = self._get_repo_latest_sha(self.owner, self.live_index_repo)
        if idx_sha:
            any_api_ok = True
            latest_cursor = idx_sha
            if since_date or not (last_commit_hash and last_commit_hash == idx_sha):
                self._collect_from_mahgetnew_jsonl(
                    owner=self.owner,
                    repo=self.live_index_repo,
                    ref=idx_sha,
                    max_items=max_items,
                    records_by_code=records_by_code,
                    since_date=since_date,
                    until_date=until_date,
                    exclude_codes=skip_codes,
                    financial_only=financial_only,
                )
        elif idx_err:
            http_errors.append(f"{self.owner}/{self.live_index_repo}: {idx_err}")

        # 2B. Supplement from `orgpedia/mahGRs` if additional records are needed
        mahgrs_sha, mahgrs_status, mahgrs_err = self._get_repo_latest_sha(self.owner, self.repo)
        if mahgrs_sha:
            any_api_ok = True
            if not latest_cursor:
                latest_cursor = mahgrs_sha
            if len(records_by_code) < max_items and (since_date or not (last_commit_hash and last_commit_hash == mahgrs_sha)):
                self._collect_from_mahgrs_repo(
                    owner=self.owner,
                    repo=self.repo,
                    latest_sha=mahgrs_sha,
                    last_commit_hash=None if since_date else last_commit_hash,
                    max_items=max_items,
                    records_by_code=records_by_code,
                    http_errors=http_errors,
                    since_date=since_date,
                    until_date=until_date,
                    exclude_codes=skip_codes,
                    financial_only=financial_only,
                )
        elif mahgrs_err:
            http_errors.append(f"{self.owner}/{self.repo}: {mahgrs_err}")

        # 2C. Dynamic `org:orgpedia` discovery fallback when primary repos 404 or moved
        if (mahgrs_status == 404 or not any_api_ok) and len(records_by_code) < max_items:
            discovered = self._discover_orgpedia_repos(http_errors)
            for repo_full_name, default_branch in discovered:
                if len(records_by_code) >= max_items:
                    break
                any_api_ok = True
                owner, repo_name = repo_full_name.split("/", 1)
                sha, _, _ = self._get_repo_latest_sha(owner, repo_name, branch_hint=default_branch)
                if sha:
                    if not latest_cursor:
                        latest_cursor = sha
                    self._collect_from_mahgrs_repo(
                        owner=owner,
                        repo=repo_name,
                        latest_sha=sha,
                        last_commit_hash=None,
                        max_items=max_items,
                        records_by_code=records_by_code,
                        http_errors=http_errors,
                        since_date=since_date,
                        until_date=until_date,
                        exclude_codes=skip_codes,
                        financial_only=financial_only,
                    )

        if not any_api_ok:
            err_msg = "; ".join(http_errors) if http_errors else "Unable to reach GitHub Orgpedia repositories"
            return [], last_commit_hash or "", err_msg, False

        sorted_records = sorted(
            records_by_code.values(),
            key=lambda r: (str(r.get("gr_date") or ""), str(r.get("gr_code") or "")),
            reverse=True,
        )
        was_truncated = len(sorted_records) > max_items
        final_records = sorted_records[:max_items]
        pdf_budget = min(len(final_records), int(os.getenv("INGEST_PDF_BUDGET", str(len(final_records)))))
        for rec in final_records[:pdf_budget]:
            if rec.get("pdf_bytes") is None and rec.get("source_url", "").lower().endswith(".pdf"):
                try:
                    pdf_bytes, resolved_url = safe_fetch_pdf_bytes(
                        rec["source_url"],
                        gr_code=rec["gr_code"],
                        max_bytes=MAX_INGEST_PDF_BYTES,
                        timeout=(3.5, 10.0),
                    )
                    rec["pdf_bytes"] = pdf_bytes
                    rec["source_url"] = resolved_url
                    rec["pdf_sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
                except Exception as exc:
                    logger.debug("PDF download skipped for %s: %s", rec["gr_code"], exc)

        return final_records, latest_cursor or (last_commit_hash or ""), None, was_truncated

    def _get_repo_latest_sha(
        self,
        owner: str,
        repo: str,
        branch_hint: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[int], Optional[str]]:
        urls = [f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=1"]
        if branch_hint:
            urls.append(f"https://api.github.com/repos/{owner}/{repo}/commits/{branch_hint}")

        last_status: Optional[int] = None
        last_err: Optional[str] = None
        for url in urls:
            try:
                res = requests.get(url, headers=self._get_headers(), timeout=12)
                last_status = res.status_code
                if res.status_code == 200:
                    payload = res.json()
                    if isinstance(payload, list) and payload:
                        sha = payload[0].get("sha")
                        if sha:
                            return str(sha), 200, None
                    elif isinstance(payload, dict) and payload.get("sha"):
                        return str(payload["sha"]), 200, None
                else:
                    last_err = f"HTTP {res.status_code}"
                    if res.status_code == 404 and url.endswith("per_page=1"):
                        break
            except requests.RequestException as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                break
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                break
        return None, last_status, last_err

    def _discover_orgpedia_repos(self, http_errors: List[str]) -> List[Tuple[str, str]]:
        search_url = "https://api.github.com/search/repositories?q=org:orgpedia+mah+in:name&sort=updated&per_page=6"
        try:
            res = requests.get(search_url, headers=self._get_headers(), timeout=12)
            if res.status_code == 200:
                items = res.json().get("items") or []
                return [
                    (item["full_name"], item.get("default_branch", "main"))
                    for item in items
                    if isinstance(item, dict) and item.get("full_name")
                ]
            http_errors.append(f"org:orgpedia search HTTP {res.status_code}")
        except Exception as exc:
            http_errors.append(f"org:orgpedia search {type(exc).__name__}: {exc}")
        return []

    def _collect_from_mahgrs_repo(
        self,
        owner: str,
        repo: str,
        latest_sha: str,
        last_commit_hash: Optional[str],
        max_items: int,
        records_by_code: Dict[str, Dict[str, Any]],
        http_errors: List[str],
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> None:
        files: List[Dict[str, Any]] = []
        valid_prev_sha = bool(last_commit_hash and re.fullmatch(r"[0-9a-fA-F]{7,40}", last_commit_hash))

        if valid_prev_sha and last_commit_hash != latest_sha:
            cmp_url = f"https://api.github.com/repos/{owner}/{repo}/compare/{last_commit_hash}...{latest_sha}"
            try:
                res = requests.get(cmp_url, headers=self._get_headers(), timeout=15)
                if res.status_code == 200:
                    files = res.json().get("files") or []
            except Exception as exc:
                logger.warning("GitHub compare failed (%s), falling back to commit inspection.", exc)

        # First-run (`last_commit_hash is None`) or empty diff -> inspect latest commit files
        if not files:
            commit_url = f"https://api.github.com/repos/{owner}/{repo}/commits/{latest_sha}"
            try:
                res = requests.get(commit_url, headers=self._get_headers(), timeout=15)
                if res.status_code == 200:
                    files = res.json().get("files") or []
                else:
                    http_errors.append(f"commit {latest_sha[:7]} HTTP {res.status_code}")
            except Exception as exc:
                http_errors.append(f"commit {latest_sha[:7]} {type(exc).__name__}: {exc}")

        txt_files = [
            f for f in files
            if str(f.get("filename") or "").endswith((".pdf.en.txt", ".pdf.mr.txt", ".en.txt", ".mr.txt", ".txt"))
        ]
        json_files = [f for f in files if str(f.get("filename") or "").endswith("GRs-new.json")]
        # Prefer newer GR timestamps (e.g. 2026*/2025*) and fast text files before multi-MB JSON indexes
        txt_files.sort(key=lambda x: os.path.basename(str(x.get("filename") or "")), reverse=True)
        ordered_files = txt_files + (json_files if not txt_files else [])

        for f_info in ordered_files:
            if len(records_by_code) >= max_items:
                break
            filename = str(f_info.get("filename") or "")
            if not filename:
                continue
            raw_url = f_info.get("raw_url") or f"https://raw.githubusercontent.com/{owner}/{repo}/{latest_sha}/{filename}"

            if filename.endswith("GRs-new.json"):
                self._ingest_grs_new_json(
                    raw_url,
                    filename,
                    max_items,
                    records_by_code,
                    since_date=since_date,
                    until_date=until_date,
                    exclude_codes=exclude_codes,
                    financial_only=financial_only,
                )
            elif filename.endswith((".pdf.en.txt", ".pdf.mr.txt", ".en.txt", ".mr.txt", ".txt")):
                probe_code = normalize_gr_code(filename, fallback_seed=filename)
                if exclude_codes and probe_code in exclude_codes:
                    continue
                try:
                    c_res = requests.get(raw_url, headers={"User-Agent": "Kotak-GBD-Intel"}, timeout=10)
                    if c_res.status_code == 200 and c_res.text.strip():
                        self._merge_text_file_record(
                            owner,
                            repo,
                            latest_sha,
                            filename,
                            c_res.text,
                            records_by_code,
                            since_date=since_date,
                            until_date=until_date,
                            exclude_codes=exclude_codes,
                            financial_only=financial_only,
                        )
                except Exception as exc:
                    logger.debug("Skipping %s: %s", filename, exc)

    def _ingest_grs_new_json(
        self,
        raw_url: str,
        filename: str,
        max_items: int,
        records_by_code: Dict[str, Dict[str, Any]],
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> None:
        try:
            res = requests.get(raw_url, headers={"User-Agent": "Kotak-GBD-Intel"}, timeout=12)
            if res.status_code != 200:
                return
            items = res.json()
            if not isinstance(items, list):
                return
            scan_slice = items if since_date else items[-min(len(items), max_items * 3):]
            for entry in reversed(scan_slice):
                if len(records_by_code) >= max_items:
                    break
                if not isinstance(entry, dict):
                    continue
                raw_code = str(entry.get("Unique Code") or entry.get("unique_code") or "").strip()
                title = str(entry.get("Title") or entry.get("title") or "").strip()
                title_mr = str(entry.get("Title_mr") or entry.get("title_mr") or "").strip()
                if not title_mr and re.search(r"[\u0900-\u097F]", title):
                    title_mr = title
                dl_url = str(entry.get("Download") or entry.get("source_url") or "").strip()
                if not raw_code and not title:
                    continue
                gr_code = normalize_gr_code(raw_code or dl_url, fallback_seed=f"{filename}:{title}")
                if gr_code in records_by_code or (exclude_codes and gr_code in exclude_codes):
                    continue
                dept_raw = str(entry.get("Department Name") or filename.split("/")[1] if "/" in filename else "")
                dept_code, dept_name = resolve_dept_info(dept_raw)
                gr_date = normalize_date_str(str(entry.get("G.R. Date") or entry.get("gr_date") or gr_code))
                if not _in_date_window(gr_date, since_date, until_date):
                    continue
                if financial_only and not _matches_financial_signal(f"{dept_name} {title}"):
                    continue
                source_url = dl_url or (
                    f"{GOV_BASE_URL}/Site/Upload/Government%20Resolutions/English/{gr_code}.pdf"
                    if re.fullmatch(r"\d{14,22}", gr_code)
                    else raw_url
                )
                records_by_code[gr_code] = {
                    "gr_code": gr_code,
                    "gr_number": f"GR-{dept_code}-{gr_code[-8:]}",
                    "gr_date": gr_date,
                    "department_code": dept_code,
                    "department_name": dept_name,
                    "subject_en": title or f"Government Resolution {gr_code}",
                    "subject_mr": title_mr,
                    "raw_text_en": f"Department: {dept_name}\nGR Unique Code: {gr_code}\nDate: {gr_date}\nSubject: {title}",
                    "raw_text_mr": f"विभाग: {dept_name}\nविषय: {title_mr}" if title_mr else "",
                    "file_path": filename,
                    "source_url": source_url,
                    "pdf_bytes": None,
                    "pdf_sha256": hashlib.sha256(f"{gr_code}:{title}".encode("utf-8")).hexdigest(),
                }
        except Exception as exc:
            logger.debug("Could not parse %s: %s", filename, exc)

    def _collect_from_mahgetnew_jsonl(
        self,
        owner: str,
        repo: str,
        ref: str,
        max_items: int,
        records_by_code: Dict[str, Dict[str, Any]],
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> None:
        today = datetime.date.today()
        start_yr = int(since_date[:4]) if (since_date and since_date[:4].isdigit()) else today.year
        end_yr = int(until_date[:4]) if (until_date and until_date[:4].isdigit()) else today.year
        years = list(range(end_yr, start_yr - 1, -1))
        if not since_date and today.year != 2026 and 2026 not in years:
            years.append(2026)

        is_wide_window = bool(since_date and since_date < (today - datetime.timedelta(days=7)).isoformat())
        # Collect across all priority departments before sorting globally by date desc so newest unseen GRs win
        scan_cap = max(max_items * 6, 300) if since_date else max(max_items * 2, 50)
        per_dept = max_items if is_wide_window else max(4, (max_items // 3) + 2)

        for dept_slug in _ORGPEDIA_PRIORITY_DEPTS:
            if len(records_by_code) >= scan_cap:
                break
            added_for_dept = 0
            for yr in years:
                if added_for_dept >= per_dept or len(records_by_code) >= scan_cap:
                    break
                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/import/infos/{dept_slug}/urlinfos/{yr}.jsonl"
                try:
                    if is_wide_window:
                        res = requests.get(raw_url, headers={"User-Agent": "Kotak-GBD-Intel"}, timeout=15)
                    else:
                        res = requests.get(
                            raw_url,
                            headers={"User-Agent": "Kotak-GBD-Intel", "Range": "bytes=-98304"},
                            timeout=10,
                        )
                        if res.status_code == 416:
                            res = requests.get(raw_url, headers={"User-Agent": "Kotak-GBD-Intel"}, timeout=12)
                    if res.status_code not in (200, 206) or not res.text:
                        continue

                    lines = [ln.strip() for ln in res.text.splitlines() if ln.strip().startswith("{") and ln.strip().endswith("}")]
                    older_streak = 0
                    for line in reversed(lines):
                        if len(records_by_code) >= scan_cap or added_for_dept >= per_dept:
                            break
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        raw_code = str(obj.get("unique_code") or obj.get("record_key") or "").strip()
                        title = str(obj.get("title_en") or obj.get("title") or "").strip()
                        title_mr = str(obj.get("title_mr") or obj.get("title_marathi") or "").strip()
                        if not title_mr and re.search(r"[\u0900-\u097F]", title):
                            title_mr = title
                        if not raw_code and not title:
                            continue
                        gr_date = normalize_date_str(str(obj.get("gr_date") or obj.get("record_date") or raw_code))
                        if until_date and gr_date > until_date:
                            continue
                        if since_date and gr_date < since_date:
                            older_streak += 1
                            if older_streak >= 35:
                                break
                            continue
                        older_streak = 0

                        gr_code = normalize_gr_code(raw_code, fallback_seed=title)
                        if gr_code in records_by_code or (exclude_codes and gr_code in exclude_codes):
                            continue
                        dept_code, dept_name = resolve_dept_info(
                            str(obj.get("department_listed_en") or obj.get("department_listed") or dept_slug)
                        )
                        if financial_only and not _matches_financial_signal(f"{dept_name} {title} {title_mr}"):
                            continue
                        src_url = str(obj.get("source_url_en") or obj.get("source_url") or "").strip()
                        if not src_url and re.fullmatch(r"\d{14,22}", gr_code):
                            src_url = f"{GOV_BASE_URL}/Site/Upload/Government%20Resolutions/English/{gr_code}.pdf"
                        records_by_code[gr_code] = {
                            "gr_code": gr_code,
                            "gr_number": f"GR-{dept_code}-{gr_code[-8:]}",
                            "gr_date": gr_date,
                            "department_code": dept_code,
                            "department_name": dept_name,
                            "subject_en": title or title_mr or f"Government Resolution {gr_code}",
                            "subject_mr": title_mr,
                            "raw_text_en": (
                                f"Department: {dept_name}\nGR Unique Code: {gr_code}\n"
                                f"Date: {gr_date}\nTitle: {title}"
                            ),
                            "raw_text_mr": f"विभाग: {dept_name}\nदिनांक: {gr_date}\nविषय: {title_mr}" if title_mr else "",
                            "file_path": f"import/infos/{dept_slug}/urlinfos/{yr}.jsonl",
                            "source_url": src_url,
                            "pdf_bytes": None,
                            "pdf_sha256": hashlib.sha256(f"{gr_code}:{title}".encode("utf-8")).hexdigest(),
                        }
                        added_for_dept += 1
                    if not since_date and added_for_dept > 0:
                        break
                except Exception:
                    continue

    def _merge_text_file_record(
        self,
        owner: str,
        repo: str,
        ref: str,
        filename: str,
        content: str,
        records_by_code: Dict[str, Dict[str, Any]],
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        exclude_codes: Optional[set[str]] = None,
        financial_only: bool = False,
    ) -> None:
        is_mr = filename.endswith((".mr.txt", "_mr.txt")) or "/mr/" in filename
        gr_code = normalize_gr_code(filename, fallback_seed=f"{filename}:{content[:200]}")
        if exclude_codes and gr_code in exclude_codes:
            return

        parts = filename.split("/")
        dept_hint = parts[1] if len(parts) >= 3 and parts[0] == "GRs" else (parts[2] if len(parts) >= 4 else "")
        dept_code, dept_name = resolve_dept_info(dept_hint)

        pdf_match = re.search(r"(https?://gr\.maharashtra\.gov\.in/[^\s\"'<>]+\.pdf)", content, re.IGNORECASE)
        if pdf_match:
            source_url = pdf_match.group(1)
        elif re.fullmatch(r"\d{14,22}", gr_code):
            source_url = f"{GOV_BASE_URL}/Site/Upload/Government%20Resolutions/English/{gr_code}.pdf"
        else:
            source_url = f"https://github.com/{owner}/{repo}/blob/{ref}/{filename}"

        gr_no_match = re.search(
            r"(?:Government\s+(?:Resolution|Decision)\s+No\.?|शासन\s+निर्णय\s+क्रमांक|GR\s*No\.?)\s*[:\-]?\s*([^\n\r]{4,60})",
            content,
            re.IGNORECASE,
        )
        gr_number = gr_no_match.group(1).strip()[:80] if gr_no_match else f"GR-{dept_code}-{gr_code[-8:]}"
        gr_date = normalize_date_str(gr_code if re.fullmatch(r"\d{14,22}", gr_code) else content[:600])
        if not _in_date_window(gr_date, since_date, until_date):
            return

        subj_match = re.search(r"(?:Subject|विषय)\s*[:\-]\s*([^\n\r]{10,300})", content, re.IGNORECASE)
        first_line = next(
            (ln.strip() for ln in content.splitlines() if len(ln.strip()) > 15 and not ln.strip().startswith("#")),
            f"Maharashtra GR {gr_code}",
        )
        subject_line = subj_match.group(1).strip() if subj_match else first_line[:240]
        if financial_only and not _matches_financial_signal(f"{dept_name} {subject_line}"):
            return

        existing = records_by_code.get(gr_code)
        if existing:
            if is_mr:
                existing["raw_text_mr"] = content
                existing["subject_mr"] = subject_line
            else:
                existing["raw_text_en"] = content
                existing["subject_en"] = subject_line
            combined = f"{existing.get('raw_text_en', '')}\n{existing.get('raw_text_mr', '')}"
            existing["pdf_sha256"] = hashlib.sha256(combined.encode("utf-8")).hexdigest()
            return

        records_by_code[gr_code] = {
            "gr_code": gr_code,
            "gr_number": gr_number,
            "gr_date": gr_date,
            "department_code": dept_code,
            "department_name": dept_name,
            "subject_en": subject_line if not is_mr else f"{dept_name} — GR {gr_code}",
            "subject_mr": subject_line if is_mr else "",
            "raw_text_en": "" if is_mr else content,
            "raw_text_mr": content if is_mr else "",
            "file_path": filename,
            "source_url": source_url,
            "pdf_bytes": None,
            "pdf_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }

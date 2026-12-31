from __future__ import annotations

"""
ai_extractor.py
================================================================================
Banking-Grade Multimodal AI Extraction Engine for Maharashtra GRs (Kotak GBD).
- Powered by official `google-genai` SDK (`gemini-2.5-flash`, fallback `gemini-2.5-flash-lite`)
  with server-side `GEMINI_API_KEY` and `types.HttpOptions(timeout=45000)`.
- Native PDF bytes visual parsing (`types.Part.from_bytes(..., mime_type="application/pdf")`)
  for scanned Marathi Devanagari tables, stamps, Shree-Dev/Kruti Dev fonts, and digits.
- Enforces strict separation of `total_scheme_outlay_crores` vs `current_sanctioned_release_crores`,
  `Shuddhipatrak` corrigendum zeroing, verbatim financial proof + page numbers, Pune entity tagging,
  Kotak GBD product mapping, and Google Search-grounded Maharashtra IAS transfer tracking.
================================================================================
"""

import datetime
import ipaddress
import json
import logging
import os
import re
import socket
from typing import Any, Dict, List, Literal, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests
import urllib3
import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from database import is_pune_posting, ist_today, normalize_officer_name

try:
    import certifi

    _CA_BUNDLE: bool | str = certifi.where()
except ImportError:  # pragma: no cover
    _CA_BUNDLE = True

load_dotenv()
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ai_extractor")

try:
    from google import genai
    from google.genai import types

    HAS_GENAI = True
except ImportError:
    genai = None  # type: ignore
    types = None  # type: ignore
    HAS_GENAI = False
    logger.warning("google-genai SDK not installed; deterministic Marathi/English heuristic engine active.")

MAX_PDF_URL_BYTES = 20 * 1024 * 1024  # 20 MB limit


def validate_public_pdf_url(raw_url: str) -> str:
    """Validates an external http(s) URL and blocks private, loopback, link-local, or cloud metadata IPs."""
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError("pdf_url must be a valid http(s) URL.")

    host = parsed.hostname.strip().lower().rstrip(".")
    if (
        host in ("localhost", "metadata", "metadata.google.internal")
        or host.endswith((".internal", ".local", ".localhost"))
        or host.isdigit()
        or bool(re.fullmatch(r"0x[0-9a-f]+", host))
    ):
        raise ValueError("Local, private, or cloud metadata network URLs are not permitted.")

    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if not literal_ip.is_global:
            raise ValueError("Local, private, or cloud metadata network URLs are not permitted.")
        return url

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname '{host}'.") from exc

    if not addr_infos:
        raise ValueError(f"Could not resolve hostname '{host}'.")

    for _, _, _, _, sockaddr in addr_infos:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not ip_obj.is_global:
            raise ValueError("Local, private, or cloud metadata network URLs are not permitted.")

    return url


def safe_fetch_pdf_bytes(
    pdf_url: str,
    gr_code: str = "",
    max_bytes: int = MAX_PDF_URL_BYTES,
    timeout: Optional[Tuple[float, float]] = None,
) -> Tuple[bytes, str]:
    """
    SSRF-safe, DNS-rebinding-guarded PDF downloader shared by `ai_extractor.py` and `ingestion.py`.
    Uses `certifi` CA bundle first and scopes TLS fallback strictly to `*.maharashtra.gov.in`.
    Returns `(pdf_bytes, resolved_url)`.
    """
    candidate_urls: List[str] = []
    if (pdf_url or "").strip():
        clean_primary = validate_public_pdf_url(pdf_url)
        candidate_urls.append(clean_primary)
        prim_host = (urlparse(clean_primary).hostname or "").lower()
        if "gr.maharashtra.gov.in" in prim_host and "/English/" in clean_primary:
            candidate_urls.append(clean_primary.replace("/English/", "/Marathi/"))

    code = gr_code if re.fullmatch(r"\d{14,22}", gr_code or "") else ""
    if not code and pdf_url:
        m = re.search(r"(?<!\d)(\d{14,22})(?!\d)", pdf_url)
        if m:
            code = m.group(1)
    if code:
        for clean_gov in (
            f"https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/{code}.pdf",
            f"https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/Marathi/{code}.pdf",
            f"https://archive.org/download/in.gov.maharashtra.gr.{code}/{code}.pdf",
        ):
            if clean_gov not in candidate_urls:
                candidate_urls.append(clean_gov)

    if not candidate_urls:
        raise ValueError("pdf_url must be a valid http(s) URL.")

    eff_timeout = timeout or ((3.5, 10.0) if os.getenv("VERCEL") else (4.0, 18.0))
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,*/*",
    }

    saw_html_page = False
    last_req_err: Optional[requests.RequestException] = None

    for cand_url in candidate_urls:
        validate_public_pdf_url(cand_url)
        cand_host = (urlparse(cand_url).hostname or "").lower()
        is_maha_gov = cand_host == "maharashtra.gov.in" or cand_host.endswith(".maharashtra.gov.in")
        verify_modes: List[bool | str] = [_CA_BUNDLE, False] if is_maha_gov else [_CA_BUNDLE]

        for verify_ssl in verify_modes:
            try:
                cur_url = cand_url
                resp: Optional[requests.Response] = None
                for _ in range(4):
                    resp = requests.get(
                        cur_url,
                        headers=headers,
                        timeout=eff_timeout,
                        stream=True,
                        verify=verify_ssl,
                        allow_redirects=False,
                    )
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                        next_url = urljoin(cur_url, resp.headers["Location"])
                        resp.close()
                        cur_url = validate_public_pdf_url(next_url)
                        continue
                    break
                assert resp is not None

                # Pin connected socket peer IP against DNS-rebinding TOCTOU
                raw_conn = getattr(getattr(resp, "raw", None), "_connection", None)
                sock = getattr(raw_conn, "sock", None)
                if sock is not None and hasattr(sock, "getpeername"):
                    try:
                        peer_ip_str = str(sock.getpeername()[0]).split("%", 1)[0]
                        peer_ip = ipaddress.ip_address(peer_ip_str)
                    except ValueError:
                        peer_ip = None
                    if peer_ip is not None and not peer_ip.is_global:
                        resp.close()
                        raise ValueError("Local, private, or cloud metadata network URLs are not permitted.")

                if resp.status_code >= 400:
                    status = resp.status_code
                    resp.close()
                    last_req_err = requests.HTTPError(f"HTTP {status} fetching {cand_url}")
                    break

                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    saw_html_page = True

                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit() and int(cl) > max_bytes:
                    resp.close()
                    limit_mb = max_bytes // (1024 * 1024)
                    raise ValueError(f"Remote PDF exceeds {limit_mb} MB maximum upload limit.")

                chunks: List[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        resp.close()
                        limit_mb = max_bytes // (1024 * 1024)
                        raise ValueError(f"Remote PDF exceeds {limit_mb} MB maximum upload limit.")
                    chunks.append(chunk)
                resp.close()
                raw = b"".join(chunks)
                if raw.startswith(b"%PDF"):
                    return raw, cur_url
                break
            except ValueError:
                raise
            except requests.exceptions.SSLError as exc:
                last_req_err = exc
                if verify_ssl is not False and is_maha_gov:
                    logger.warning("NIC .maharashtra.gov.in TLS chain fallback triggered for %s: %s", cand_url, exc)
                    continue
                break
            except requests.RequestException as exc:
                last_req_err = exc
                break

    if saw_html_page:
        raise ValueError(
            "That URL returned an HTML web page rather than a direct .pdf document. "
            "Open the GR on gr.maharashtra.gov.in and copy the direct .pdf download link."
        )
    if last_req_err is not None:
        raise last_req_err
    raise ValueError("URL did not return a valid PDF document.")

PREFERRED_MULTIMODAL_MODELS: Tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
)
PREFERRED_FALLBACK_MODELS: Tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
)
_DISCOVERED_MODELS_CACHE: Dict[str, Tuple[str, str]] = {}


def _is_truthy_env(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


def is_vertex_ai_enabled() -> bool:
    """Returns True when Vertex AI / Enterprise mode and GOOGLE_CLOUD_PROJECT are configured."""
    use_vertex = _is_truthy_env("GOOGLE_GENAI_USE_VERTEXAI") or _is_truthy_env("GOOGLE_GENAI_USE_ENTERPRISE")
    return bool(use_vertex and (os.getenv("GOOGLE_CLOUD_PROJECT") or "").strip())


def discover_active_gemini_models(
    client: Any,
    preferred_primary: Optional[str] = None,
    preferred_fallback: Optional[str] = None,
    cache_key: str = "default",
) -> Tuple[str, str]:
    """Queries `client.models.list()` once per process and selects the best active multimodal Flash/Pro model."""
    if cache_key in _DISCOVERED_MODELS_CACHE:
        prim, fall = _DISCOVERED_MODELS_CACHE[cache_key]
        return (preferred_primary or prim, preferred_fallback or fall)

    available: set[str] = set()
    try:
        for m in client.models.list():
            raw_name = str(getattr(m, "name", "") or "")
            short = raw_name.split("/", 1)[-1] if raw_name.startswith("models/") else raw_name
            low = short.lower()
            if not low.startswith("gemini-"):
                continue
            if any(skip in low for skip in ("-image", "banana", "embedding", "lyria", "tts", "audio")):
                continue
            actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            if actions and not any("generatecontent" in str(a).lower() for a in actions):
                continue
            available.add(short)
    except Exception as exc:
        logger.warning("Could not list live Gemini models (%s); using configured defaults.", exc)

    def _pick(candidates: Tuple[str, ...], default_val: str) -> str:
        if not available:
            return default_val
        for cand in candidates:
            if cand in available:
                return cand
        # Future-proof: pick highest versioned non-lite flash/pro model
        flash_or_pro = sorted(
            (m for m in available if ("flash" in m or "pro" in m) and "lite" not in m and "preview" not in m),
            reverse=True,
        )
        return flash_or_pro[0] if flash_or_pro else sorted(available, reverse=True)[0]

    chosen_primary = (
        preferred_primary
        if (preferred_primary and (not available or preferred_primary in available))
        else _pick(PREFERRED_MULTIMODAL_MODELS, preferred_primary or "gemini-3.8-flash")
    )
    chosen_fallback = (
        preferred_fallback
        if (preferred_fallback and (not available or preferred_fallback in available) and preferred_fallback != chosen_primary)
        else _pick(PREFERRED_FALLBACK_MODELS, preferred_fallback or "gemini-2.5-flash")
    )
    _DISCOVERED_MODELS_CACHE[cache_key] = (chosen_primary, chosen_fallback)
    return chosen_primary, chosen_fallback

DEVANAGARI_DIGIT_MAP = str.maketrans("०१२३४५६७८९", "0123456789")

DocumentTypeLiteral = Literal[
    "Fresh Sanction",
    "Tranche Release",
    "Administrative Approval",
    "Corrigendum (Shuddhipatrak)",
    "IAS/Officer Transfer",
    "Policy Circular",
]

VerificationConfidenceLiteral = Literal["High", "Verify_PDF"]

KotakGBDProductLiteral = Literal[
    "SNA-SPARSH",
    "Single Nodal Account",
    "CNA",
    "Escrow/SPV",
    "CASA Float",
    "DBT Mandate",
    "Signatory Transition",
]

PUNE_ENTITY_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("PMC", ("pmc", "pune municipal corporation", "पुणे महानगरपालिका", "पुणे मनपा")),
    ("PCMC", ("pcmc", "pimpri chinchwad", "pimpri-chinchwad", "पिंपरी चिंचवड", "पिंपरी-चिंचवड")),
    ("PMRDA", ("pmrda", "pune metropolitan region", "पीएमआरडीए", "पुणे महानगर प्रदेश")),
    ("MahaMetro Pune", ("mahametro pune", "maha-metro pune", "maha metro pune", "pune metro", "पुणे मेट्रो", "महामेट्रो")),
    ("SARTHI Pune", ("sarthi", "सारथी")),
    ("ZP Pune", ("zp pune", "pune zp", "pune zilla parishad", "zilla parishad pune", "पुणे जिल्हा परिषद", "जिल्हा परिषद पुणे")),
    ("Pune Smart City", ("pune smart city", "smart city pune", "pscdcl", "पुणे स्मार्ट सिटी")),
    ("MIDC Hinjawadi", ("hinjawadi", "hinjewadi", "हिंजवडी")),
    ("MIDC Chakan", ("chakan", "चाकण")),
    ("MIDC Ranjangaon", ("ranjangaon", "रांजणगाव")),
    ("MIDC Talegaon", ("talegaon", "तळेगाव")),
]

CANONICAL_PUNE_ENTITIES = {name for name, _ in PUNE_ENTITY_PATTERNS}
_MIDC_ENTITIES = {"MIDC Hinjawadi", "MIDC Chakan", "MIDC Ranjangaon", "MIDC Talegaon"}
_INDUSTRIAL_CONTEXT_RE = re.compile(
    r"\b(?:midc|industrial|infotech|it\s*park|sez|auto\s*hub|phase[-\s]*[ivx\d]+)\b|औद्योगिक|एमआयडीसी|आयटी\s*पार्क",
    re.IGNORECASE,
)
_MUNICIPAL_COUNCIL_RE = re.compile(
    r"(?:municipal\s+council|nagar\s*parishad|नगरपरिषद|नगर\s*परिषद|नगरपंचायत)",
    re.IGNORECASE,
)
_WORK_SELECTION_PREAPPROVAL_KW = (
    "विकास कामांची निवड",
    "कामांची निवड करण्याबाबत",
    "प्रशासकीय मान्यता देण्याचे अधिकार",
    "selection of development works",
    "selection of works under",
)
_EXPLICIT_DISBURSEMENT_KW = (
    "निधी वितरित",
    "निधीचे वितरण",
    "निधी आहरित",
    "निधी उपलब्ध करून",
    "खात्यात वर्ग",
    "खात्यावर जमा",
    "सुपूर्द करण्यात",
    "पहिला हप्ता",
    "प्रथम हप्ता",
    "दुसरा हप्ता",
    "tranche release",
    "immediate release",
    "Immediate capital release",
    "funds released",
    "disbursed",
    "disbursement of",
)
_TREASURY_BOOK_ENTRY_KW = (
    "पुनर्विनियोजन",
    "re-appropriation",
    "reappropriation",
    "प्रत्यार्पण",
    "surrender of savings",
    "कर्ज परतफेड",
    "व्याज प्रदान",
    "repayment of principal",
    "book adjustment",
    "पुस्तकी समायोजन",
    "परस्पर समायोजन",
)
_CSS_SPARSH_KW = (
    "centrally sponsored",
    "central share",
    "केंद्र पुरस्कृत",
    "केंद्र हिस्सा",
    "केंद्र शासनाचा",
    "pfms",
    "sparsh",
    "e-kuber",
    "ekuber",
    "amrut",
    "pmay",
    "jal jeevan",
    "nhm",
    "samagra shiksha",
    "pmgsy",
    "swachh bharat",
)


# ------------------------------------------------------------------------------
# Pydantic Output Validation Schemas
# ------------------------------------------------------------------------------
class FinancialEventItem(BaseModel):
    amount_cr: float = Field(default=0.0, description="Amount in Indian Rupees Crores (₹ Cr)")
    type: str = Field(default="allocation", description="Fund event type e.g. fund_release, sanction, capex, subsidy")
    agency: str = Field(default="", description="Target implementing agency or department")


class OfficerTransferItem(BaseModel):
    officer_name: str = Field(default="", description="Full name of IAS/Class-1 officer")
    cadre: str = Field(default="IAS", description="Service cadre, e.g. IAS")
    batch_year: Optional[int] = Field(default=None, description="Allotment batch year if stated")
    old_designation: str = Field(default="", description="Previous designation")
    new_designation: str = Field(default="", description="New designation posted to")
    old_department: str = Field(default="", description="Previous department")
    new_department: str = Field(default="", description="New department or civic body")
    old_location: str = Field(default="", description="Previous posting city/district")
    new_location: str = Field(default="", description="New posting city/district")
    is_pune_relevant: bool = Field(default=False, description="True if old or new posting involves Pune division/bodies")
    action_recommended: str = Field(default="", description="Recommended Kotak GBD relationship outreach")


class ReasoningBlock(BaseModel):
    fact: str = Field(default="", description="Explicit factual money, dates, and entities from the GR")
    inference: str = Field(default="", description="Commercial and banking liquidity implications")
    prediction: str = Field(default="", description="Recommended Kotak GBD product pitch and outreach timeline")


class GRExtractionResult(BaseModel):
    department: str = Field(default="", description="Administrative department name")
    gr_number: str = Field(default="", description="Official Government Resolution Number")
    gr_date: str = Field(default="", description="Date of GR in YYYY-MM-DD format")
    subject: str = Field(default="", description="Summary subject in English")
    subject_mr: str = Field(default="", description="Concise Marathi (Devanagari) subject line from the GR")
    document_type: DocumentTypeLiteral = Field(
        default="Policy Circular",
        description="Strict classification of GR action",
    )
    new_scheme: bool = Field(default=False, description="Whether this GR launches a new scheme")
    scheme_name: str = Field(default="", description="Concise English Title-Case name of the government scheme if applicable")
    total_scheme_outlay_crores: float = Field(
        default=0.0,
        ge=0.0,
        description="Total multi-year or overall project/scheme envelope in ₹ Crores (1 Cr = 100 Lakhs)",
    )
    current_sanctioned_release_crores: float = Field(
        default=0.0,
        ge=0.0,
        description="Actual money sanctioned for immediate release/disbursement in THIS GR in ₹ Crores (0.0 for corrigendums/circulars/transfers)",
    )
    verbatim_financial_proof: str = Field(
        default="",
        description="Exact verbatim sentence/clause (Marathi or English) from the GR proving the sanctioned release",
    )
    proof_page_number: Optional[int] = Field(
        default=None,
        description="1-based PDF page number where verbatim_financial_proof appears",
    )
    verification_confidence: VerificationConfidenceLiteral = Field(
        default="Verify_PDF",
        description="High only when backed by an explicit verbatim financial quote; otherwise Verify_PDF",
    )
    kotak_gbd_product: KotakGBDProductLiteral = Field(
        default="CASA Float",
        description="Primary Kotak Mahindra Bank GBD product fit",
    )
    pune_region_match: List[str] = Field(
        default_factory=list,
        description="Matched Pune entities from canonical list (PMC, PCMC, PMRDA, MahaMetro Pune, SARTHI Pune, ZP Pune, Pune Smart City, MIDC Hinjawadi/Chakan/Ranjangaon/Talegaon)",
    )
    officer_transfers: List[OfficerTransferItem] = Field(
        default_factory=list,
        description="Extracted senior officer transfers when document_type == IAS/Officer Transfer",
    )
    financial_events: List[FinancialEventItem] = Field(
        default_factory=list,
        description="Granular financial line items",
    )
    pune_score: int = Field(default=0, ge=0, le=100, description="Pune regional relevance score (0-100)")
    fund_flow_score: int = Field(default=0, ge=0, le=100, description="Fund flow certainty score (0-100)")
    banking_opportunity_score: int = Field(default=0, ge=0, le=100, description="Kotak GBD opportunity score (0-100)")
    confidence: float = Field(default=0.90, ge=0.0, le=1.0, description="Model extraction confidence (0.0 - 1.0)")
    reasoning: ReasoningBlock = Field(default_factory=ReasoningBlock, description="Fact / Inference / Prediction")


def normalize_devanagari_digits(text: str) -> str:
    """Converts Devanagari digits ०-९ to ASCII 0-9 and strips intra-number commas."""
    translated = (text or "").translate(DEVANAGARI_DIGIT_MAP)
    return re.sub(r"(?<=\d),(?=\d)", "", translated)


def detect_pune_entities(text: str, existing: Optional[List[str]] = None) -> List[str]:
    """Detects canonical Pune regional entities in Marathi & English text, disambiguating MIDCs from municipal councils."""
    raw_text = text or ""
    lower = raw_text.lower()
    has_industrial = bool(_INDUSTRIAL_CONTEXT_RE.search(raw_text))
    has_municipal_only = bool(_MUNICIPAL_COUNCIL_RE.search(raw_text) and not has_industrial)
    found: List[str] = []

    def _allow_midc(canon: str, item_hint: str = "") -> bool:
        if canon not in _MIDC_ENTITIES:
            return True
        if has_industrial:
            return True
        if not has_municipal_only and "midc" in item_hint.lower():
            return True
        return False

    if existing:
        for item in existing:
            clean = str(item).strip()
            if clean in CANONICAL_PUNE_ENTITIES and clean not in found and _allow_midc(clean, clean):
                found.append(clean)
            else:
                item_low = clean.lower()
                for canon, patterns in PUNE_ENTITY_PATTERNS:
                    if (canon.lower() == item_low or any(p in item_low for p in patterns)) and canon not in found:
                        if _allow_midc(canon, clean):
                            found.append(canon)

    for canon, patterns in PUNE_ENTITY_PATTERNS:
        if canon not in found and any(pat in lower for pat in patterns):
            if not _allow_midc(canon):
                continue
            if canon == "SARTHI Pune" and "सारथी" not in lower:
                if not re.search(r"\bsarthi\b", lower):
                    continue
            if canon in ("PMC", "PCMC", "PMRDA"):
                ascii_tok = canon.lower()
                if ascii_tok in lower and not re.search(rf"\b{ascii_tok}\b", lower):
                    if not any(p in lower for p in patterns[1:]):
                        continue
            found.append(canon)
    return found


class GRExtractor:
    """
    Multimodal AI extraction engine for Maharashtra Government Resolutions.
    Configurable via `GEMINI_MODEL` in `.env` with live `client.models` discovery.
    """

    @classmethod
    def configured_auth_backend(cls) -> str:
        if is_vertex_ai_enabled():
            return "vertex_ai"
        if (os.getenv("GEMINI_API_KEY") or "").strip():
            return "gemini_api_key"
        return "heuristic_offline"

    @classmethod
    def configured_model_name(cls, config_path: str = "config.yaml") -> str:
        env_model = (os.getenv("GEMINI_MODEL") or "").strip()
        if env_model:
            return env_model.split("/", 1)[-1] if env_model.startswith("models/") else env_model
        if _DISCOVERED_MODELS_CACHE:
            return next(iter(_DISCOVERED_MODELS_CACHE.values()))[0]
        cfg = cls._load_config(config_path)
        return str(cfg.get("ai", {}).get("model") or "gemini-3.8-flash")

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        config_path: str = "config.yaml",
    ):
        cfg = self._load_config(config_path)
        ai_cfg = cfg.get("ai", {})

        force_offline = api_key == ""
        self.api_key = (api_key if api_key is not None else (os.getenv("GEMINI_API_KEY") or "")).strip() or None
        self.use_vertex = (not force_offline) and (api_key is None) and is_vertex_ai_enabled()
        self.gcp_project = (os.getenv("GOOGLE_CLOUD_PROJECT") or "").strip() or None
        self.gcp_location = (os.getenv("GOOGLE_CLOUD_LOCATION") or "global").strip() or "global"

        env_model = (os.getenv("GEMINI_MODEL") or "").strip()
        env_fallback = (os.getenv("GEMINI_FALLBACK_MODEL") or "").strip()
        cfg_model = str(ai_cfg.get("model") or "gemini-3.8-flash").strip()
        cfg_fallback = str(ai_cfg.get("fallback_model") or "gemini-2.5-flash").strip()

        explicit_primary = (model_name or env_model or "").strip()
        if explicit_primary.startswith("models/"):
            explicit_primary = explicit_primary.split("/", 1)[-1]

        self.model_name = explicit_primary or cfg_model or "gemini-3.8-flash"
        self.fallback_model = (env_fallback or cfg_fallback or "gemini-2.5-flash").split("/", 1)[-1]
        raw_timeout = int(ai_cfg.get("timeout_ms", 45000))
        self.timeout_ms = min(raw_timeout, 20000) if os.getenv("VERCEL") else raw_timeout
        self.client = None
        self._fallback_api_client = None

        if HAS_GENAI and not force_offline:
            if self.use_vertex and self.gcp_project:
                try:
                    try:
                        http_opts = types.HttpOptions(timeout=self.timeout_ms)
                        self.client = genai.Client(
                            vertexai=True,
                            project=os.environ["GOOGLE_CLOUD_PROJECT"].strip(),
                            location=self.gcp_location,
                            http_options=http_opts,
                        )
                    except Exception:
                        self.client = genai.Client(
                            vertexai=True,
                            project=os.environ["GOOGLE_CLOUD_PROJECT"].strip(),
                            location=self.gcp_location,
                        )
                    logger.info(
                        "Initialized Vertex AI GenAI client (project=%s, location=%s, model=%s, fallback=%s)",
                        self.gcp_project,
                        self.gcp_location,
                        self.model_name,
                        self.fallback_model,
                    )
                    if self.api_key:
                        try:
                            self._fallback_api_client = genai.Client(vertexai=False, api_key=self.api_key)
                        except Exception:
                            self._fallback_api_client = None
                except Exception as exc:
                    logger.error("Vertex AI client init failed (%s); checking GEMINI_API_KEY fallback.", exc)
                    self.client = None

            if self.client is None and self.api_key:
                try:
                    try:
                        http_opts = types.HttpOptions(timeout=self.timeout_ms)
                        self.client = genai.Client(api_key=self.api_key, http_options=http_opts)
                    except Exception:
                        self.client = genai.Client(api_key=self.api_key)

                    key_tag = self.api_key[-6:] if len(self.api_key) >= 6 else "live"
                    self.model_name, self.fallback_model = discover_active_gemini_models(
                        self.client,
                        preferred_primary=explicit_primary or None,
                        preferred_fallback=env_fallback or None,
                        cache_key=key_tag,
                    )
                    logger.info(
                        "Initialized Google GenAI API-key client (model=%s, fallback=%s)",
                        self.model_name,
                        self.fallback_model,
                    )
                except Exception as exc:
                    logger.error("Failed to initialize Google GenAI client: %s", exc)

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        return {}

    @staticmethod
    def _dedup_text_corpus(gr_record: Dict[str, Any]) -> str:
        """Combines unique text fields without repeating identical payloads."""
        candidates = [
            str(gr_record.get("raw_text_en") or "").strip(),
            str(gr_record.get("gr_text") or "").strip(),
            str(gr_record.get("raw_text_mr") or "").strip(),
            str(gr_record.get("subject_en") or "").strip(),
            str(gr_record.get("subject_mr") or "").strip(),
        ]
        parts: List[str] = []
        for chunk in candidates:
            if not chunk:
                continue
            if any(chunk in existing for existing in parts):
                continue
            parts.append(chunk)
        return "\n".join(parts)

    def extract(
        self,
        gr_record: Dict[str, Any],
        pdf_bytes: Optional[bytes] = None,
    ) -> Dict[str, Any]:
        """
        Extracts banking-grade structured intelligence from raw PDF bytes and/or text.
        Uses Gemini 2.5 Flash multimodal PDF parsing when `GEMINI_API_KEY` is configured;
        falls back to deterministic Devanagari/English heuristics when offline/unconfigured.
        """
        effective_pdf = pdf_bytes if pdf_bytes is not None else gr_record.get("pdf_bytes")
        explicit_text_en = str(gr_record.get("raw_text_en") or gr_record.get("gr_text") or "").strip()
        explicit_text_mr = str(gr_record.get("raw_text_mr") or "").strip()
        raw_text_en = explicit_text_en or str(gr_record.get("subject_en") or "").strip()
        raw_text_mr = explicit_text_mr or str(gr_record.get("subject_mr") or "").strip()

        if self.client and (effective_pdf or raw_text_en or raw_text_mr):
            candidate_chain = list(
                dict.fromkeys(m for m in (self.model_name, self.fallback_model) if m)
            )
            if os.getenv("VERCEL"):
                candidate_chain = candidate_chain[:2]
            clients_to_try = [c for c in (self.client, self._fallback_api_client) if c is not None]
            last_gemini_err: Optional[Exception] = None
            for active_client in clients_to_try:
                for candidate_model in candidate_chain:
                    try:
                        res = self._extract_with_gemini(
                            model=candidate_model,
                            text_en=raw_text_en,
                            text_mr=raw_text_mr,
                            gr_record=gr_record,
                            pdf_bytes=effective_pdf,
                            client_override=active_client,
                        )
                        if res:
                            res["extraction_engine"] = "gemini_multimodal" if effective_pdf else "gemini_text"
                            res["model_used"] = candidate_model
                            return res
                    except Exception as exc:
                        last_gemini_err = exc
                        logger.warning("Gemini extraction failed on %s: %s", candidate_model, exc)

            if effective_pdf and not explicit_text_en and not explicit_text_mr:
                raise RuntimeError(f"Gemini multimodal PDF analysis unavailable: {last_gemini_err}")

        heur = self._extract_with_heuristics(gr_record)
        heur["extraction_engine"] = "heuristic_fallback"
        heur["model_used"] = "deterministic_heuristic"
        return heur

    def extract_from_pdf_url(
        self,
        pdf_url: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Safely downloads a `.gov.in` or mirrored PDF URL (max 20 MB) via `safe_fetch_pdf_bytes`
        and runs multimodal Gemini extraction.
        """
        fetched_bytes, resolved_url = safe_fetch_pdf_bytes(pdf_url, max_bytes=MAX_PDF_URL_BYTES)
        code_m = re.search(r"(?<!\d)(\d{14,22})(?!\d)", resolved_url) or re.search(
            r"(?<!\d)(\d{14,22})(?!\d)", pdf_url
        )
        rec: Dict[str, Any] = dict(metadata or {})
        rec["source_url"] = resolved_url
        if not rec.get("gr_number"):
            rec["gr_number"] = f"GR-{code_m.group(1)[-8:]}" if code_m else "GR-PDF-URL"
        rec.setdefault("gr_date", datetime.date.today().isoformat())
        rec.setdefault("department_name", rec.get("department") or "Government of Maharashtra")
        return self.extract(rec, pdf_bytes=fetched_bytes)

    def _extract_with_gemini(
        self,
        model: str,
        text_en: str,
        text_mr: str,
        gr_record: Dict[str, Any],
        pdf_bytes: Optional[bytes] = None,
        client_override: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        prompt = f"""Analyze this Maharashtra Government Resolution (GR) for Kotak Mahindra Bank's Government Business Division (GBD).

GR Metadata:
- GR Number: {gr_record.get('gr_number', 'Unknown')}
- GR Unique Code: {gr_record.get('gr_code', 'Unknown')}
- Date: {gr_record.get('gr_date', 'Unknown')}
- Department: {gr_record.get('department_name') or gr_record.get('department') or 'Unknown'}

Supplemental English Text (if any):
{text_en[:12000]}

Supplemental Marathi Text (if any):
{text_mr[:12000] if text_mr != text_en else ''}

STRICT BANKING EXTRACTION RULES:
1. Read all Devanagari tables, scanned Marathi stamps, Shree-Dev/Kruti-Dev glyphs, and Devanagari numerals (०१२३४५६७८९).
2. Convert Lakhs (`लक्ष` / `लाख` / `Lakh`) to Crores (`1 Crore = 100 Lakhs`, e.g., `₹ ७५.०० लक्ष` = `0.75` Cr; `₹ २५.५० कोटी` = `25.5` Cr).
3. Strictly separate `total_scheme_outlay_crores` (overall scheme/project cost or multi-year budget envelope) from `current_sanctioned_release_crores` (exact funds sanctioned for immediate release/disbursement in THIS GR).
4. Classify `document_type`:
   - If this is a `शुद्धिपत्रक` / Corrigendum fixing typos, re-designating clauses, or cancelling prior orders without releasing brand-new money -> `"Corrigendum (Shuddhipatrak)"` and `current_sanctioned_release_crores = 0.0`.
   - If `"Policy Circular"` or `"IAS/Officer Transfer"` -> `current_sanctioned_release_crores = 0.0`.
   - If `"Administrative Approval"` ONLY (including `विकास कामांची निवड` / selection of works pending Collector administrative approval, WITHOUT an explicit treasury fund release/disbursement clause `निधी वितरित` / `निधी आहरित`) -> put project cost in `total_scheme_outlay_crores` and `0.0` in `current_sanctioned_release_crores`.
   - If treasury re-appropriation (`पुनर्विनियोजन`), surrender of savings (`प्रत्यार्पण`), or debt/interest repayment (`कर्ज परतफेड` / `व्याज प्रदान`) -> `"Policy Circular"` and `current_sanctioned_release_crores = 0.0`.
5. Populate `subject` in clear English, `subject_mr` in concise Marathi Devanagari from the GR header, and `scheme_name` in concise English Title Case (translate Marathi scheme names cleanly to English).
6. Populate `verbatim_financial_proof` with the exact verbatim Marathi or English sentence from the GR proving the financial release, and `proof_page_number` (1-based page integer if visible). Set `verification_confidence = "High"` ONLY when backed by a verbatim quote; otherwise `"Verify_PDF"`.
7. Map `kotak_gbd_product` strictly by banking mandate rules:
   - `"SNA-SPARSH"`: ONLY Centrally Sponsored Schemes (CSS) linked to PFMS / RBI e-Kuber / Central+State share.
   - `"CNA"`: Central Sector Schemes via Central Nodal Agencies.
   - `"Escrow/SPV"`: Infrastructure capex, UIDF/NHB/HUDCO loans, Ring Road, Metro, Smart City, or MIDC land/project escrow.
   - `"DBT Mandate"`: Scholarships (SARTHI/BARTI/MAHAJYOTI), farmer/citizen direct benefit subsidies.
   - `"Single Nodal Account"`: Maharashtra State Sector scheme grants with dedicated nodal accounts.
   - `"CASA Float"`: General municipal/departmental operational releases and contractor float.
   - `"Signatory Transition"`: Senior IAS/Class-1 transfer orders.
8. Tag `pune_region_match` using exact canonical names from: `PMC`, `PCMC`, `PMRDA`, `MahaMetro Pune`, `SARTHI Pune`, `ZP Pune`, `Pune Smart City`, `MIDC Hinjawadi`, `MIDC Chakan`, `MIDC Ranjangaon`, `MIDC Talegaon` (tag `MIDC *` ONLY when MIDC/औद्योगिक industrial estates are involved, NEVER for municipal councils like Talegaon Municipal Council).
9. If `document_type == "IAS/Officer Transfer"`, extract senior IAS/Class-1 officer postings into `officer_transfers`.
"""
        system_instruction = (
            "You are a Senior Banking Intelligence Analyst for Kotak Mahindra Bank GBD. "
            "Never confuse multi-year scheme outlays with current tranche releases, and never invent quotes. "
            "Respond strictly in valid JSON conforming to GRExtractionResult."
        )

        contents: List[Any] = []
        if pdf_bytes:
            contents.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
        contents.append(prompt)

        active_client = client_override or self.client
        response = active_client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=GRExtractionResult,
                temperature=0.1,
            ),
        )

        raw_txt = (response.text or "").strip()
        if raw_txt.startswith("```"):
            raw_txt = re.sub(r"^```(?:json)?\s*", "", raw_txt)
            raw_txt = re.sub(r"\s*```$", "", raw_txt)
        parsed = json.loads(raw_txt)
        validated = GRExtractionResult(**parsed)
        return self._enforce_banking_guardrails(validated, full_text=f"{text_en}\n{text_mr}", gr_record=gr_record)

    def _enforce_banking_guardrails(
        self,
        validated: GRExtractionResult,
        full_text: str,
        gr_record: Dict[str, Any],
        is_heuristic: bool = False,
    ) -> Dict[str, Any]:
        data = validated.model_dump()

        doc_type = data["document_type"]
        proof = str(data.get("verbatim_financial_proof") or "").strip()
        combined_guard_blob = (
            f"{full_text}\n{data.get('subject', '')}\n{data.get('subject_mr', '')}\n{proof}\n"
            f"{data.get('reasoning', {}).get('fact', '')}"
        )
        lower_guard = combined_guard_blob.lower()

        has_explicit_disbursement = any(k.lower() in lower_guard for k in _EXPLICIT_DISBURSEMENT_KW)
        is_work_selection = any(k.lower() in lower_guard for k in _WORK_SELECTION_PREAPPROVAL_KW)
        is_book_entry = any(k.lower() in lower_guard for k in _TREASURY_BOOK_ENTRY_KW)

        release_cr = round(float(data.get("current_sanctioned_release_crores") or 0.0), 4)
        outlay_cr = round(float(data.get("total_scheme_outlay_crores") or 0.0), 4)

        if is_book_entry:
            doc_type = "Policy Circular"
            data["document_type"] = doc_type
            outlay_cr = max(outlay_cr, release_cr)
            release_cr = 0.0
        elif is_work_selection and not has_explicit_disbursement:
            doc_type = "Administrative Approval"
            data["document_type"] = doc_type
            outlay_cr = max(outlay_cr, release_cr)
            release_cr = 0.0

        if doc_type in ("Corrigendum (Shuddhipatrak)", "Policy Circular", "IAS/Officer Transfer"):
            release_cr = 0.0
            for ev in data.get("financial_events", []):
                ev["amount_cr"] = 0.0

        if release_cr > 0 and outlay_cr == 0.0:
            outlay_cr = release_cr
        elif release_cr > outlay_cr > 0.0:
            outlay_cr = release_cr

        data["current_sanctioned_release_crores"] = release_cr
        data["total_scheme_outlay_crores"] = outlay_cr
        data["verbatim_financial_proof"] = proof
        if is_heuristic or (release_cr > 0.0 and not proof):
            data["verification_confidence"] = "Verify_PDF"

        # Canonical Pune entity tagging (disambiguates MIDC industrial estates from municipal councils)
        combined_probe = f"{full_text}\n{data.get('subject', '')}\n{data.get('subject_mr', '')}\n{data.get('department', '')}"
        pune_matches = detect_pune_entities(combined_probe, existing=data.get("pune_region_match"))
        data["pune_region_match"] = pune_matches
        if pune_matches and (is_heuristic or int(data.get("pune_score") or 0) == 0):
            data["pune_score"] = 95 if any(x in pune_matches for x in ("PMC", "PCMC", "PMRDA")) else 88
        elif not pune_matches and int(data.get("pune_score") or 0) == 0:
            if any(k in combined_probe.lower() for k in ("talegaon dabhade", "baramati", "lonavala", "maval", "pune district", "पुणे जिल्हा", "तळेगाव दाभाडे")):
                data["pune_score"] = 82

        # Enforce accurate Kotak GBD product fit (prevent SNA-SPARSH on non-CSS state/UIDF sanctions)
        prod = data.get("kotak_gbd_product") or "Single Nodal Account"
        if doc_type == "IAS/Officer Transfer":
            prod = "Signatory Transition"
        elif prod == "SNA-SPARSH" and not any(k in lower_guard for k in _CSS_SPARSH_KW):
            if any(
                k in lower_guard
                for k in ("uidf", "nhb", "hudco", "escrow", "ring road", "metro", "midc", "spv", "भूसंपादन", "मेट्रो", "एमआयडीसी")
            ) or any(x in pune_matches for x in ("PMRDA", "MahaMetro Pune", "Pune Smart City", *_MIDC_ENTITIES)):
                prod = "Escrow/SPV"
            elif any(k in lower_guard for k in ("dbt", "mahadbt", "scholarship", "शिष्यवृत्ती", "लाभार्थी")) or "SARTHI Pune" in pune_matches:
                prod = "DBT Mandate"
            else:
                prod = "Single Nodal Account"
        data["kotak_gbd_product"] = prod

        # Re-adjust scores when work-selection/book-entry clamped release_cr to 0
        if release_cr == 0.0 and doc_type in ("Administrative Approval", "Policy Circular", "Corrigendum (Shuddhipatrak)"):
            data["fund_flow_score"] = min(int(data.get("fund_flow_score") or 0), 20 if doc_type == "Administrative Approval" else 10)
            data["banking_opportunity_score"] = min(int(data.get("banking_opportunity_score") or 0), 40 if outlay_cr > 0 else 15)

        # Sync financial_events with current_sanctioned_release_crores so downstream sums stay accurate
        events = data.get("financial_events") or []
        if release_cr == 0.0:
            data["financial_events"] = []
        elif not events:
            default_agency = pune_matches[0] if pune_matches else (data.get("department") or "Government of Maharashtra")
            data["financial_events"] = [
                {
                    "amount_cr": release_cr,
                    "type": "fund_release" if doc_type in ("Fresh Sanction", "Tranche Release") else "allocation",
                    "agency": default_agency,
                }
            ]

        if not data.get("subject_mr"):
            cand_mr = str(gr_record.get("subject_mr") or "").strip()
            if cand_mr:
                data["subject_mr"] = cand_mr
        if not data.get("department"):
            data["department"] = str(
                gr_record.get("department_name") or gr_record.get("department") or "General Administration Department"
            )
        if not data.get("gr_number"):
            data["gr_number"] = str(gr_record.get("gr_number") or gr_record.get("gr_code") or "GR-UNKNOWN")
        if not data.get("gr_date"):
            data["gr_date"] = str(gr_record.get("gr_date") or datetime.date.today().isoformat())

        return data

    # ==========================================================================
    # Deterministic Fallback Heuristics (Devanagari Digits + Outlay vs Release)
    # ==========================================================================
    def _extract_with_heuristics(self, gr_record: Dict[str, Any]) -> Dict[str, Any]:
        """
        Deterministic Marathi + English banking parser used ONLY on real ingested text
        when `GEMINI_API_KEY` is absent. Always marks `verification_confidence = "Verify_PDF"`.
        """
        original_corpus = self._dedup_text_corpus(gr_record)
        norm_text = normalize_devanagari_digits(original_corpus)
        lower_text = norm_text.lower()

        # 1. Classify document_type first (Shuddhipatrak / IAS Transfer / Policy / Approval / Release)
        is_corrigendum = any(
            kw in lower_text
            for kw in (
                "शुद्धिपत्रक",
                "शुध्दीपत्रक",
                "शुद्धीपत्रक",
                "shuddhipatrak",
                "corrigendum",
                "errata",
                "वाचावे",
                "ऐवजी",
            )
        )
        _non_personnel_transfer = any(
            kw in lower_text
            for kw in (
                "transfer of land",
                "land transfer",
                "fund transfer",
                "budget transfer",
                "transfer of funds",
                "जमीन हस्तांतरण",
                "निधी वर्ग",
                "हस्तांतरण",
            )
        )
        is_ias_transfer = bool(
            not _non_personnel_transfer
            and ("ias" in lower_text or "भा.प्र.से" in lower_text or "collector" in lower_text or "commissioner" in lower_text)
            and any(kw in lower_text for kw in ("transfer order", "transferred", "posted as", "posting", "बदली", "पदस्थापना"))
        )

        # 2. Extract all monetary amounts (Crores & Lakhs) with local context boundaries
        amount_pattern = re.compile(
            r"(?:₹|रु\.?|रुपये|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:(crores?|cr\.?|lakhs?|lacs?)(?![A-Za-z])|(कोटी|लक्ष|लाख))",
            re.IGNORECASE,
        )
        raw_matches = list(amount_pattern.finditer(norm_text))

        outlay_kw = (
            "outlay",
            "total provision",
            "total budget",
            "total cost",
            "project cost",
            "estimated cost",
            "envelope",
            "overall provision",
            "total allocation",
            "total scheme",
            "प्रकल्प किंमत",
            "प्रकल्प मंजुरी",
            "मंजुरीपैकी",
            "तरतुदीपैकी",
            "खर्चापैकी",
            "आराखड्यापैकी",
            "निधीपैकी",
            "रकमेपैकी",
            "पैकी",
            "एकूण तरतूद",
            "एकूण खर्च",
            "अंदाजित खर्च",
            "एकूण निधी",
            "एकूण रक्कम",
            "एकूण प्रकल्प",
            "एकूण",
        )
        release_kw = (
            "tranche",
            "installment",
            "instalment",
            "release",
            "released",
            "releasing",
            "disburse",
            "disbursed",
            "disbursement",
            "immediate release",
            "current sanction",
            "sanctioned release",
            "हप्ता",
            "वितरण",
            "वितरित",
            "वाटप",
            "वर्ग करण्यास",
            "उपलब्ध करून",
            "सद्यस्थितीत",
            "तत्काळ",
        )

        all_amounts_cr: List[float] = []
        outlay_amounts_cr: List[float] = []
        release_amounts_cr: List[float] = []
        best_proof_span: Optional[Tuple[int, int]] = None

        def _min_kw_distance(left_s: str, right_s: str, keywords: Tuple[str, ...]) -> int:
            best = 10**6
            l_len = len(left_s)
            for kw in keywords:
                l_pos = left_s.rfind(kw)
                if l_pos != -1:
                    best = min(best, max(0, l_len - (l_pos + len(kw))))
                r_pos = right_s.find(kw)
                if r_pos != -1:
                    best = min(best, r_pos)
            return best

        for idx, m in enumerate(raw_matches):
            num_val = float(m.group(1))
            unit_raw = (m.group(2) or m.group(3) or "").lower().rstrip(".")
            is_lakh = unit_raw in ("lakh", "lakhs", "lac", "lacs", "लक्ष", "लाख")
            amt_cr = round(num_val / 100.0, 4) if is_lakh else round(num_val, 4)
            all_amounts_cr.append(amt_cr)

            prev_end = raw_matches[idx - 1].end() if idx > 0 else max(0, m.start() - 90)
            next_start = raw_matches[idx + 1].start() if idx + 1 < len(raw_matches) else min(len(norm_text), m.end() + 70)

            left_raw = norm_text[max(prev_end, m.start() - 90) : m.start()]
            # Keep only text after the last clause divider or prior outlay's `पैकी` suffix
            left_parts = re.split(
                r"[,;।\n]|\b(?:with|while|whereas|out of which|out of)\b|त्यापैकी|\S*पैकी|परंतु|तथापि",
                left_raw,
                flags=re.IGNORECASE,
            )
            left_ctx = left_parts[-1].lower()

            right_raw = norm_text[m.end() : min(next_start, m.end() + 65)]
            # Stop right context at clause/contrast boundaries
            clause_split = re.split(
                r"[,;।\n]|\b(?:with|and|while|whereas|out of which|out of)\b|त्यापैकी|परंतु|तथापि",
                right_raw,
                maxsplit=1,
                flags=re.IGNORECASE,
            )
            right_seg = clause_split[0]
            # If Marathi `पैकी` (`खर्चापैकी`, `तरतुदीपैकी`, `मंजुरीपैकी`, `पैकी`) appears, include `पैकी` with THIS amount and stop right after it
            paiki_m = re.search(r"\S*पैकी", right_seg)
            if paiki_m:
                right_seg = right_seg[: paiki_m.end()]
            right_ctx = right_seg.lower()
            local_ctx = f"{left_ctx} {right_ctx}"

            has_outlay = any(k in local_ctx for k in outlay_kw)
            has_release = any(k in local_ctx for k in release_kw)

            if has_release and not has_outlay:
                release_amounts_cr.append(amt_cr)
                best_proof_span = (m.start(), m.end())
            elif has_outlay and not has_release:
                outlay_amounts_cr.append(amt_cr)
            elif has_release and has_outlay:
                out_d = _min_kw_distance(left_ctx, right_ctx, outlay_kw)
                rel_d = _min_kw_distance(left_ctx, right_ctx, release_kw)
                if paiki_m or out_d <= rel_d:
                    outlay_amounts_cr.append(amt_cr)
                else:
                    release_amounts_cr.append(amt_cr)
                    best_proof_span = (m.start(), m.end())
            else:
                if best_proof_span is None:
                    best_proof_span = (m.start(), m.end())

        has_any_release_verb = any(
            k in lower_text
            for k in (
                "release",
                "disburse",
                "disbursement",
                "tranche",
                "sanction",
                "वितरण",
                "वितरित",
                "वाटप",
                "वर्ग करण्यास",
                "हप्ता",
                "मंजूर",
                "मंजुरी",
            )
        )
        is_pure_admin_approval = (
            any(k in lower_text for k in ("administrative approval", "प्रशासकीय मान्यता"))
            and not any(k in lower_text for k in ("release", "disburse", "tranche", "वितरण", "वितरित", "वाटप", "वर्ग करण्यास", "हप्ता"))
        )

        outlay_cr = 0.0
        release_cr = 0.0

        if is_corrigendum:
            document_type: DocumentTypeLiteral = "Corrigendum (Shuddhipatrak)"
            outlay_cr = max(all_amounts_cr) if all_amounts_cr else 0.0
            release_cr = 0.0
        elif is_ias_transfer:
            document_type = "IAS/Officer Transfer"
            outlay_cr = 0.0
            release_cr = 0.0
        elif not all_amounts_cr:
            document_type = "Policy Circular"
        elif outlay_amounts_cr and release_amounts_cr:
            outlay_cr = max(outlay_amounts_cr)
            release_cr = max(release_amounts_cr)
            document_type = "Tranche Release" if outlay_cr > release_cr else "Fresh Sanction"
        elif release_amounts_cr and len(all_amounts_cr) >= 2 and max(all_amounts_cr) > max(release_amounts_cr):
            outlay_cr = max(all_amounts_cr)
            release_cr = max(release_amounts_cr)
            document_type = "Tranche Release"
        elif outlay_amounts_cr and len(all_amounts_cr) >= 2 and min(all_amounts_cr) < max(outlay_amounts_cr) and has_any_release_verb:
            outlay_cr = max(outlay_amounts_cr)
            non_outlay = [a for a in all_amounts_cr if a < outlay_cr]
            release_cr = max(non_outlay) if non_outlay else 0.0
            document_type = "Tranche Release" if release_cr > 0 else "Administrative Approval"
        elif is_pure_admin_approval:
            document_type = "Administrative Approval"
            outlay_cr = max(all_amounts_cr)
            release_cr = 0.0
        else:
            release_cr = max(release_amounts_cr) if release_amounts_cr else max(all_amounts_cr)
            outlay_cr = max(all_amounts_cr)
            document_type = (
                "Tranche Release"
                if any(k in lower_text for k in ("tranche", "हप्ता", "installment"))
                else "Fresh Sanction"
            )

        # Extract verbatim quote sentence from original (Devanagari-preserved) text
        verbatim_quote = ""
        if best_proof_span and original_corpus:
            sentences = [s.strip() for s in re.split(r"[\n\r]+|(?<=[।.])\s+", original_corpus) if s.strip()]
            for sent in sentences:
                norm_sent = normalize_devanagari_digits(sent)
                if amount_pattern.search(norm_sent):
                    verbatim_quote = sent[:320]
                    if any(k in norm_sent.lower() for k in ("release", "tranche", "वितरित", "वितरण", "वाटप", "हप्ता", "मंजूर")):
                        break

        page_match = re.search(r"#\s*Page\s*(\d+)", original_corpus, re.IGNORECASE)
        proof_page = int(page_match.group(1)) if page_match else None

        # New scheme & scheme name
        is_new_scheme = any(
            k in lower_text for k in ("launch of new", "new scheme", "नवीन योजना", "flagship initiative", "नवीन अभियान")
        )
        scheme_name = ""
        sch_m = re.search(
            r"['\"“]([^'\"”]{5,90}(?:Scheme|Yojana|Abhiyan|Mission|Drive|Project|योजना|अभियान))['\"”]",
            original_corpus,
            re.IGNORECASE,
        )
        if sch_m:
            scheme_name = sch_m.group(1).strip()

        # Pune matching & score
        pune_matches = detect_pune_entities(original_corpus)
        if any(x in pune_matches for x in ("PMC", "PCMC", "PMRDA", "MahaMetro Pune", "SARTHI Pune", "ZP Pune", "Pune Smart City")):
            pune_score = 95
        elif pune_matches or "pune" in lower_text or "पुणे" in original_corpus or "बारामती" in original_corpus:
            pune_score = 85
        elif any(k in lower_text for k in ("satara", "solapur", "kolhapur", "sangli", "सातारा", "सोलापूर", "कोल्हापूर")):
            pune_score = 70
        elif any(k in lower_text for k in ("statewide", "36 districts", "सर्व जिल्हे", "संपूर्ण राज्य")):
            pune_score = 35
        else:
            pune_score = 0

        # Kotak GBD Product mapping
        if document_type == "IAS/Officer Transfer":
            kotak_product: KotakGBDProductLiteral = "Signatory Transition"
        elif "sparsh" in lower_text or "e-kuber" in lower_text or "pfms" in lower_text:
            kotak_product = "SNA-SPARSH"
        elif any(k in lower_text for k in ("dbt", "mahadbt", "beneficiar", "scholarship", "शिष्यवृत्ती", "अनुदान", "लाभार्थी")) or "SARTHI Pune" in pune_matches:
            kotak_product = "DBT Mandate"
        elif any(k in lower_text for k in ("escrow", "land acquisition", "भूसंपादन", "spv", "ring road", "metro", "midc")) or any(
            x in pune_matches for x in ("PMRDA", "MahaMetro Pune", "Pune Smart City", "MIDC Hinjawadi", "MIDC Chakan", "MIDC Ranjangaon", "MIDC Talegaon")
        ):
            kotak_product = "Escrow/SPV"
        elif "cna" in lower_text or "central nodal" in lower_text:
            kotak_product = "CNA"
        elif any(k in lower_text for k in ("sna", "nodal account", "state nodal", "नोडल खाते")) or is_new_scheme:
            kotak_product = "Single Nodal Account"
        else:
            kotak_product = "CASA Float"

        # Parse officer transfers when document_type == IAS/Officer Transfer
        officer_transfers: List[OfficerTransferItem] = []
        if document_type == "IAS/Officer Transfer":
            officer_transfers = self._parse_officer_lines_heuristic(original_corpus)

        # Scores
        if release_cr >= 500:
            mag = 30
        elif release_cr >= 100:
            mag = 22
        elif release_cr >= 50:
            mag = 15
        elif release_cr >= 10:
            mag = 10
        elif release_cr > 0:
            mag = 5
        else:
            mag = 0

        if release_cr == 0.0:
            fund_flow_score = 10 if document_type == "Administrative Approval" else 0
            banking_score = 75 if document_type == "IAS/Officer Transfer" else (30 if outlay_cr > 0 else 10)
        else:
            fund_flow_score = min(100, mag + 25 + (15 if is_new_scheme else 8) + (15 if pune_score >= 80 else 10) + 12)
            banking_score = min(
                100,
                int(min(25.0, (release_cr / 300.0) * 25.0) + 20 + (15 if pune_matches else 10) + (15 if pune_score >= 80 else 8) + 20),
            )

        dept_name = str(
            gr_record.get("department_name") or gr_record.get("department") or "General Administration Department"
        )
        gr_no = str(gr_record.get("gr_number") or gr_record.get("gr_code") or "GR-UNKNOWN")
        subj = str(gr_record.get("subject_en") or original_corpus[:180] or "Government Resolution").strip()
        target_agency = pune_matches[0] if pune_matches else dept_name

        if document_type == "Corrigendum (Shuddhipatrak)":
            fact = f"Corrigendum (Shuddhipatrak) {gr_no} modifies prior resolution text; ₹0.00 Cr new funds released."
            inference = "Administrative text correction only — prevents false-positive treasury disbursement alerts."
            prediction = "No new fund float; verify existing mandate documentation if signatory/agency name changed."
        elif document_type == "IAS/Officer Transfer":
            fact = f"Transfer order {gr_no} records {len(officer_transfers) or 1} senior administrative posting movement(s)."
            inference = "Authorized bank signatories and DDO/Commissioner relationships are transitioning immediately."
            prediction = f"Initiate {kotak_product} courtesy outreach within 24 hours to lock institutional CASA/Escrow."
        else:
            fact = (
                f"GR {gr_no} ({document_type}): Current sanctioned release ₹{release_cr:.2f} Cr "
                f"(Total scheme outlay ₹{outlay_cr:.2f} Cr) under {dept_name}."
            )
            inference = (
                f"Immediate liquidity of ₹{release_cr:.2f} Cr requires designated drawing/nodal banking rails."
                if release_cr > 0
                else f"Administrative approval for ₹{outlay_cr:.2f} Cr envelope; track upcoming release GR."
            )
            prediction = f"Kotak GBD should pitch {kotak_product} to {target_agency}."

        ev_type = (
            "fund_release"
            if document_type in ("Fresh Sanction", "Tranche Release") and release_cr > 0
            else "allocation"
        )

        validated = GRExtractionResult(
            department=dept_name,
            gr_number=gr_no,
            gr_date=str(gr_record.get("gr_date") or datetime.date.today().isoformat()),
            subject=subj[:300],
            document_type=document_type,
            new_scheme=is_new_scheme,
            scheme_name=scheme_name,
            total_scheme_outlay_crores=outlay_cr,
            current_sanctioned_release_crores=release_cr,
            verbatim_financial_proof=verbatim_quote,
            proof_page_number=proof_page,
            verification_confidence="Verify_PDF",
            kotak_gbd_product=kotak_product,
            pune_region_match=pune_matches,
            officer_transfers=officer_transfers,
            financial_events=(
                [FinancialEventItem(amount_cr=release_cr, type=ev_type, agency=target_agency)]
                if release_cr > 0
                else []
            ),
            pune_score=pune_score,
            fund_flow_score=fund_flow_score,
            banking_opportunity_score=banking_score,
            confidence=0.82,
            reasoning=ReasoningBlock(fact=fact, inference=inference, prediction=prediction),
        )
        return self._enforce_banking_guardrails(validated, full_text=original_corpus, gr_record=gr_record, is_heuristic=True)

    @staticmethod
    def _extract_posting_location(desig: str) -> str:
        clean = (desig or "").strip().rstrip(".,;")
        if not clean:
            return ""
        parts = [p.strip() for p in re.split(r"[,;.]\s*", clean) if p.strip()]
        if parts:
            tail = parts[-1]
            # Keep short city/district suffixes like "MUMBAI", "Navi Mumbai", "SOLAPUR", "Pune"
            if 2 <= len(tail) <= 28 and re.fullmatch(r"[A-Za-z][A-Za-z \-]{1,27}", tail):
                if not any(w in tail.lower() for w in ("department", "corporation", "board", "authority", "commissioner", "director", "secretary", "society", "limited", "office", "division")):
                    return tail.title() if tail.isupper() else tail
        if is_pune_posting(clean):
            return "Pune"
        if "mumbai" in clean.lower() or "mantralaya" in clean.lower():
            return "Mumbai"
        return "Maharashtra"

    @classmethod
    def _parse_mahaias_notice_text(
        cls,
        text: str,
        fallback_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Deterministically parses official MahaIAS / GAD numbered transfer lists
        including `(IAS:RR:YYYY)`, `(IAS:SCS:YYYY)`, `(Appointment by Promotion, DoPT ...)`,
        and `Change the order dated ... and has been posted as ...`.
        """
        if not text:
            return []
        raw = text.replace("\r\n", "\n").replace("\r", "\n")
        header_date = fallback_date or ist_today().isoformat()
        hdr_m = re.search(r"dated\s+(\d{2})[./-](\d{2})[./-](\d{4})", raw[:200], re.IGNORECASE)
        if hdr_m:
            header_date = f"{hdr_m.group(3)}-{hdr_m.group(2)}-{hdr_m.group(1)}"

        chunks = re.split(r"(?:^|\n)\s*\d{1,3}[.)]\s+", raw)
        results: List[Dict[str, Any]] = []
        verb_re = re.compile(
            r"(?:change\s+the\s+order\s+dated\s+[\d./-]+\s+and\s+)?(?:has\s+been|is|was|are)?\s*(?:posted\s*/\s*appointed|posted|appointed)\s+as\s+(.+)$",
            re.IGNORECASE,
        )
        entry_re = re.compile(
            r"^(?:(?P<title>Shri\.?|Smt\.?|Dr\.?|Mr\.?|Ms\.?|Mrs\.?|Kum\.?)\s*)?"
            r"(?P<name>[A-Z][A-Za-z.\- ]{2,70}?)\s*"
            r"[\(\[](?P<meta>[^\)\]]+(?:\([^\)]*\)[^\)\]]*)*)[\)\]]\s*(?P<rest>.+)$"
        )

        for chunk in chunks:
            line = re.sub(r"\s+", " ", chunk).strip()
            if len(line) < 20:
                continue
            m = entry_re.match(line)
            if not m:
                continue
            meta = m.group("meta").strip()
            rest = m.group("rest").strip()
            if not any(k in meta.lower() for k in ("ias", "appointment by promotion", "dopt", "batch")):
                continue
            verb_m = verb_re.search(rest)
            if not verb_m:
                continue

            title = (m.group("title") or "").strip()
            raw_name = f"{title} {m.group('name').strip()}".strip() if title else m.group("name").strip()
            name = normalize_officer_name(raw_name)
            batch_m = re.search(r"IAS:(?:RR|SCS|NSCS|Select|[A-Z]{2}):(\d{4})", meta, re.IGNORECASE) or re.search(
                r"Batch\s*(\d{4})", meta, re.IGNORECASE
            )
            batch_year = int(batch_m.group(1)) if batch_m else None

            old_desig = rest[: verb_m.start()].strip(" ,.;:-")
            old_desig = re.sub(r"^change\s+the\s+order\s+dated\s+[\d./-]+\s*(?:and)?\s*", "", old_desig, flags=re.IGNORECASE).strip()
            new_desig = re.sub(r"\s+in\s+place\s+of\s+.*$", "", verb_m.group(1).strip(), flags=re.IGNORECASE).strip().rstrip(".")
            if not name or not new_desig:
                continue

            old_loc = cls._extract_posting_location(old_desig) if old_desig else ""
            new_loc = cls._extract_posting_location(new_desig)
            is_pune = is_pune_posting(f"{old_desig} {old_loc} {new_desig} {new_loc}")

            norm_old = re.sub(r"[^a-z0-9]+", "", old_desig.lower())
            norm_new = re.sub(r"[^a-z0-9]+", "", new_desig.lower())
            if norm_old and norm_old == norm_new:
                action = "Promotion / retained in same post — verify updated signing mandate with department."
            elif is_pune:
                action = f"High-priority Pune desk outreach: engage {name} on Signatory Transition (CASA/Escrow/DBT)."
            else:
                action = f"Engage {name} on Signatory Transition and institutional CASA/Escrow mandates."

            results.append(
                {
                    "officer_name": name,
                    "cadre": "IAS",
                    "batch_year": batch_year,
                    "old_designation": old_desig[:250],
                    "new_designation": new_desig[:250],
                    "old_department": old_desig[:250],
                    "new_department": new_desig[:250],
                    "old_location": old_loc[:100],
                    "new_location": (new_loc or ("Pune" if is_pune else "Maharashtra"))[:100],
                    "transfer_date": header_date,
                    "is_pune_relevant": is_pune,
                    "action_recommended": action,
                }
            )
        return results

    @classmethod
    def _parse_officer_lines_heuristic(cls, text: str) -> List[OfficerTransferItem]:
        parsed = cls._parse_mahaias_notice_text(text)
        if parsed:
            return [
                OfficerTransferItem(
                    officer_name=item["officer_name"],
                    cadre=item["cadre"],
                    batch_year=item["batch_year"],
                    old_designation=item["old_designation"],
                    new_designation=item["new_designation"],
                    old_department=item["old_department"],
                    new_department=item["new_department"],
                    old_location=item["old_location"],
                    new_location=item["new_location"],
                    is_pune_relevant=item["is_pune_relevant"],
                    action_recommended=item["action_recommended"],
                )
                for item in parsed
            ]

        items: List[OfficerTransferItem] = []
        pattern = re.compile(
            r"(?:Shri\.?|Smt\.?|Dr\.?|Mr\.?|Ms\.?)\s+([A-Z][A-Za-z.\- ]{3,50}?),\s*IAS"
            r"(?:\s*\(Batch\s*(\d{4})\))?[^.\n]*?(?:posted\s+as|appointed\s+as)\s+([^.\n]{5,120})",
            re.IGNORECASE,
        )
        for m in pattern.finditer(text):
            name = normalize_officer_name(m.group(1))
            batch = int(m.group(2)) if m.group(2) else None
            new_desig = m.group(3).strip()
            pune_rel = is_pune_posting(new_desig)
            loc = cls._extract_posting_location(new_desig)
            items.append(
                OfficerTransferItem(
                    officer_name=name,
                    cadre="IAS",
                    batch_year=batch,
                    new_designation=new_desig[:120],
                    new_department=new_desig[:120],
                    new_location=loc,
                    is_pune_relevant=pune_rel,
                    action_recommended=f"Engage {name} on Signatory Transition and institutional CASA/Escrow mandates.",
                )
            )
        return items

    # ==========================================================================
    # Google Search-Grounded IAS / Commissioner / Collector Transfer Radar
    # ==========================================================================
    def fetch_grounded_ias_transfers(self) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """
        Optional secondary radar using Google Search grounding (`config.yaml` model)
        to find verified last-14-day Maharashtra IAS transfers backed by real URLs in
        `grounding_metadata.grounding_chunks`. Disabled by default unless Vertex AI is
        active or `ENABLE_GROUNDED_IAS_SEARCH=true` to avoid burning Free Tier quota.
        Returns `(verified_items, status_or_error)`.
        """
        flag = (os.getenv("ENABLE_GROUNDED_IAS_SEARCH") or "").strip().lower()
        enabled = flag == "true" if flag else self.use_vertex
        if not enabled:
            return [], "disabled"
        if not self.client or not HAS_GENAI:
            return [], "client_unavailable"

        today_iso = ist_today().isoformat()
        prompt = (
            f"Today is {today_iso}. Search verified official Maharashtra government notifications and major Indian "
            "news portals from the last 14 days for confirmed senior Maharashtra IAS officer, Municipal Commissioner "
            "(especially PMC, PCMC, PMRDA), District Collector, Zilla Parishad CEO, or Mantralaya Principal/Additional "
            "Chief Secretary transfer/posting orders (strictly IAS / Class-1; exclude Group-B / BDO / Tehsildar). "
            "Return ONLY a JSON array (empty array `[]` if none in the last 14 days) where each object has keys: "
            "`officer_name`, `cadre`, `batch_year`, `old_designation`, `new_designation`, `old_department`, "
            "`new_department`, `old_location`, `new_location`, `transfer_date` (YYYY-MM-DD), `is_pune_relevant` (bool), "
            "`action_recommended`, and `source_url`."
        )

        response = None
        last_ground_err: Optional[Exception] = None
        clients_to_try = [c for c in (self.client, self._fallback_api_client) if c is not None]
        for active_client in clients_to_try:
            for ground_model in dict.fromkeys(m for m in (self.fallback_model, self.model_name) if m):
                try:
                    response = active_client.models.generate_content(
                        model=ground_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            tools=[types.Tool(google_search=types.GoogleSearch())],
                            temperature=0.1,
                        ),
                    )
                    break
                except Exception as exc:
                    last_ground_err = exc
                    logger.warning("Grounded IAS search failed on %s: %s", ground_model, exc)
            if response is not None:
                break

        if response is None:
            err_msg = str(last_ground_err or "no_response")[:300]
            if last_ground_err:
                logger.warning("Grounded IAS transfer search exhausted models: %s", last_ground_err)
            return [], err_msg

        try:
            grounded_urls: List[str] = []
            chunk_uris: Dict[int, str] = {}
            support_spans: List[Tuple[str, List[str]]] = []

            for cand in getattr(response, "candidates", None) or []:
                gm = getattr(cand, "grounding_metadata", None)
                if not gm:
                    continue
                for idx, chunk in enumerate(getattr(gm, "grounding_chunks", None) or []):
                    web = getattr(chunk, "web", None)
                    uri = getattr(web, "uri", None) if web else None
                    if uri and str(uri).startswith(("http://", "https://")):
                        u_str = str(uri)
                        chunk_uris[idx] = u_str
                        if u_str not in grounded_urls:
                            grounded_urls.append(u_str)
                for sup in getattr(gm, "grounding_supports", None) or []:
                    seg = getattr(sup, "segment", None)
                    seg_txt = str(getattr(seg, "text", "") or "").lower()
                    idxs = getattr(sup, "grounding_chunk_indices", None) or []
                    uris = [chunk_uris[i] for i in idxs if i in chunk_uris]
                    if seg_txt and uris:
                        support_spans.append((seg_txt, uris))

            if not grounded_urls:
                return [], "no_grounded_urls"

            raw_txt = (response.text or "").strip()
            json_match = re.search(r"\[[\s\S]*\]", raw_txt)
            if not json_match:
                return [], "no_json_array"

            parsed_list = json.loads(json_match.group(0))
            if not isinstance(parsed_list, list):
                return [], "invalid_json_shape"

            verified_items: List[Dict[str, Any]] = []
            grounded_set = set(grounded_urls)
            grounded_hosts = {(urlparse(u).hostname or "").lower() for u in grounded_urls}
            skip_titles = {"shri", "smt", "ias", "ips", "ifs", "dr", "mr", "ms", "mrs"}

            for entry in parsed_list:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("officer_name") or entry.get("name") or "").strip()
                new_desig = str(entry.get("new_designation") or "").strip()
                if not name or not new_desig:
                    continue
                cadre_str = str(entry.get("cadre") or "IAS").strip()
                if "group-b" in f"{cadre_str} {new_desig}".lower() or "गट-ब" in f"{cadre_str} {new_desig}":
                    continue

                # 1. Exact per-officer citation lookup (require >=2 tokens when available to avoid surname collisions)
                name_tokens = [
                    t.lower()
                    for t in re.split(r"[^A-Za-z]+", name)
                    if len(t) >= 4 and t.lower() not in skip_titles
                ]
                min_matches = 2 if len(name_tokens) >= 2 else 1
                verified_url = ""
                for seg_txt, uris in support_spans:
                    if name_tokens and sum(1 for tok in name_tokens if tok in seg_txt) >= min_matches:
                        verified_url = uris[0]
                        break

                # 2. Fallback to exact grounded URL or matching grounded domain on entry.source_url
                if not verified_url:
                    cand_url = str(entry.get("source_url") or "").strip()
                    cand_host = (urlparse(cand_url).hostname or "").lower() if cand_url.startswith("http") else ""
                    if cand_url in grounded_set:
                        verified_url = cand_url
                    elif cand_host and cand_host in grounded_hosts:
                        verified_url = next(u for u in grounded_urls if (urlparse(u).hostname or "").lower() == cand_host)
                    elif len(parsed_list) == 1 and grounded_urls:
                        verified_url = grounded_urls[0]

                # Drop ungrounded officer claims rather than stamping an unrelated URL
                if not verified_url:
                    continue

                verified_items.append(
                    {
                        "officer_name": name,
                        "cadre": str(entry.get("cadre") or "IAS"),
                        "batch_year": entry.get("batch_year") if isinstance(entry.get("batch_year"), int) else None,
                        "old_designation": str(entry.get("old_designation") or ""),
                        "new_designation": new_desig,
                        "old_department": str(entry.get("old_department") or ""),
                        "new_department": str(entry.get("new_department") or new_desig),
                        "old_location": str(entry.get("old_location") or ""),
                        "new_location": str(entry.get("new_location") or "Maharashtra"),
                        "transfer_date": str(entry.get("transfer_date") or today_iso),
                        "is_pune_relevant": bool(
                            entry.get("is_pune_relevant")
                            or is_pune_posting(
                                f"{entry.get('old_designation', '')} {entry.get('old_location', '')} "
                                f"{new_desig} {entry.get('new_location', '')}"
                            )
                        ),
                        "action_recommended": str(
                            entry.get("action_recommended")
                            or f"Engage {name} promptly on Signatory Transition & nodal banking mandates."
                        ),
                        "source_url": verified_url,
                        "source_type": "Google_Search_Grounded",
                    }
                )
            return verified_items, None
        except Exception as exc:
            logger.warning("Grounded IAS transfer search failed: %s", exc)
            return [], str(exc)[:300]

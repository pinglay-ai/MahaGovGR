"""
database.py
================================================================================
SQLAlchemy ORM models, Turso Cloud (`sqlite+tursohttp` / `sqlite+libsql`) and
local SQLite WAL connection management, schema auto-migrations, reference lookup
seeding, and cross-run email deduplication ledger helpers for the Kotak Mahindra
Bank GBD Maharashtra Government Intelligence Monitor.
================================================================================
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker

from turso_http import (
    build_sqlalchemy_turso_url,
    register_turso_dialect,
)

logger = logging.getLogger("database")

Base = declarative_base()


def _utcnow() -> datetime.datetime:
    """Naive UTC timestamp compatible with SQLite/Turso DateTime columns."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def ist_today() -> datetime.date:
    """Returns current calendar date in IST (Asia/Kolkata) regardless of host UTC clock."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date()


# ------------------------------------------------------------------------------
# ORM Models (11 Core Entities + RunHistory Alias)
# ------------------------------------------------------------------------------

class Department(Base):
    """Maharashtra Government Administrative Departments (13 core departments incl. GAD)."""

    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), unique=True, index=True, nullable=False)
    name_en = Column(String(255), nullable=False)
    name_mr = Column(String(255), nullable=True)
    slug = Column(String(100), unique=True, index=True)
    total_budget_fy_cr = Column(Float, default=0.0)
    current_fy_allocation_cr = Column(Float, default=0.0)
    yoy_growth_pct = Column(Float, default=0.0)
    department_score = Column(Float, default=0.0)
    active_schemes_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    gr_documents = relationship(
        "GRDocument", back_populates="department", cascade="all, delete-orphan"
    )
    schemes = relationship("Scheme", back_populates="department")
    officers = relationship("Officer", back_populates="current_department")


class GRDocument(Base):
    """Core Government Resolution (GR) document with banking-grade Marathi extraction fields."""

    __tablename__ = "gr_documents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    gr_code = Column(String(64), unique=True, index=True, nullable=False)
    gr_number = Column(String(100), unique=True, index=True, nullable=False)
    gr_date = Column(Date, index=True, nullable=False)
    department_id = Column(
        Integer, ForeignKey("departments.id"), nullable=False, index=True
    )

    # Metadata & Raw Text
    subject_en = Column(Text, nullable=False)
    subject_mr = Column(Text, nullable=True)
    raw_text_en = Column(Text, nullable=True)
    raw_text_mr = Column(Text, nullable=True)
    file_path = Column(String(500), nullable=True)
    source_url = Column(String(500), nullable=True)
    commit_hash = Column(String(40), index=True, nullable=True)
    pdf_sha256 = Column(String(64), nullable=True, index=True)

    # Banking-Grade Multimodal Extraction Fields
    document_type = Column(String(60), default="Fresh Sanction", index=True)
    total_scheme_outlay_crores = Column(Float, default=0.0)
    current_sanctioned_release_crores = Column(Float, default=0.0, index=True)
    total_amount_cr = Column(Float, default=0.0, index=True)
    primary_event_type = Column(String(50), index=True)
    is_new_scheme = Column(Boolean, default=False, index=True)
    scheme_name = Column(String(255), nullable=True)

    verbatim_financial_proof = Column(Text, nullable=True)
    proof_page_number = Column(Integer, nullable=True)
    verification_confidence = Column(String(20), default="High")
    kotak_gbd_product = Column(String(100), nullable=True)
    pune_region_match = Column(Text, nullable=True)  # JSON array string of matched Pune entities

    # Scores (0-100)
    fund_flow_score = Column(Integer, default=0, index=True)
    banking_opportunity_score = Column(Integer, default=0, index=True)
    pune_relevance_score = Column(Integer, default=0, index=True)
    ai_confidence = Column(Float, default=0.0)

    # Reasoning (Fact, Inference, Prediction)
    reasoning_fact = Column(Text, nullable=True)
    reasoning_inference = Column(Text, nullable=True)
    reasoning_prediction = Column(Text, nullable=True)

    # Dispatch & Audit Timestamps
    emailed_at = Column(DateTime, nullable=True, index=True)
    processed_at = Column(DateTime, default=_utcnow)
    created_at = Column(DateTime, default=_utcnow)

    department = relationship("Department", back_populates="gr_documents")
    financial_events = relationship(
        "FinancialEvent", back_populates="gr_document", cascade="all, delete-orphan"
    )
    alerts = relationship(
        "Alert", back_populates="gr_document", cascade="all, delete-orphan"
    )
    scheme_allocations = relationship(
        "SchemeAllocation", back_populates="gr_document", cascade="all, delete-orphan"
    )

    def __init__(self, **kwargs: Any) -> None:
        if not kwargs.get("gr_code") and kwargs.get("gr_number"):
            kwargs["gr_code"] = str(kwargs["gr_number"])[:64]
        elif not kwargs.get("gr_number") and kwargs.get("gr_code"):
            kwargs["gr_number"] = str(kwargs["gr_code"])[:100]
        super().__init__(**kwargs)


class FinancialEvent(Base):
    """Granular fund flow lines, agencies, and Pune components within a GR."""

    __tablename__ = "financial_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    gr_document_id = Column(
        Integer, ForeignKey("gr_documents.id"), nullable=False, index=True
    )

    amount_cr = Column(Float, nullable=False, default=0.0)
    event_type = Column(String(50), nullable=False, index=True)
    agency_name = Column(String(255), nullable=True)
    purpose = Column(Text, nullable=True)
    budget_head = Column(String(100), nullable=True)
    is_pune_related = Column(Boolean, default=False, index=True)
    pune_component_cr = Column(Float, default=0.0)
    created_at = Column(DateTime, default=_utcnow)

    gr_document = relationship("GRDocument", back_populates="financial_events")


class Scheme(Base):
    """Government Schemes tracked across Maharashtra & Pune Division."""

    __tablename__ = "schemes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(100), unique=True, index=True, nullable=True)
    name_en = Column(String(255), nullable=False, index=True)
    name_mr = Column(String(255), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)

    is_new = Column(Boolean, default=False)
    launch_date = Column(Date, nullable=True)
    total_allocation_cr = Column(Float, default=0.0)
    current_fy_released_cr = Column(Float, default=0.0)
    target_beneficiaries = Column(String(255), nullable=True)
    coverage_scope = Column(String(100), default="Statewide")
    status = Column(String(50), default="Active")

    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    department = relationship("Department", back_populates="schemes")
    allocations = relationship(
        "SchemeAllocation", back_populates="scheme", cascade="all, delete-orphan"
    )


class SchemeAllocation(Base):
    """Historical allocation and tranche release milestones for a Scheme."""

    __tablename__ = "scheme_allocations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scheme_id = Column(Integer, ForeignKey("schemes.id"), nullable=False, index=True)
    gr_document_id = Column(Integer, ForeignKey("gr_documents.id"), nullable=True)

    financial_year = Column(String(20), nullable=False)
    allocation_amount_cr = Column(Float, default=0.0)
    release_amount_cr = Column(Float, default=0.0)
    allocation_type = Column(String(50), default="Regular")
    districts_covered = Column(Text, nullable=True)
    recorded_at = Column(DateTime, default=_utcnow)

    scheme = relationship("Scheme", back_populates="allocations")
    gr_document = relationship("GRDocument", back_populates="scheme_allocations")


class ImplementingAgency(Base):
    """Municipal corporations, development authorities, MIDC estates, SPVs, and ZPs."""

    __tablename__ = "implementing_agencies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), unique=True, index=True)
    name = Column(String(255), nullable=False, index=True)
    agency_type = Column(String(100), nullable=True)
    district = Column(String(100), nullable=True, index=True)
    is_pune_region = Column(Boolean, default=False, index=True)
    total_fund_flow_cr = Column(Float, default=0.0)
    current_banking_partner = Column(String(100), nullable=True)
    kotak_opportunity_rating = Column(String(20), default="High")
    created_at = Column(DateTime, default=_utcnow)


class Officer(Base):
    """IAS and Class-1 Senior Officers in Maharashtra Administration."""

    __tablename__ = "officers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False, index=True)
    cadre = Column(String(50), default="IAS")
    batch_year = Column(Integer, nullable=True)
    current_designation = Column(String(255), nullable=True)
    current_department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    current_posting_location = Column(String(100), nullable=True)

    pune_connection_flag = Column(Boolean, default=False, index=True)
    influence_score = Column(Integer, default=50)
    priority_score = Column(Integer, default=50, index=True)
    kotak_rm_assigned = Column(String(100), nullable=True)
    relationship_status = Column(String(50), default="Prospect")
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    current_department = relationship("Department", back_populates="officers")
    movements = relationship(
        "OfficerMovement", back_populates="officer", cascade="all, delete-orphan"
    )


class OfficerMovement(Base):
    """Verified IAS / senior officer transfer orders (GAD GRs & grounded sources)."""

    __tablename__ = "officer_movements"

    id = Column(Integer, primary_key=True, autoincrement=True)
    officer_id = Column(Integer, ForeignKey("officers.id"), nullable=False, index=True)
    transfer_date = Column(Date, nullable=False, index=True)

    old_designation = Column(String(255), nullable=True)
    new_designation = Column(String(255), nullable=False)
    old_department = Column(String(255), nullable=True)
    new_department = Column(String(255), nullable=False)
    old_location = Column(String(100), nullable=True)
    new_location = Column(String(100), nullable=False)

    is_pune_relevant = Column(Boolean, default=False, index=True)
    new_dept_annual_budget_cr = Column(Float, default=0.0)
    officer_priority_score = Column(Integer, default=50)
    action_recommended = Column(Text, nullable=True)
    source_url = Column(String(500), nullable=True)
    source_type = Column(String(50), default="GAD_GR")
    emailed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=_utcnow)

    officer = relationship("Officer", back_populates="movements")


class Alert(Base):
    """Commercial intelligence alerts triggered for Kotak Mahindra Bank GBD."""

    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    gr_document_id = Column(
        Integer, ForeignKey("gr_documents.id"), nullable=True, index=True
    )

    level = Column(String(20), nullable=False, index=True)  # RED, ORANGE, YELLOW, GREEN
    title = Column(String(255), nullable=False)
    summary = Column(Text, nullable=False)
    action_required = Column(Text, nullable=False)
    recommended_banking_product = Column(String(255), nullable=True)

    amount_cr = Column(Float, default=0.0)
    pune_score = Column(Integer, default=0)
    banking_opportunity_score = Column(Integer, default=0)
    is_pune_lead = Column(Boolean, default=False, index=True)

    status = Column(String(50), default="New", index=True)
    assigned_to_rm = Column(String(100), nullable=True)

    emailed_at = Column(DateTime, nullable=True, index=True)
    triggered_at = Column(DateTime, default=_utcnow, index=True)

    gr_document = relationship("GRDocument", back_populates="alerts")

    @property
    def gr_id(self) -> Optional[int]:
        """Read-only compatibility alias for `gr_document_id`."""
        return self.gr_document_id


class DailyRun(Base):
    """Audit log of daily ingestion, AI extraction, and email dispatch runs."""

    __tablename__ = "daily_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_date = Column(Date, default=datetime.date.today, index=True)
    start_time = Column(DateTime, default=_utcnow)
    end_time = Column(DateTime, nullable=True)

    status = Column(String(50), default="Running")  # Running, Completed, Failed
    ingestion_tier = Column(String(50), nullable=True)
    error_detail = Column(Text, nullable=True)
    last_commit_hash = Column(String(40), nullable=True)
    grs_fetched = Column(Integer, default=0)
    grs_processed = Column(Integer, default=0)
    red_alerts_count = Column(Integer, default=0)
    orange_alerts_count = Column(Integer, default=0)
    total_fund_tracked_cr = Column(Float, default=0.0)
    pune_fund_tracked_cr = Column(Float, default=0.0)
    email_dispatched = Column(Boolean, default=False)
    log_messages = Column(Text, nullable=True)


def parse_json_list_field(raw: Any) -> List[str]:
    """Safely parses JSON array or comma-delimited string fields such as `pune_region_match`."""
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        txt = raw.strip()
        if not txt:
            return []
        if txt.startswith("["):
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                return []
        return [p.strip() for p in txt.split(",") if p.strip()]
    return []


def compute_gr_financials(
    gr: GRDocument,
    events: Optional[List[FinancialEvent]] = None,
) -> Tuple[float, float, bool, float]:
    """
    Single source of truth returning `(release_cr, outlay_cr, is_pune, pune_release_cr)`
    across processor, FastAPI endpoints, and email briefings.
    """
    doc_type = (getattr(gr, "document_type", None) or "").lower()
    rel_attr = getattr(gr, "current_sanctioned_release_crores", None)
    if any(k in doc_type for k in ("corrigendum", "shuddhipatrak", "policy circular", "transfer")):
        release_cr = 0.0
    elif "administrative approval" in doc_type:
        release_cr = float(rel_attr) if rel_attr is not None else 0.0
    elif rel_attr is not None:
        release_cr = float(rel_attr)
    else:
        release_cr = float(getattr(gr, "total_amount_cr", 0.0) or 0.0)

    outlay_raw = float(getattr(gr, "total_scheme_outlay_crores", 0.0) or 0.0)
    outlay_cr = max(outlay_raw, release_cr)

    pune_tags = parse_json_list_field(getattr(gr, "pune_region_match", None))
    is_pune = bool(int(getattr(gr, "pune_relevance_score", 0) or 0) >= 70 or len(pune_tags) > 0)
    if not is_pune or release_cr <= 0.0:
        pune_release_cr = 0.0
    elif events:
        ev_pune = sum(float(e.pune_component_cr or 0.0) for e in events)
        pune_release_cr = ev_pune if 0.0 < ev_pune <= release_cr else release_cr
    else:
        pune_release_cr = release_cr

    return release_cr, outlay_cr, is_pune, pune_release_cr


_SENIOR_OFFICER_SIGNALS = (
    "ias",
    "ips",
    "ifs",
    "irs",
    "class-1",
    "class 1",
    "commissioner",
    "collector",
    "ceo",
    "chief executive",
    "secretary",
    "director",
    "metropolitan",
    "सचिव",
    "आयुक्त",
    "जिल्हाधिकारी",
    "मुख्य कार्यकारी",
)
_JUNIOR_CADRE_EXCLUSIONS = ("group-b", "group b", "class-2", "class ii", "गट-ब", "गट ब")


_PUNE_POSTING_TOKENS = (
    "pune",
    "pmc",
    "pcmc",
    "pmrda",
    "sarthi",
    "baramati",
    "pimpri",
    "chinchwad",
    "hinjawadi",
    "chakan",
    "ranjangaon",
    "talegaon",
    "पुणे",
    "सारथी",
    "पिंपरी",
)


def normalize_officer_name(name: str) -> str:
    """Canonicalizes honorifics, spacing, and trailing `, IAS` to prevent duplicate officer rows."""
    cleaned = re.sub(r"\s+", " ", (name or "").strip())
    cleaned = re.sub(r"^(Shri|Smt|Dr|Mr|Ms|Mrs|Kum)\.\s*", r"\1 ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r",\s*IAS\s*$", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def is_pune_posting(text: str) -> bool:
    """Single shared Pune-region posting check for old/new designations and locations."""
    low = (text or "").lower()
    for tok in _PUNE_POSTING_TOKENS:
        if tok in ("pmc", "pcmc", "pmrda"):
            if re.search(rf"\b{tok}\b", low):
                return True
        elif tok in low:
            return True
    return False


def is_actionable_senior_officer(
    cadre: Optional[str],
    designation: Optional[str],
    transfer_date: Optional[datetime.date] = None,
    max_age_days: int = 90,
) -> bool:
    """Filters production officer radar to recent senior IAS / Class-1 signatory postings."""
    blob = f"{cadre or ''} {designation or ''}".lower()
    if any(excl in blob for excl in _JUNIOR_CADRE_EXCLUSIONS):
        return False
    if not any(sig in blob for sig in _SENIOR_OFFICER_SIGNALS):
        return False
    if transfer_date is not None and max_age_days > 0:
        cutoff = ist_today() - datetime.timedelta(days=max_age_days)
        if transfer_date < cutoff:
            return False
    return True


def filter_actionable_movements(
    movements: List["OfficerMovement"],
    officer_map: Dict[int, "Officer"],
    mode: str = "production",
) -> List["OfficerMovement"]:
    """Shared officer-movement filter used by dashboard summary, Officers API, and email."""
    if mode != "production":
        return list(movements)
    return [
        m
        for m in movements
        if is_actionable_senior_officer(
            (officer_map.get(m.officer_id).cadre if m.officer_id in officer_map else "IAS"),
            m.new_designation,
            transfer_date=m.transfer_date,
        )
    ]


# ------------------------------------------------------------------------------
# Engine & Session Management (Turso Cloud + Local SQLite WAL + Demo Sandbox)
# ------------------------------------------------------------------------------

_ENGINE_CACHE: Dict[Tuple[str, str], Engine] = {}
_INITIALIZED_ENGINES: Set[Tuple[int, str]] = set()
_SESSION_FACTORIES: Dict[int, sessionmaker] = {}
_ENGINE_LOCK = threading.RLock()


class ManagedSession(Session):
    """SQLAlchemy Session supporting `.remove()` alongside context-manager & `.close()`."""

    def remove(self) -> None:
        self.close()


def _normalize_mode(mode: Optional[str]) -> str:
    raw = (mode or os.getenv("APP_MODE", "production") or "production").strip().lower()
    return "demo" if raw == "demo" else "production"


def _ensure_parent_dir(file_path: str) -> None:
    parent = os.path.dirname(file_path)
    if parent:
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError:
            pass


def get_storage_backend_name(mode: str = "production") -> str:
    """Returns `'demo_sandbox'`, `'turso_cloud'`, or `'local_sqlite'`."""
    if _normalize_mode(mode) == "demo":
        return "demo_sandbox"
    if os.getenv("TURSO_DATABASE_URL", "").strip():
        return "turso_cloud"
    return "local_sqlite"


def get_database_url(mode: str = "production") -> str:
    """
    Resolves database connection URL with strict isolation between Demo Sandbox
    and Live Production (Turso Cloud HTTPS -> DATABASE_URL -> Local SQLite WAL).
    """
    effective_mode = _normalize_mode(mode)
    is_vercel = bool(os.getenv("VERCEL"))

    if effective_mode == "demo":
        if is_vercel:
            return "sqlite:////tmp/demo_sandbox.db"
        _ensure_parent_dir("data/demo_sandbox.db")
        return "sqlite:///data/demo_sandbox.db"

    turso_url = os.getenv("TURSO_DATABASE_URL", "").strip()
    if turso_url:
        turso_token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        register_turso_dialect()
        return build_sqlalchemy_turso_url(turso_url, turso_token)

    explicit_db_url = os.getenv("DATABASE_URL", "").strip()
    if explicit_db_url:
        return explicit_db_url

    if is_vercel:
        return "sqlite:////tmp/maharashtra_gbd.db"

    _ensure_parent_dir("data/maharashtra_gbd.db")
    return "sqlite:///data/maharashtra_gbd.db"


def _is_file_sqlite_url(url: str) -> bool:
    return (
        url.startswith("sqlite:")
        and not url.startswith("sqlite+tursohttp:")
        and not url.startswith("sqlite+libsql:")
        and ":memory:" not in url
        and url not in ("sqlite://", "sqlite:///")
    )


def get_engine(db_url: Optional[str] = None, mode: str = "production") -> Engine:
    """
    Creates or retrieves a cached SQLAlchemy Engine.
    Attaches SQLite WAL + busy_timeout + foreign_keys PRAGMAs on file-based SQLite DBs.
    """
    effective_mode = _normalize_mode(mode)
    url = db_url or get_database_url(mode=effective_mode)
    cache_key = (url, effective_mode)

    with _ENGINE_LOCK:
        cached = _ENGINE_CACHE.get(cache_key)
        if cached is not None:
            return cached

        if url.startswith("sqlite+tursohttp:"):
            register_turso_dialect()
            engine = create_engine(url, echo=False)
        elif url.startswith("sqlite:"):
            if _is_file_sqlite_url(url):
                parsed = make_url(url)
                if parsed.database:
                    _ensure_parent_dir(parsed.database)
            connect_args = {"check_same_thread": False, "timeout": 30}
            engine = create_engine(url, connect_args=connect_args, echo=False)

            if _is_file_sqlite_url(url):
                @event.listens_for(engine, "connect")
                def _set_sqlite_wal_pragmas(dbapi_connection: Any, connection_record: Any) -> None:
                    cur = dbapi_connection.cursor()
                    cur.execute("PRAGMA journal_mode=WAL;")
                    cur.execute("PRAGMA busy_timeout=5000;")
                    cur.execute("PRAGMA synchronous=NORMAL;")
                    cur.execute("PRAGMA foreign_keys=ON;")
                    cur.close()
            else:
                @event.listens_for(engine, "connect")
                def _set_sqlite_memory_pragmas(dbapi_connection: Any, connection_record: Any) -> None:
                    cur = dbapi_connection.cursor()
                    cur.execute("PRAGMA foreign_keys=ON;")
                    cur.close()
        else:
            engine = create_engine(url, echo=False)

        _ENGINE_CACHE[cache_key] = engine
        return engine


# ------------------------------------------------------------------------------
# Idempotent Schema Migrations & Reference Lookup Seeding
# ------------------------------------------------------------------------------

_MIGRATION_COLUMNS: Dict[str, List[Tuple[str, str]]] = {
    "gr_documents": [
        ("gr_code", "VARCHAR(64)"),
        ("pdf_sha256", "VARCHAR(64)"),
        ("document_type", "VARCHAR(60) DEFAULT 'Fresh Sanction'"),
        ("total_scheme_outlay_crores", "FLOAT DEFAULT 0.0"),
        ("current_sanctioned_release_crores", "FLOAT DEFAULT 0.0"),
        ("verbatim_financial_proof", "TEXT"),
        ("proof_page_number", "INTEGER"),
        ("verification_confidence", "VARCHAR(20) DEFAULT 'High'"),
        ("kotak_gbd_product", "VARCHAR(100)"),
        ("pune_region_match", "TEXT"),
        ("emailed_at", "DATETIME"),
    ],
    "officer_movements": [
        ("source_url", "VARCHAR(500)"),
        ("source_type", "VARCHAR(50) DEFAULT 'GAD_GR'"),
        ("emailed_at", "DATETIME"),
    ],
    "alerts": [
        ("emailed_at", "DATETIME"),
    ],
    "daily_runs": [
        ("ingestion_tier", "VARCHAR(50)"),
        ("error_detail", "TEXT"),
    ],
}


def _ensure_schema_columns(engine: Engine) -> None:
    """Safely adds any missing columns when upgrading an older SQLite/Turso database."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    for table_name, expected_cols in _MIGRATION_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        present_cols = {c["name"] for c in inspector.get_columns(table_name)}
        missing = [(col_name, ddl) for col_name, ddl in expected_cols if col_name not in present_cols]
        if not missing:
            continue

        with engine.begin() as conn:
            for col_name, ddl in missing:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {ddl}"))
                if table_name == "gr_documents" and col_name == "gr_code":
                    conn.execute(
                        text(
                            "UPDATE gr_documents SET gr_code = SUBSTR(gr_number, 1, 64) "
                            "WHERE gr_code IS NULL OR gr_code = ''"
                        )
                    )
                    conn.execute(
                        text(
                            "CREATE UNIQUE INDEX IF NOT EXISTS ix_gr_documents_gr_code "
                            "ON gr_documents (gr_code)"
                        )
                    )


def seed_reference_data(session: Session) -> None:
    """
    Seeds official Maharashtra administrative departments (13 incl. GAD),
    real Pune & state implementing agencies (`total_fund_flow_cr=0.0`),
    and Maharashtra districts/divisions. Never seeds synthetic GRs or mock officers.
    """
    departments_data = [
        {"code": "UDD", "name_en": "Urban Development Department", "name_mr": "नगर विकास विभाग", "slug": "urban-development", "total_budget_fy_cr": 18500.0},
        {"code": "PWD", "name_en": "Public Works Department", "name_mr": "सार्वजनिक बांधकाम विभाग", "slug": "public-works", "total_budget_fy_cr": 24000.0},
        {"code": "RDD", "name_en": "Rural Development Department", "name_mr": "ग्राम विकास विभाग", "slug": "rural-development", "total_budget_fy_cr": 15200.0},
        {"code": "WRD", "name_en": "Water Resources Department", "name_mr": "जलसंपदा विभाग", "slug": "water-resources", "total_budget_fy_cr": 19800.0},
        {"code": "AGR", "name_en": "Agriculture & Farmers Welfare", "name_mr": "कृषी व शेतकरी कल्याण", "slug": "agriculture", "total_budget_fy_cr": 16400.0},
        {"code": "MED", "name_en": "Medical Education & Drugs", "name_mr": "वैद्यकीय शिक्षण व औषधी द्रव्ये", "slug": "medical-education", "total_budget_fy_cr": 11200.0},
        {"code": "EDU", "name_en": "School Education & Sports", "name_mr": "शालेय शिक्षण व क्रीडा", "slug": "school-education", "total_budget_fy_cr": 28000.0},
        {"code": "IND", "name_en": "Industries, Energy & Labour", "name_mr": "उद्योग, ऊर्जा व कामगार", "slug": "industries", "total_budget_fy_cr": 14500.0},
        {"code": "SJD", "name_en": "Social Justice & Special Assistance", "name_mr": "सामाजिक न्याय व विशेष सहाय्य", "slug": "social-justice", "total_budget_fy_cr": 13900.0},
        {"code": "TRD", "name_en": "Tribal Development Department", "name_mr": "आदिवासी विकास विभाग", "slug": "tribal-development", "total_budget_fy_cr": 12100.0},
        {"code": "HOM", "name_en": "Home Department", "name_mr": "गृह विभाग", "slug": "home", "total_budget_fy_cr": 22000.0},
        {"code": "FIN", "name_en": "Finance Department", "name_mr": "वित्त विभाग", "slug": "finance", "total_budget_fy_cr": 45000.0},
        {"code": "PLN", "name_en": "Planning Department", "name_mr": "नियोजन विभाग", "slug": "planning", "total_budget_fy_cr": 18200.0},
        {"code": "WSSD", "name_en": "Water Supply & Sanitation Department", "name_mr": "पाणीपुरवठा व स्वच्छता विभाग", "slug": "water-supply-sanitation", "total_budget_fy_cr": 9600.0},
        {"code": "PHD", "name_en": "Public Health Department", "name_mr": "सार्वजनिक आरोग्य विभाग", "slug": "public-health", "total_budget_fy_cr": 14800.0},
        {"code": "HTE", "name_en": "Higher & Technical Education", "name_mr": "उच्च व तंत्र शिक्षण विभाग", "slug": "higher-technical-education", "total_budget_fy_cr": 13400.0},
        {"code": "RFD", "name_en": "Revenue & Forest Department", "name_mr": "महसूल व वन विभाग", "slug": "revenue-forest", "total_budget_fy_cr": 15900.0},
        {"code": "GAD", "name_en": "General Administration Department", "name_mr": "सामान्य प्रशासन विभाग", "slug": "general-administration", "total_budget_fy_cr": 6800.0},
    ]

    existing_dept_codes = {row[0] for row in session.query(Department.code).all()}
    changed = False
    for dept in departments_data:
        if dept["code"] not in existing_dept_codes:
            session.add(Department(**dept))
            changed = True

    agencies_data = [
        {"code": "PMC", "name": "Pune Municipal Corporation", "agency_type": "Municipal Corporation", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "PCMC", "name": "Pimpri Chinchwad Municipal Corporation", "agency_type": "Municipal Corporation", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "PMRDA", "name": "Pune Metropolitan Region Development Authority", "agency_type": "Development Authority", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "PUNE_ZP", "name": "Pune Zilla Parishad", "agency_type": "Zilla Parishad", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MAHA_METRO_PUNE", "name": "Maha-Metro Rail Corporation (Pune Project)", "agency_type": "SPV", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "SARTHI_PUNE", "name": "SARTHI Pune (Chhatrapati Shahu Maharaj Research & Training Institute)", "agency_type": "Autonomous Institute", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "PUNE_SMART_CITY", "name": "Pune Smart City Development Corporation Ltd", "agency_type": "SPV", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MIDC_HINJAWADI", "name": "MIDC Rajiv Gandhi Infotech Park, Hinjawadi", "agency_type": "Industrial Estate", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MIDC_CHAKAN", "name": "MIDC Chakan Industrial Area", "agency_type": "Industrial Estate", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MIDC_RANJANGAON", "name": "MIDC Ranjangaon Five-Star Industrial Area", "agency_type": "Industrial Estate", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MIDC_TALEGAON", "name": "MIDC Talegaon Industrial Area", "agency_type": "Industrial Estate", "district": "Pune", "is_pune_region": True, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "CIDCO", "name": "City and Industrial Development Corporation", "agency_type": "Development Authority", "district": "Thane/Raigad", "is_pune_region": False, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
        {"code": "MSRDC", "name": "Maharashtra State Road Development Corp", "agency_type": "PSU", "district": "Mumbai/Statewide", "is_pune_region": False, "total_fund_flow_cr": 0.0, "kotak_opportunity_rating": "High"},
    ]

    existing_agency_codes = {row[0] for row in session.query(ImplementingAgency.code).all()}
    for ag in agencies_data:
        if ag["code"] not in existing_agency_codes:
            session.add(ImplementingAgency(**ag))
            changed = True

    if changed:
        session.commit()


def _get_session_factory(engine: Engine) -> sessionmaker:
    with _ENGINE_LOCK:
        factory = _SESSION_FACTORIES.get(id(engine))
        if factory is None:
            factory = sessionmaker(
                bind=engine,
                class_=ManagedSession,
                expire_on_commit=False,
            )
            _SESSION_FACTORIES[id(engine)] = factory
        return factory


def init_db(db_url: Optional[str] = None, mode: str = "production") -> Engine:
    """
    Creates tables, applies safe idempotent column migrations, seeds official
    lookup reference rows, and populates isolated showcase data ONLY when `mode == 'demo'`.
    """
    effective_mode = _normalize_mode(mode)
    engine = get_engine(db_url=db_url, mode=effective_mode)

    with _ENGINE_LOCK:
        Base.metadata.create_all(bind=engine)
        _ensure_schema_columns(engine)

        factory = _get_session_factory(engine)
        with factory() as ref_session:
            seed_reference_data(ref_session)

        if effective_mode == "demo":
            from demo_seed import ensure_demo_seeded

            ensure_demo_seeded(engine)

        _INITIALIZED_ENGINES.add((id(engine), effective_mode))
        return engine


def _engine_needs_init(engine: Engine, effective_mode: str) -> bool:
    if (id(engine), effective_mode) not in _INITIALIZED_ENGINES:
        return True
    url_str = str(engine.url)
    if _is_file_sqlite_url(url_str) and engine.url.database:
        if not os.path.exists(engine.url.database) or os.path.getsize(engine.url.database) == 0:
            return True
    return False


def get_session(engine: Optional[Engine] = None, mode: str = "production") -> ManagedSession:
    """Returns a thread-safe SQLAlchemy Session bound to an initialized Engine."""
    effective_mode = _normalize_mode(mode)
    if engine is None:
        candidate = get_engine(mode=effective_mode)
        if _engine_needs_init(candidate, effective_mode):
            engine = init_db(mode=effective_mode)
        else:
            engine = candidate

    factory = _get_session_factory(engine)
    return factory()


# ------------------------------------------------------------------------------
# Cross-Run Deduplication Ledger Helpers (`data/run_ledger.json`)
# ------------------------------------------------------------------------------

_MEMORY_LEDGER_CACHE: Dict[str, Dict[str, Any]] = {}


def load_run_ledger(path: str = "data/run_ledger.json") -> Dict[str, Any]:
    """Loads the persistent JSON run ledger, returning a clean structure if missing."""
    abs_key = os.path.abspath(path)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                runs = data.get("runs") if isinstance(data.get("runs"), list) else []
                codes = (
                    [str(c) for c in data.get("emailed_gr_codes", []) if c]
                    if isinstance(data.get("emailed_gr_codes"), list)
                    else []
                )
                mem = _MEMORY_LEDGER_CACHE.get(abs_key)
                if mem:
                    codes = list(dict.fromkeys([*codes, *mem.get("emailed_gr_codes", [])]))
                return {"runs": runs, "emailed_gr_codes": codes}
        except Exception as exc:
            logger.warning("Could not parse run ledger at %s: %s", path, exc)

    cached = _MEMORY_LEDGER_CACHE.get(abs_key)
    if cached is not None:
        return {
            "runs": list(cached.get("runs", [])),
            "emailed_gr_codes": list(cached.get("emailed_gr_codes", [])),
        }
    return {"runs": [], "emailed_gr_codes": []}


def is_gr_emailed_in_ledger(
    gr_code: str,
    path: str = "data/run_ledger.json",
) -> bool:
    """Checks whether `gr_code` has already been dispatched in a prior morning briefing."""
    cleaned = (gr_code or "").strip()
    if not cleaned:
        return False
    ledger = load_run_ledger(path=path)
    return cleaned in set(ledger.get("emailed_gr_codes", []))


def record_ledger_run(
    run_summary: Dict[str, Any],
    emailed_gr_codes: List[str],
    path: str = "data/run_ledger.json",
) -> None:
    """
    Records a run summary and newly emailed GR codes to `data/run_ledger.json`.
    Gracefully falls back to in-memory tracking if the filesystem is read-only (e.g. Vercel).
    """
    abs_key = os.path.abspath(path)
    ledger = load_run_ledger(path=path)

    entry = dict(run_summary or {})
    entry.setdefault("recorded_at", _utcnow().isoformat() + "Z")
    runs = [*ledger.get("runs", []), entry][-200:]

    cleaned_new = [str(c).strip() for c in (emailed_gr_codes or []) if str(c).strip()]
    merged_codes = list(dict.fromkeys([*ledger.get("emailed_gr_codes", []), *cleaned_new]))

    updated = {"runs": runs, "emailed_gr_codes": merged_codes}
    _MEMORY_LEDGER_CACHE[abs_key] = updated

    try:
        _ensure_parent_dir(path)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(updated, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    except OSError as exc:
        logger.debug("Read-only filesystem at %s; ledger kept in memory (%s)", path, exc)

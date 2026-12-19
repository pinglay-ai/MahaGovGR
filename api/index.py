from __future__ import annotations

import asyncio
from collections import deque
import datetime
import hashlib
import hmac
import json
import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import requests
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.orm import defer

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

load_dotenv(ROOT_DIR / ".env")

from ai_extractor import GRExtractor, validate_public_pdf_url  # noqa: E402
from database import (  # noqa: E402
    Alert,
    DailyRun,
    Department,
    FinancialEvent,
    GRDocument,
    ImplementingAgency,
    Officer,
    OfficerMovement,
    Scheme,
    SchemeAllocation,
    compute_gr_financials,
    get_session,
    get_storage_backend_name,
    init_db,
    is_actionable_senior_officer,
    parse_json_list_field,
)
from email_generator import IntelligenceEmailGenerator  # noqa: E402
from processor import GRProcessor  # noqa: E402

logger = logging.getLogger("mahagovgr.api")

MAX_PDF_BYTES = 20 * 1024 * 1024
_SYNC_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_SEVERITY_RANK = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "GREEN": 3}
# shortcut: per-process 5s TTL read cache & sliding-window rate limiter; move to Redis/Cloud Armor only if multi-instance horizontal abuse scales
_READ_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_READ_CACHE_TTL_SEC = 5.0
_RATE_BUCKETS: dict[tuple[str, str], deque[float]] = {}

_ALLOWED_PUBLIC_RMS = {
    "Rahul Deshmukh (Zonal Head Pune)",
    "Pooja Kulkarni (Senior RM PMRDA)",
    "Amitabh Sen (Head GBD Mumbai)",
    "Suresh Patil (Senior RM PWD)",
    "Vikram Gokhale (VP Institutional Pune)",
}
_ALLOWED_ALERT_STATUSES = {"New", "Assigned", "In Progress", "Closed"}

_PUNE_AGENCY_META: dict[str, tuple[tuple[str, ...], str, str]] = {
    "PMRDA": (
        ("pmrda", "pune metropolitan region", "ring road"),
        "Escrow/SPV & Land Acquisition Compensation Payouts",
        "Metropolitan Commissioner, PMRDA",
    ),
    "PMC": (
        ("pmc", "pune municipal corporation"),
        "Property Tax CMS Gateway & Municipal Bond Escrow",
        "Municipal Commissioner, PMC",
    ),
    "PCMC": (
        ("pcmc", "pimpri chinchwad", "pimpri-chinchwad"),
        "Vendor Payout CMS & Institutional CASA Float",
        "Municipal Commissioner, PCMC",
    ),
    "MAHA_METRO_PUNE": (
        ("mahametro", "maha-metro", "maha metro", "pune metro"),
        "Project Escrow & Transit Fare Collection PG",
        "Managing Director, Maha-Metro",
    ),
    "SARTHI_PUNE": (
        ("sarthi", "सारथी"),
        "SNA-SPARSH & Scholar DBT Mandate",
        "Managing Director, SARTHI Pune",
    ),
    "PUNE_ZP": (
        ("pune zp", "zp pune", "pune zilla parishad", "zilla parishad pune"),
        "Single Nodal Account (SNA) & DPDC Disbursements",
        "Chief Executive Officer, ZP Pune",
    ),
    "PUNE_SMART_CITY": (
        ("pune smart city", "smart city pune", "pscdcl"),
        "SPV Escrow & Smart Infrastructure Vendor CMS",
        "CEO, Pune Smart City SPV",
    ),
    "MIDC_HINJAWADI": (
        ("midc hinjawadi", "midc hinjewadi", "rajiv gandhi infotech"),
        "IT Park Infrastructure Escrow & Utility CMS",
        "Regional Officer, MIDC Hinjawadi",
    ),
    "MIDC_CHAKAN": (
        ("midc chakan", "chakan industrial"),
        "Auto Cluster Industrial Escrow & Land Allotment CMS",
        "Regional Officer, MIDC Chakan",
    ),
    "MIDC_RANJANGAON": (
        ("midc ranjangaon", "ranjangaon five-star", "ranjangaon industrial"),
        "Industrial Corridor Escrow & Vendor Payouts",
        "Regional Officer, MIDC Ranjangaon",
    ),
    "MIDC_TALEGAON": (
        ("midc talegaon", "talegaon industrial"),
        "Industrial Phase Expansion Escrow & CASA Float",
        "Regional Officer, MIDC Talegaon",
    ),
}

app = FastAPI(
    title="Maharashtra Government Business Intelligence Monitor — Kotak GBD",
    version="2.2.0",
)

ACTION_SESSION_COOKIE = "kotak_gbd_action_session"
ACTION_SESSION_TTL_SECONDS = 7 * 24 * 3600

_cors_origins = [o.strip() for o in (os.getenv("CORS_ORIGINS") or "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type", "X-Kotak-Data-Mode", "X-Kotak-Pin"],
    )


class AlertUpdatePayload(BaseModel):
    assigned_to_rm: Optional[str] = None
    status: Optional[str] = None


class PasscodePayload(BaseModel):
    passcode: str


def _configured_passcode() -> str:
    return (os.getenv("TEAM_ACCESS_PASSCODE") or "").strip()


def _is_pin_gate_enabled() -> bool:
    """Enforces PIN on outbound email dispatch when TEAM_ACCESS_PASSCODE is configured."""
    return bool(_configured_passcode())


def _session_signing_key(passcode: str) -> bytes:
    secret = (os.getenv("SESSION_SECRET") or "").strip()
    if not secret:
        srv_salt = (os.getenv("TURSO_AUTH_TOKEN") or os.getenv("RESEND_API_KEY") or "local-dev-salt")[:24]
        secret = f"kotak-gbd-action-v2:{srv_salt}"
    return hmac.new(secret.encode("utf-8"), passcode.encode("utf-8"), hashlib.sha256).digest()


def _sign_action_token(passcode: str, exp: int) -> str:
    key = _session_signing_key(passcode)
    sig = hmac.new(key, f"unlock:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def _verify_action_token(token: str, passcode: str) -> bool:
    if not token or "." not in token or not passcode:
        return False
    exp_part, _ = token.split(".", 1)
    if not exp_part.isdigit():
        return False
    exp = int(exp_part)
    if exp <= int(time.time()):
        return False
    expected = _sign_action_token(passcode, exp)
    return hmac.compare_digest(token, expected)


def has_valid_action_session(request: Request) -> bool:
    if not _is_pin_gate_enabled():
        return True
    passcode = _configured_passcode()
    if not passcode:
        return False
    header_pin = (request.headers.get("X-Kotak-Pin") or "").strip()
    if header_pin and hmac.compare_digest(header_pin, passcode):
        return True
    cookie_token = (request.cookies.get(ACTION_SESSION_COOKIE) or "").strip()
    if cookie_token and _verify_action_token(cookie_token, passcode):
        return True
    return False


def require_email_pin(request: Request) -> None:
    """Fails closed unless TEAM_ACCESS_PASSCODE is configured and unlocked."""
    if not _is_pin_gate_enabled():
        raise HTTPException(
            status_code=503,
            detail="TEAM_ACCESS_PASSCODE must be configured on the server before live email dispatch is permitted.",
        )
    if not has_valid_action_session(request):
        raise HTTPException(
            status_code=401,
            detail="Kotak GBD Team Passcode required to send live outbound email briefings.",
        )


def resolve_mode(request: Request) -> str:
    """Resolves per-request data mode so one tab's Demo preview never mutates live state."""
    header_mode = (request.headers.get("X-Kotak-Data-Mode") or "").strip().lower()
    if header_mode == "demo":
        return "demo"
    if header_mode in ("production", "live"):
        return "production"
    env_mode = os.getenv("APP_MODE", "production").strip().lower()
    return "demo" if env_mode == "demo" else "production"


@contextmanager
def open_session(mode: str) -> Iterator[Any]:
    engine = init_db(mode=mode)
    session = get_session(engine, mode=mode)
    try:
        yield session
    finally:
        try:
            session.close()
        except Exception:
            pass
        if hasattr(session, "remove"):
            try:
                session.remove()
            except Exception:
                pass


def _client_ip(request: Request) -> str:
    if os.getenv("VERCEL"):
        vff = (request.headers.get("x-vercel-forwarded-for") or "").split(",")[-1].strip()
        if vff:
            return vff
    if os.getenv("K_SERVICE"):
        xff_parts = [p.strip() for p in (request.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        if len(xff_parts) >= 2:
            return xff_parts[-2]
        if len(xff_parts) == 1:
            return xff_parts[0]
    return request.client.host if request.client else "unknown"


def _enforce_rate_limit(request: Request, bucket: str, max_calls: int, window_sec: float) -> None:
    now = time.monotonic()
    key = (bucket, _client_ip(request))
    with _CACHE_LOCK:
        if len(_RATE_BUCKETS) > 2048:
            stale_cutoff = now - 600.0
            for k in [k for k, dq in _RATE_BUCKETS.items() if not dq or dq[-1] <= stale_cutoff]:
                _RATE_BUCKETS.pop(k, None)
        q = _RATE_BUCKETS.setdefault(key, deque())
        cutoff = now - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= max_calls:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded ({max_calls} requests per {int(window_sec)}s). Please wait a moment and retry.",
            )
        q.append(now)


def _cached_read(cache_name: str, mode: str, builder: Callable[[], Any]) -> Any:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return builder()
    key = (cache_name, mode)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _READ_CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    val = builder()
    with _CACHE_LOCK:
        _READ_CACHE[key] = (time.monotonic() + _READ_CACHE_TTL_SEC, val)
    return val


def _invalidate_read_cache(mode: Optional[str] = None) -> None:
    with _CACHE_LOCK:
        if mode is None:
            _READ_CACHE.clear()
        else:
            for k in [k for k in _READ_CACHE if k[1] == mode]:
                _READ_CACHE.pop(k, None)


def _confidence_pct(gr: GRDocument) -> float:
    val = float(getattr(gr, "ai_confidence", 0.0) or 0.0)
    return val if val > 1.0 else val * 100.0


def _serialize_run(run: Optional[DailyRun]) -> Optional[dict[str, Any]]:
    if not run:
        return None
    return {
        "id": run.id,
        "status": run.status or "Unknown",
        "run_date": run.run_date.isoformat() if run.run_date else None,
        "start_time": run.start_time.isoformat() if run.start_time else None,
        "end_time": run.end_time.isoformat() if run.end_time else None,
        "ingestion_tier": getattr(run, "ingestion_tier", None),
        "grs_fetched": int(run.grs_fetched or 0),
        "grs_processed": int(run.grs_processed or 0),
        "red_alerts_count": int(run.red_alerts_count or 0),
        "orange_alerts_count": int(run.orange_alerts_count or 0),
        "total_fund_tracked_cr": round(float(run.total_fund_tracked_cr or 0.0), 2),
        "pune_fund_tracked_cr": round(float(run.pune_fund_tracked_cr or 0.0), 2),
        "email_dispatched": bool(run.email_dispatched),
        "error_detail": getattr(run, "error_detail", None),
    }


def _serialize_gr(
    gr: GRDocument,
    dept_map: dict[int, Department],
    events_by_gr: dict[int, list[FinancialEvent]],
) -> dict[str, Any]:
    dept = dept_map.get(gr.department_id)
    events = events_by_gr.get(gr.id, [])
    rel_val, outlay_val, _, _ = compute_gr_financials(gr, events)
    release_cr = round(rel_val, 2)
    outlay_cr = round(outlay_val, 2)
    return {
        "id": gr.id,
        "gr_code": getattr(gr, "gr_code", None) or gr.gr_number,
        "gr_number": gr.gr_number,
        "gr_date": gr.gr_date.isoformat() if hasattr(gr.gr_date, "isoformat") else str(gr.gr_date or ""),
        "department_code": dept.code if dept else "GEN",
        "department_name": dept.name_en if dept else "Government of Maharashtra",
        "subject_en": gr.subject_en or "",
        "subject_mr": gr.subject_mr or "",
        "raw_text_en": gr.raw_text_en or "",
        "raw_text_mr": gr.raw_text_mr or "",
        "total_amount_cr": release_cr,
        "total_scheme_outlay_crores": outlay_cr,
        "current_sanctioned_release_crores": release_cr,
        "document_type": getattr(gr, "document_type", None) or "Fresh Sanction",
        "primary_event_type": gr.primary_event_type or "allocation",
        "is_new_scheme": bool(gr.is_new_scheme),
        "scheme_name": gr.scheme_name or "",
        "fund_flow_score": int(gr.fund_flow_score or 0),
        "banking_opportunity_score": int(gr.banking_opportunity_score or 0),
        "pune_relevance_score": int(gr.pune_relevance_score or 0),
        "ai_confidence": round(float(gr.ai_confidence or 0.0), 2),
        "verification_confidence": getattr(gr, "verification_confidence", None) or "High",
        "verbatim_financial_proof": getattr(gr, "verbatim_financial_proof", None) or "",
        "proof_page_number": getattr(gr, "proof_page_number", None),
        "kotak_gbd_product": getattr(gr, "kotak_gbd_product", None) or "",
        "pune_region_match": parse_json_list_field(getattr(gr, "pune_region_match", None)),
        "reasoning_fact": gr.reasoning_fact or "",
        "reasoning_inference": gr.reasoning_inference or "",
        "reasoning_prediction": gr.reasoning_prediction or "",
        "source_url": gr.source_url or "",
        "financial_events": [
            {
                "amount_cr": round(float(ev.amount_cr or 0.0), 2),
                "type": ev.event_type or "allocation",
                "agency": ev.agency_name or "",
                "pune_component_cr": round(float(ev.pune_component_cr or 0.0), 2),
            }
            for ev in events
        ],
    }


def _serialize_alert(alert: Alert, gr_map: dict[int, GRDocument]) -> dict[str, Any]:
    gr = gr_map.get(alert.gr_document_id) if alert.gr_document_id else None
    product = (
        alert.recommended_banking_product
        or (getattr(gr, "kotak_gbd_product", None) if gr else None)
        or "SNA / Project Escrow"
    )
    return {
        "id": alert.id,
        "gr_id": alert.gr_document_id or 0,
        "gr_code": (getattr(gr, "gr_code", None) or gr.gr_number) if gr else "",
        "gr_number": gr.gr_number if gr else "",
        "level": alert.level or "YELLOW",
        "title": alert.title or "",
        "summary": alert.summary or "",
        "action_required": alert.action_required or "",
        "recommended_banking_product": product,
        "amount_cr": round(float(alert.amount_cr or 0.0), 2),
        "pune_score": int(alert.pune_score or 0),
        "banking_opportunity_score": int(alert.banking_opportunity_score or 0),
        "is_pune_lead": bool(alert.is_pune_lead),
        "status": alert.status or "New",
        "assigned_to_rm": alert.assigned_to_rm
        or ("Rahul Deshmukh (Zonal Head Pune)" if alert.is_pune_lead else "Amitabh Sen (Head GBD Mumbai)"),
        "triggered_at": (
            alert.triggered_at.isoformat()
            if alert.triggered_at
            else datetime.datetime.now(datetime.timezone.utc).isoformat()
        ),
    }


def _validate_external_pdf_url(pdf_url: str) -> str:
    try:
        return validate_public_pdf_url(pdf_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _runtime_region() -> str:
    if os.getenv("K_SERVICE"):
        return os.getenv("CLOUD_RUN_REGION", "asia-south1")
    return os.getenv("VERCEL_REGION", "local")


@app.get("/api/health")
def get_health(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)
    return {
        "ok": True,
        "mode": mode,
        "region": _runtime_region(),
        "storage": get_storage_backend_name(mode),
        "default_mode": os.getenv("APP_MODE", "production"),
        "gemini_model": GRExtractor.configured_model_name(str(ROOT_DIR / "config.yaml")),
        "ai_backend": GRExtractor.configured_auth_backend(),
        "gcp_project": os.getenv("GOOGLE_CLOUD_PROJECT", ""),
        "pin_required": _is_pin_gate_enabled(),
        "unlocked": has_valid_action_session(request),
    }


@app.get("/api/auth/session")
def get_auth_session(request: Request) -> dict[str, Any]:
    return {
        "pin_required": _is_pin_gate_enabled(),
        "unlocked": has_valid_action_session(request),
    }


async def _handle_unlock(payload: PasscodePayload, request: Request, response: Response) -> dict[str, Any]:
    _enforce_rate_limit(request, "auth_unlock", max_calls=5, window_sec=300.0)
    if not _is_pin_gate_enabled():
        return {"unlocked": True, "pin_required": False}
    passcode = _configured_passcode()
    if not passcode:
        raise HTTPException(status_code=503, detail="TEAM_ACCESS_PASSCODE is not configured on this server.")
    candidate = (payload.passcode or "").strip()
    if not candidate or not hmac.compare_digest(candidate, passcode):
        await asyncio.sleep(0.25)
        raise HTTPException(status_code=401, detail="Incorrect Kotak GBD Team Passcode.")
    exp = int(time.time()) + ACTION_SESSION_TTL_SECONDS
    token = _sign_action_token(passcode, exp)
    is_secure = bool(os.getenv("VERCEL") or os.getenv("K_SERVICE")) or request.url.scheme == "https"
    response.set_cookie(
        key=ACTION_SESSION_COOKIE,
        value=token,
        max_age=ACTION_SESSION_TTL_SECONDS,
        httponly=True,
        secure=is_secure,
        samesite="lax",
        path="/",
    )
    return {"unlocked": True, "pin_required": True}


@app.post("/api/auth/unlock")
async def unlock_actions(payload: PasscodePayload, request: Request, response: Response) -> dict[str, Any]:
    return await _handle_unlock(payload, request, response)


@app.post("/api/auth/login")
async def login_actions_alias(payload: PasscodePayload, request: Request, response: Response) -> dict[str, Any]:
    return await _handle_unlock(payload, request, response)


@app.post("/api/auth/logout")
def logout_actions(response: Response) -> dict[str, Any]:
    response.delete_cookie(key=ACTION_SESSION_COOKIE, path="/")
    return {"unlocked": not _is_pin_gate_enabled(), "pin_required": _is_pin_gate_enabled()}


@app.get("/api/intelligence/summary")
def get_summary(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)

    def _load_base() -> dict[str, Any]:
        with open_session(mode) as session:
            dept_map = {d.id: d for d in session.query(Department).all()}
            grs = (
                session.query(GRDocument)
                .options(defer(GRDocument.raw_text_en), defer(GRDocument.raw_text_mr))
                .all()
            )
            events_by_gr: dict[int, list[FinancialEvent]] = {}
            for ev in session.query(FinancialEvent).all():
                events_by_gr.setdefault(ev.gr_document_id, []).append(ev)

            alerts = session.query(Alert).all()
            officer_map = {o.id: o for o in session.query(Officer).all()}
            all_movements = session.query(OfficerMovement).all()
            if mode == "production":
                officers_count = sum(
                    1
                    for m in all_movements
                    if is_actionable_senior_officer(
                        (officer_map.get(m.officer_id).cadre if m.officer_id in officer_map else "IAS"),
                        m.new_designation,
                        transfer_date=m.transfer_date,
                    )
                )
            else:
                officers_count = len(all_movements)
            schemes_count = session.query(Scheme).count()
            last_run = session.query(DailyRun).order_by(DailyRun.id.desc()).first()

            fin_rows = [compute_gr_financials(g, events_by_gr.get(g.id)) for g in grs]
            total_funds_cr = round(sum(r[0] for r in fin_rows), 2)
            total_outlay_cr = round(sum(r[1] for r in fin_rows), 2)
            pune_pipeline_cr = round(sum(r[3] for r in fin_rows), 2)
            red_count = sum(1 for a in alerts if a.level == "RED")
            orange_count = sum(1 for a in alerts if a.level == "ORANGE")
            avg_conf = int(round(sum(_confidence_pct(g) for g in grs) / len(grs))) if grs else 0

            dept_totals: dict[int, dict[str, Any]] = {}
            for g, (rel, _, _, pune_rel) in zip(grs, fin_rows):
                dept = dept_map.get(g.department_id)
                code = dept.code if dept else "GEN"
                label = f"{dept.name_en} ({code})" if dept else "General Administration (GEN)"
                bucket = dept_totals.setdefault(
                    g.department_id,
                    {"name": label, "code": code, "amount": 0.0, "pune": 0.0},
                )
                bucket["amount"] += rel
                bucket["pune"] += pune_rel

            department_breakdown = [
                {
                    "name": item["name"],
                    "code": item["code"],
                    "amount": round(item["amount"], 2),
                    "pune": round(item["pune"], 2),
                }
                for item in sorted(dept_totals.values(), key=lambda x: x["amount"], reverse=True)
            ]

            last_updated = (
                (last_run.end_time or last_run.start_time).isoformat()
                if last_run and (last_run.end_time or last_run.start_time)
                else datetime.datetime.now(datetime.timezone.utc).isoformat()
            )

            return {
                "mode": mode,
                "storage_backend": get_storage_backend_name(mode),
                "total_grs_count": len(grs),
                "total_funds_cr": total_funds_cr,
                "total_outlay_cr": total_outlay_cr,
                "pune_pipeline_cr": pune_pipeline_cr,
                "red_alerts_count": red_count,
                "orange_alerts_count": orange_count,
                "officers_tracked_count": officers_count,
                "schemes_count": schemes_count,
                "avg_confidence_pct": avg_conf,
                "gemini_model": GRExtractor.configured_model_name(str(ROOT_DIR / "config.yaml")),
                "ai_backend": GRExtractor.configured_auth_backend(),
                "last_updated": last_updated,
                "last_run": _serialize_run(last_run),
                "department_breakdown": department_breakdown,
            }

    base = dict(_cached_read("summary", mode, _load_base))
    base["pin_required"] = _is_pin_gate_enabled()
    base["unlocked"] = has_valid_action_session(request)
    return base


@app.get("/api/intelligence/alerts")
def get_alerts(request: Request) -> list[dict[str, Any]]:
    mode = resolve_mode(request)

    def _load() -> list[dict[str, Any]]:
        with open_session(mode) as session:
            gr_map = {
                g.id: g
                for g in session.query(GRDocument)
                .options(defer(GRDocument.raw_text_en), defer(GRDocument.raw_text_mr))
                .all()
            }
            alerts = session.query(Alert).all()
            alerts.sort(
                key=lambda a: (
                    _SEVERITY_RANK.get(a.level or "", 9),
                    -(float(a.amount_cr or 0.0)),
                    -(a.id or 0),
                )
            )
            return [_serialize_alert(a, gr_map) for a in alerts]

    return _cached_read("alerts", mode, _load)


@app.patch("/api/intelligence/alerts/{alert_id}")
def update_alert(
    alert_id: int,
    payload: AlertUpdatePayload,
    request: Request,
) -> dict[str, Any]:
    mode = resolve_mode(request)
    if mode == "production":
        if not _is_pin_gate_enabled():
            raise HTTPException(
                status_code=503,
                detail="TEAM_ACCESS_PASSCODE must be configured on the server to modify Live Production alerts.",
            )
        if not has_valid_action_session(request):
            raise HTTPException(
                status_code=401,
                detail="Kotak GBD Team Passcode required to update Live Production alerts.",
            )

    cleaned_rm: Optional[str] = None
    if payload.assigned_to_rm is not None:
        cleaned_rm = payload.assigned_to_rm.strip()[:80]
        if mode == "production" and cleaned_rm not in _ALLOWED_PUBLIC_RMS:
            raise HTTPException(status_code=400, detail="Selected RM is not in the authorized GBD roster.")

    cleaned_status: Optional[str] = None
    if payload.status is not None:
        cleaned_status = payload.status.strip()
        if cleaned_status not in _ALLOWED_ALERT_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid alert status value.")

    with open_session(mode) as session:
        alert = session.query(Alert).filter(Alert.id == alert_id).first()
        if not alert:
            raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")
        if cleaned_rm is not None:
            alert.assigned_to_rm = cleaned_rm
            if cleaned_status is None and (alert.status or "New") == "New" and cleaned_rm:
                alert.status = "Assigned"
        if cleaned_status is not None:
            alert.status = cleaned_status
        session.commit()
        session.refresh(alert)
        gr_map: dict[int, GRDocument] = {}
        if alert.gr_document_id:
            gr = session.query(GRDocument).filter(GRDocument.id == alert.gr_document_id).first()
            if gr:
                gr_map[gr.id] = gr
        _invalidate_read_cache(mode)
        return _serialize_alert(alert, gr_map)


@app.get("/api/intelligence/grs")
def get_grs(
    request: Request,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[dict[str, Any]]:
    mode = resolve_mode(request)

    def _load() -> list[dict[str, Any]]:
        with open_session(mode) as session:
            dept_map = {d.id: d for d in session.query(Department).all()}
            events_by_gr: dict[int, list[FinancialEvent]] = {}
            for ev in session.query(FinancialEvent).all():
                events_by_gr.setdefault(ev.gr_document_id, []).append(ev)
            grs = session.query(GRDocument).all()
            grs.sort(
                key=lambda g: (
                    g.gr_date.isoformat() if hasattr(g.gr_date, "isoformat") else str(g.gr_date or ""),
                    compute_gr_financials(g, events_by_gr.get(g.id))[0],
                    g.id or 0,
                ),
                reverse=True,
            )
            return [_serialize_gr(g, dept_map, events_by_gr) for g in grs]

    all_serialized = _cached_read("grs", mode, _load)
    return all_serialized[offset : offset + limit]


@app.get("/api/intelligence/pune")
def get_pune_watch(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)

    def _load() -> dict[str, Any]:
        with open_session(mode) as session:
            dept_map = {d.id: d for d in session.query(Department).all()}
            events_by_gr: dict[int, list[FinancialEvent]] = {}
            for ev in session.query(FinancialEvent).all():
                events_by_gr.setdefault(ev.gr_document_id, []).append(ev)
            all_grs = session.query(GRDocument).all()
            fin_by_gr = {g.id: compute_gr_financials(g, events_by_gr.get(g.id)) for g in all_grs}
            pune_gr_models = [g for g in all_grs if fin_by_gr[g.id][2]]
            pune_gr_models.sort(key=lambda g: (fin_by_gr[g.id][0], g.id or 0), reverse=True)

            canon_tag_by_code = {
                "PMC": "PMC",
                "PCMC": "PCMC",
                "PMRDA": "PMRDA",
                "MAHA_METRO_PUNE": "MahaMetro Pune",
                "SARTHI_PUNE": "SARTHI Pune",
                "PUNE_ZP": "ZP Pune",
                "PUNE_SMART_CITY": "Pune Smart City",
                "MIDC_HINJAWADI": "MIDC Hinjawadi",
                "MIDC_CHAKAN": "MIDC Chakan",
                "MIDC_RANJANGAON": "MIDC Ranjangaon",
                "MIDC_TALEGAON": "MIDC Talegaon",
            }
            agencies = session.query(ImplementingAgency).filter(ImplementingAgency.is_pune_region.is_(True)).all()
            target_agencies: list[dict[str, Any]] = []
            for ag in agencies:
                code = (ag.code or "").upper()
                canon_tag = canon_tag_by_code.get(code, "")
                aliases, product_focus, contact_role = _PUNE_AGENCY_META.get(
                    code,
                    ((ag.name.lower(),), "Single Nodal Account (SNA) & Institutional Escrow", f"Head of Office, {ag.name}"),
                )
                matched_cr = 0.0
                matched_count = 0
                for g in all_grs:
                    ev_hits = [
                        ev
                        for ev in events_by_gr.get(g.id, [])
                        if any(tok in (ev.agency_name or "").lower() for tok in aliases)
                    ]
                    if ev_hits:
                        matched_count += 1
                        matched_cr += sum(
                            float(ev.pune_component_cr if (ev.pune_component_cr and ev.pune_component_cr > 0) else ev.amount_cr or 0.0)
                            for ev in ev_hits
                        )
                        continue
                    tags = parse_json_list_field(getattr(g, "pune_region_match", None))
                    if canon_tag and canon_tag in tags:
                        matched_count += 1
                        matched_cr += fin_by_gr[g.id][0]
                    elif not code.startswith("MIDC_"):
                        subj_blob = f"{g.subject_en or ''} {g.subject_mr or ''}".lower()
                        if any(tok in subj_blob for tok in aliases):
                            matched_count += 1
                            matched_cr += fin_by_gr[g.id][0]

                if all_grs and matched_cr == 0.0 and float(ag.total_fund_flow_cr or 0.0) > 0.0 and not code.startswith("MIDC_"):
                    matched_cr = float(ag.total_fund_flow_cr or 0.0)

                matched_cr = round(matched_cr, 2)
                rating = ag.kotak_opportunity_rating or "High"
                priority = "CRITICAL" if matched_cr >= 100.0 else rating.upper()
                target_agencies.append(
                    {
                        "id": ag.id,
                        "code": code,
                        "name": ag.name,
                        "type": ag.agency_type or "Government Body",
                        "agency_type": ag.agency_type or "Government Body",
                        "district": ag.district or "Pune",
                        "rating": rating,
                        "kotak_opportunity_rating": rating,
                        "priority": priority,
                        "lead_amount_cr": matched_cr,
                        "total_fund_flow_cr": matched_cr,
                        "matched_grs_count": matched_count,
                        "current_banking_partner": ag.current_banking_partner or "",
                        "focus": product_focus,
                        "product_target": product_focus,
                        "contact_target": contact_role,
                    }
                )

            target_agencies.sort(key=lambda item: (-item["lead_amount_cr"], item["id"] or 0))
            total_pune_cr = round(sum(fin_by_gr[g.id][3] for g in pune_gr_models), 2)

            return {
                "mode": mode,
                "pune_grs": [_serialize_gr(g, dept_map, events_by_gr) for g in pune_gr_models],
                "target_agencies": target_agencies,
                "total_pune_cr": total_pune_cr,
            }

    return _cached_read("pune", mode, _load)


@app.get("/api/intelligence/schemes")
def get_schemes(request: Request) -> list[dict[str, Any]]:
    mode = resolve_mode(request)

    def _load() -> list[dict[str, Any]]:
        with open_session(mode) as session:
            dept_map = {d.id: d for d in session.query(Department).all()}
            allocs_by_scheme: dict[int, list[SchemeAllocation]] = {}
            for alloc in session.query(SchemeAllocation).order_by(SchemeAllocation.id.desc()).all():
                allocs_by_scheme.setdefault(alloc.scheme_id, []).append(alloc)
            schemes = session.query(Scheme).order_by(Scheme.total_allocation_cr.desc(), Scheme.id.desc()).all()
            return [
                {
                    "id": s.id,
                    "name": s.name_en,
                    "name_mr": s.name_mr or "",
                    "department": dept_map[s.department_id].name_en if s.department_id in dept_map else "Government of Maharashtra",
                    "is_new": bool(s.is_new),
                    "launch_date": s.launch_date.isoformat() if s.launch_date else "",
                    "total_allocation_cr": round(float(s.total_allocation_cr or 0.0), 2),
                    "released_cr": round(float(s.current_fy_released_cr or 0.0), 2),
                    "coverage": s.coverage_scope or "Statewide",
                    "status": s.status or "Active",
                    "history": [
                        {
                            "fy": a.financial_year or "",
                            "type": a.allocation_type or "Regular",
                            "allocated_cr": round(float(a.allocation_amount_cr or 0.0), 2),
                            "released_cr": round(float(a.release_amount_cr or 0.0), 2),
                            "districts": a.districts_covered or "Statewide",
                        }
                        for a in allocs_by_scheme.get(s.id, [])
                    ],
                }
                for s in schemes
            ]

    return _cached_read("schemes", mode, _load)


@app.get("/api/intelligence/officers")
def get_officers(request: Request) -> list[dict[str, Any]]:
    mode = resolve_mode(request)

    def _load() -> list[dict[str, Any]]:
        with open_session(mode) as session:
            officer_map = {o.id: o for o in session.query(Officer).all()}
            raw_movements = (
                session.query(OfficerMovement)
                .order_by(OfficerMovement.transfer_date.desc(), OfficerMovement.officer_priority_score.desc(), OfficerMovement.id.desc())
                .all()
            )
            movements = (
                [
                    m
                    for m in raw_movements
                    if is_actionable_senior_officer(
                        (officer_map[m.officer_id].cadre if m.officer_id in officer_map else "IAS"),
                        m.new_designation,
                        transfer_date=m.transfer_date,
                    )
                ]
                if mode == "production"
                else raw_movements
            )
            return [
                {
                    "id": m.id,
                    "officer_id": o.id if o else m.officer_id,
                    "name": o.name if o else "Senior IAS Officer",
                    "cadre": (o.cadre if o else None) or "IAS",
                    "batch_year": int(o.batch_year) if (o and o.batch_year) else 0,
                    "current_designation": m.new_designation or (o.current_designation if o else "") or "",
                    "current_department": m.new_department or "",
                    "current_location": m.new_location or (o.current_posting_location if o else "") or "",
                    "previous_designation": m.old_designation or "Previous Posting",
                    "previous_department": m.old_department or "State Administration",
                    "transfer_date": m.transfer_date.isoformat() if m.transfer_date else "",
                    "is_pune_connection": bool(m.is_pune_relevant or (o.pune_connection_flag if o else False)),
                    "priority_score": int(m.officer_priority_score or (o.priority_score if o else 50) or 50),
                    "influence_score": int((o.influence_score if o else 50) or 50),
                    "assigned_rm": (o.kotak_rm_assigned if o else None) or "Kotak GBD Relationship Desk",
                    "action_recommended": m.action_recommended or "Schedule introductory meeting for signatory transition.",
                    "source_url": getattr(m, "source_url", None) or "",
                    "source_type": getattr(m, "source_type", None) or "GAD_GR",
                }
                for m in movements
                for o in (officer_map.get(m.officer_id),)
            ]

    return _cached_read("officers", mode, _load)


@app.post("/api/intelligence/ai-analyze-custom")
async def ai_analyze_custom(request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, "ai_analyze", max_calls=12, window_sec=60.0)
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_PDF_BYTES + 1024 * 1024:
        raise HTTPException(status_code=413, detail="Upload exceeds maximum 20 MB PDF limit.")

    content_type = (request.headers.get("content-type") or "").lower()
    gr_text = ""
    pdf_url = ""
    gr_number = ""
    department = ""
    pdf_bytes: Optional[bytes] = None

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        gr_text = str(form.get("gr_text") or "").strip()
        pdf_url = str(form.get("pdf_url") or "").strip()
        gr_number = str(form.get("gr_number") or "").strip()
        department = str(form.get("department") or "").strip()
        upload = form.get("file") or form.get("pdf")
        if upload is not None and hasattr(upload, "read"):
            raw = await upload.read(MAX_PDF_BYTES + 1)
            if len(raw) > MAX_PDF_BYTES:
                raise HTTPException(status_code=413, detail="PDF file exceeds 20 MB maximum upload limit.")
            if raw:
                if not raw.startswith(b"%PDF"):
                    raise HTTPException(
                        status_code=400,
                        detail="Uploaded file is not a valid PDF document (%PDF header missing).",
                    )
                pdf_bytes = raw
                if not gr_number and getattr(upload, "filename", None):
                    gr_number = Path(str(upload.filename)).stem[:80]
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object.")
        gr_text = str(body.get("gr_text") or "").strip()
        pdf_url = str(body.get("pdf_url") or "").strip()
        gr_number = str(body.get("gr_number") or "").strip()
        department = str(body.get("department") or "").strip()

    if not pdf_bytes and not pdf_url and not gr_text:
        raise HTTPException(status_code=400, detail="Provide gr_text, pdf_url, or a PDF file upload.")

    gr_record: dict[str, Any] = {
        "gr_number": gr_number or "GR-LIVE-WORKBENCH",
        "gr_date": datetime.date.today().isoformat(),
        "department_name": department or "Government of Maharashtra",
        "subject_en": gr_text[:240] if gr_text else (gr_number or "Uploaded Government Resolution PDF"),
        "raw_text_en": gr_text,
        "raw_text_mr": gr_text,
        "source_url": pdf_url,
    }

    extractor = GRExtractor()
    try:
        if pdf_bytes:
            gr_record["pdf_bytes"] = pdf_bytes
            result = extractor.extract(gr_record, pdf_bytes=pdf_bytes)
        elif pdf_url:
            _validate_external_pdf_url(pdf_url)
            result = extractor.extract_from_pdf_url(pdf_url, metadata=gr_record)
        else:
            result = extractor.extract(gr_record)
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        if "20" in msg and "mb" in msg.lower():
            raise HTTPException(status_code=413, detail=msg) from exc
        raise HTTPException(status_code=400, detail=msg) from exc
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch PDF URL: {exc}") from exc

    result.setdefault("gr_number", gr_record["gr_number"])
    result.setdefault("department", gr_record["department_name"])
    result.setdefault("document_type", "Fresh Sanction")
    result.setdefault("total_scheme_outlay_crores", 0.0)
    result.setdefault("current_sanctioned_release_crores", 0.0)
    result.setdefault("verbatim_financial_proof", "")
    result.setdefault("proof_page_number", None)
    result.setdefault("verification_confidence", "Verify_PDF")
    result.setdefault("kotak_gbd_product", "Single Nodal Account")
    result.setdefault("pune_region_match", [])
    return result


def _build_email_generator(mode: str) -> IntelligenceEmailGenerator:
    return IntelligenceEmailGenerator(mode=mode)


def _close_component_session(obj: Any) -> None:
    sess = getattr(obj, "session", None)
    if sess is not None:
        try:
            sess.close()
        except Exception:
            pass
        if hasattr(sess, "remove"):
            try:
                sess.remove()
            except Exception:
                pass


@app.get("/api/intelligence/email-preview")
def get_email_preview(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)
    mask = not has_valid_action_session(request)
    gen = _build_email_generator(mode)
    try:
        briefing = gen.generate_daily_briefing(include_already_emailed=True, mask_recipient=mask)
    finally:
        _close_component_session(gen)

    metrics = briefing.get("metrics") or {}
    default_recipient = "Configured GBD Distribution List" if mask else os.getenv("ALERT_RECIPIENT_EMAILS", "gbd-alerts@example.com")
    return {
        "mode": mode,
        "subject": briefing.get("subject", ""),
        "html": briefing.get("html", ""),
        "text": briefing.get("text", ""),
        "recipient": briefing.get("recipient") or metrics.get("recipient") or default_recipient,
        "schedule": briefing.get("schedule") or "08:00 AM IST Daily Automated Run (02:30 UTC)",
        "metrics": metrics,
    }


@app.post("/api/intelligence/email-dispatch")
async def dispatch_email(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)
    if mode == "demo":
        raise HTTPException(
            status_code=400,
            detail="Cannot dispatch Demo Sandbox showcase records to live Kotak email recipients. Switch off Preview Demo Dataset first.",
        )
    require_email_pin(request)

    gen = _build_email_generator("production")
    try:
        preview = gen.generate_daily_briefing(include_already_emailed=True)
        dispatch_res = gen.send_email(only_unemailed=False)
    finally:
        _close_component_session(gen)

    subject = preview.get("subject", "")
    if isinstance(dispatch_res, dict):
        return {
            "sent": bool(dispatch_res.get("sent", False)),
            "transport": str(dispatch_res.get("transport", "unknown")),
            "message": str(dispatch_res.get("message", "")),
            "subject": str(dispatch_res.get("subject") or subject),
        }

    sent = bool(dispatch_res)
    transport = "resend" if os.getenv("RESEND_API_KEY") else ("smtp" if os.getenv("SMTP_HOST") else "preview_file")
    message = (
        "Briefing dispatched to configured Kotak GBD recipients."
        if sent
        else "Saved preview locally (configure RESEND_API_KEY or SMTP_HOST to send live emails)."
    )
    return {
        "sent": sent,
        "transport": transport,
        "message": message,
        "subject": subject,
    }


def _latest_production_run() -> Optional[dict[str, Any]]:
    with open_session("production") as session:
        run = session.query(DailyRun).order_by(DailyRun.id.desc()).first()
        return _serialize_run(run)


def _execute_sync(request: Request) -> dict[str, Any]:
    mode = resolve_mode(request)
    if mode == "demo":
        return {
            "status": "DemoMode",
            "message": "Switch off Preview Demo Dataset to run live Maharashtra ingestion.",
        }

    if not has_valid_action_session(request):
        _enforce_rate_limit(request, "sync_now", max_calls=2, window_sec=300.0)

    on_vercel = bool(os.getenv("VERCEL"))
    gh_token = (
        os.getenv("GITHUB_WORKFLOW_TOKEN", "").strip()
        or (os.getenv("GITHUB_TOKEN", "").strip() if on_vercel else "")
    )
    gh_repo = os.getenv("GITHUB_REPOSITORY", "").strip()

    if gh_token and gh_repo and (on_vercel or bool(os.getenv("GITHUB_WORKFLOW_TOKEN"))):
        workflow_ref = os.getenv("GITHUB_WORKFLOW_REF", "main").strip() or "main"
        dispatch_url = f"https://api.github.com/repos/{gh_repo}/actions/workflows/daily_run.yml/dispatches"
        try:
            resp = requests.post(
                dispatch_url,
                headers={
                    "Authorization": f"Bearer {gh_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                json={"ref": workflow_ref},
                timeout=15,
            )
            if resp.status_code in (200, 201, 204):
                return {
                    "status": "Dispatched",
                    "worker": "github_actions",
                    "repository": gh_repo,
                    "workflow": "daily_run.yml",
                    "message": f"Dispatched GitHub Actions ingestion worker ({gh_repo} @ {workflow_ref}).",
                    "last_run": _latest_production_run(),
                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                }
            return {
                "status": "Failed",
                "worker": "github_actions",
                "message": f"GitHub Actions dispatch returned HTTP {resp.status_code}.",
                "error_detail": resp.text[:300],
                "last_run": _latest_production_run(),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
        except requests.RequestException as exc:
            return {
                "status": "Failed",
                "worker": "github_actions",
                "message": "Could not reach GitHub Actions API.",
                "error_detail": str(exc),
                "last_run": _latest_production_run(),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }

    if not _SYNC_LOCK.acquire(blocking=False):
        return {
            "status": "Running",
            "worker": "direct_pipeline",
            "message": "Live Maharashtra GR ingestion pipeline is already running.",
            "last_run": _latest_production_run(),
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    try:
        config_path = str(ROOT_DIR / "config.yaml")
        processor = GRProcessor(config_path=config_path, mode="production")
        try:
            result = processor.run_daily_pipeline(max_items=5, allow_playwright=not on_vercel)
        finally:
            _close_component_session(processor)

        _invalidate_read_cache("production")
        payload = dict(result) if isinstance(result, dict) else {"status": "Completed"}
        payload.setdefault("worker", "direct_pipeline")
        payload["last_run"] = _latest_production_run()
        payload.setdefault("timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat())
        return payload
    finally:
        _SYNC_LOCK.release()


@app.post("/api/send-email")
async def send_email_alias(request: Request) -> dict[str, Any]:
    return await dispatch_email(request)


@app.post("/api/sync-now")
def sync_now(request: Request) -> dict[str, Any]:
    return _execute_sync(request)


@app.post("/api/pipeline/run")
def pipeline_run_alias(request: Request) -> dict[str, Any]:
    return _execute_sync(request)


DIST_DIR = ROOT_DIR / "dist"
if not os.getenv("VERCEL"):
    if (DIST_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        dist_resolved = DIST_DIR.resolve()
        if full_path:
            candidate = (DIST_DIR / full_path).resolve()
            if str(candidate).startswith(str(dist_resolved) + os.sep) and candidate.is_file():
                return FileResponse(str(candidate))
        index_html = DIST_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(str(index_html))
        return JSONResponse(
            {"ok": True, "message": "Frontend bundle not built yet. Run `npm run build` to populate dist/."}
        )

from __future__ import annotations

"""
email_generator.py
================================================================================
Daily Intelligence Email Briefing & Alert Dispatcher for Kotak Mahindra Bank GBD.
- Fixes `Alert.gr_document_id` foreign-key resolution (pre-loading all referenced
  `GRDocument` rows into `gr_map`).
- Enforces strict morning-cron deduplication (`Alert.emailed_at IS NULL` +
  `not is_gr_emailed_in_ledger(gr.gr_code)`) while supporting full UI preview
  (`include_already_emailed=True`).
- Transport waterfall:
  1. Resend HTTPS API (`POST https://api.resend.com/emails`) — corporate firewall friendly
  2. Corporate SMTP (`SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD`)
  3. Honest local `briefing_preview.html` fallback (`sent=False, transport="preview_file"`)
- Includes `send_connectivity_alert(...)`, `send_dead_man_alert(...)`, and CLI
  `python email_generator.py --dead-man-alert "reason"`.
================================================================================
"""

import argparse
import datetime
import html as html_lib
import json
import logging
import os
import re
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Union

import requests
from dotenv import load_dotenv

from ai_extractor import GRExtractor
from database import (
    Alert,
    DailyRun,
    Department,
    FinancialEvent,
    GRDocument,
    Officer,
    OfficerMovement,
    compute_gr_financials,
    filter_actionable_movements,
    get_session,
    init_db,
    is_gr_emailed_in_ledger,
    ist_today,
    record_ledger_run,
)

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("email_generator")

RESEND_API_URL = "https://api.resend.com/emails"
DEFAULT_RECIPIENT = "gbd-alerts@example.com"
SEVERITY_RANK = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "GREEN": 3}


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _safe_http_url(raw_url: Optional[str], fallback_gr_code: str = "") -> str:
    cleaned = (raw_url or "").strip()
    if cleaned.startswith(("https://", "http://")):
        return cleaned
    code = (fallback_gr_code or "").strip()
    if re.fullmatch(r"\d{14,22}", code):
        return f"https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/{code}.pdf"
    return "https://gr.maharashtra.gov.in/1145/Government-Resolutions"


class IntelligenceEmailGenerator:
    """Generates and dispatches Kotak GBD daily government banking briefings and health alerts."""

    def __init__(self, mode: str = "production", ledger_path: str = "data/run_ledger.json"):
        self.mode = (mode or os.getenv("APP_MODE", "production")).strip().lower()
        self.ledger_path = ledger_path
        self.engine = None
        self.session = None
        try:
            self.engine = init_db(mode=self.mode)
            self.session = get_session(self.engine, mode=self.mode)
        except Exception as exc:
            logger.warning("Database initialization deferred/unavailable during email init: %s", exc)

    def _ensure_session(self) -> Any:
        if self.session is None:
            self.engine = init_db(mode=self.mode)
            self.session = get_session(self.engine, mode=self.mode)
        return self.session

    @staticmethod
    def _normalize_recipients(recipients: Optional[Union[List[str], str]]) -> List[str]:
        if isinstance(recipients, str):
            raw = recipients.split(",")
        elif isinstance(recipients, list):
            raw = []
            for item in recipients:
                raw.extend(str(item).split(","))
        else:
            merged_env = ",".join(
                filter(
                    None,
                    [
                        os.getenv("RECIPIENT_EMAILS", "").strip(),
                        os.getenv("ALERT_RECIPIENT_EMAILS", "").strip(),
                    ],
                )
            )
            raw = (merged_env or DEFAULT_RECIPIENT).split(",")
        cleaned = list(dict.fromkeys(e.strip() for e in raw if e and e.strip()))
        return cleaned or [DEFAULT_RECIPIENT]

    def _is_gr_already_emailed(self, gr: Optional[GRDocument]) -> bool:
        if gr is None:
            return False
        if getattr(gr, "emailed_at", None) is not None:
            return True
        gr_code = getattr(gr, "gr_code", None)
        if self.mode == "production" and gr_code and is_gr_emailed_in_ledger(str(gr_code), path=self.ledger_path):
            return True
        return False

    def generate_daily_briefing(
        self,
        target_date: Optional[datetime.date] = None,
        include_already_emailed: bool = False,
        mask_recipient: bool = False,
    ) -> Dict[str, Any]:
        """
        Compiles intelligence data and builds Kotak HTML & plain-text briefings.
        When `include_already_emailed=False` (default morning cron), strictly filters to
        un-emailed alerts and GRs not present in `run_ledger.json`.
        """
        session = self._ensure_session()
        date = target_date or ist_today()
        raw_recipients = self._normalize_recipients(None)
        if mask_recipient:
            count = len(raw_recipients)
            recipients_str = f"Configured GBD Distribution List ({count} verified recipient{'s' if count != 1 else ''})"
        else:
            recipients_str = ", ".join(raw_recipients)

        dept_map: Dict[int, Department] = {d.id: d for d in session.query(Department).all()}
        officer_map: Dict[int, Officer] = {o.id: o for o in session.query(Officer).all()}

        alert_query = session.query(Alert)
        if not include_already_emailed:
            alert_query = alert_query.filter(Alert.emailed_at.is_(None))
        candidate_alerts = alert_query.all()
        candidate_alerts.sort(
            key=lambda a: (SEVERITY_RANK.get(a.level or "", 9), -float(a.amount_cr or 0.0), -(a.id or 0))
        )

        gr_query = session.query(GRDocument)
        if not include_already_emailed:
            gr_query = gr_query.filter(GRDocument.emailed_at.is_(None))
        candidate_grs = gr_query.all()
        candidate_grs.sort(
            key=lambda g: (
                float(getattr(g, "current_sanctioned_release_crores", None) or g.total_amount_cr or 0.0),
                g.id or 0,
            ),
            reverse=True,
        )

        # Pre-load EVERY GRDocument referenced by any candidate alert so gr_map never misses
        referenced_gr_ids = {a.gr_document_id for a in candidate_alerts if a.gr_document_id is not None}
        gr_map: Dict[int, GRDocument] = {g.id: g for g in candidate_grs}
        missing_ids = referenced_gr_ids - set(gr_map.keys())
        if missing_ids:
            for g in session.query(GRDocument).filter(GRDocument.id.in_(missing_ids)).all():
                gr_map[g.id] = g

        if include_already_emailed:
            alerts = candidate_alerts[:15]
            gr_docs = candidate_grs[:15]
        else:
            alerts = [
                a
                for a in candidate_alerts
                if not self._is_gr_already_emailed(gr_map.get(a.gr_document_id) if a.gr_document_id else None)
            ][:15]
            gr_docs = [g for g in candidate_grs if not self._is_gr_already_emailed(g)][:15]

        red_alerts = [a for a in alerts if a.level == "RED"]
        orange_alerts = [a for a in alerts if a.level == "ORANGE"]

        events_by_gr: Dict[int, List[FinancialEvent]] = {}
        if gr_docs:
            gr_doc_ids = [g.id for g in gr_docs if g.id is not None]
            if gr_doc_ids:
                for ev in session.query(FinancialEvent).filter(FinancialEvent.gr_document_id.in_(gr_doc_ids)).all():
                    events_by_gr.setdefault(ev.gr_document_id, []).append(ev)

        total_cr = 0.0
        pune_cr = 0.0
        for g in gr_docs:
            rel_cr, _, _, pune_rel_cr = compute_gr_financials(g, events_by_gr.get(g.id))
            total_cr += rel_cr
            pune_cr += pune_rel_cr

        movement_query = session.query(OfficerMovement)
        if not include_already_emailed:
            movement_query = movement_query.filter(OfficerMovement.emailed_at.is_(None))
        raw_movements = (
            movement_query
            .order_by(OfficerMovement.transfer_date.desc(), OfficerMovement.officer_priority_score.desc(), OfficerMovement.id.desc())
            .all()
        )
        movements = filter_actionable_movements(raw_movements, officer_map, mode=self.mode)
        if include_already_emailed:
            movements = movements[:40]

        distinct_dates = {
            g.gr_date.isoformat() if hasattr(g.gr_date, "isoformat") else str(g.gr_date)
            for g in gr_docs
            if getattr(g, "gr_date", None)
        }
        is_rolling_digest = bool(include_already_emailed and len(distinct_dates) > 1)

        subject = (
            f"[Maharashtra Gov Intel] {date.strftime('%Y-%m-%d')} — "
            f"RED {len(red_alerts)} | ₹{total_cr:.1f} Cr | Pune ₹{pune_cr:.1f} Cr"
        )

        latest_run = session.query(DailyRun).order_by(DailyRun.id.desc()).first()
        mahaias_err_note = ""
        if latest_run and latest_run.log_messages:
            m_err = re.search(r"mahaias_error=([^,]+?)(?:,\s*grounded_officers=|\.$|$)", latest_run.log_messages)
            if m_err and m_err.group(1).strip().lower() != "none":
                mahaias_err_note = m_err.group(1).strip()

        html_content = self._build_html_email(
            date=date,
            recipient_label=recipients_str,
            red_alerts=red_alerts,
            orange_alerts=orange_alerts,
            gr_docs=gr_docs,
            gr_map=gr_map,
            dept_map=dept_map,
            movements=movements,
            officer_map=officer_map,
            total_cr=total_cr,
            pune_cr=pune_cr,
            is_rolling_digest=is_rolling_digest,
            mahaias_error=mahaias_err_note,
        )

        text_content = self._build_plain_text_email(
            date=date,
            recipient_label=recipients_str,
            red_alerts=red_alerts,
            orange_alerts=orange_alerts,
            gr_docs=gr_docs,
            gr_map=gr_map,
            dept_map=dept_map,
            movements=movements,
            officer_map=officer_map,
            total_cr=total_cr,
            pune_cr=pune_cr,
        )

        included_gr_codes: List[str] = []
        for g in gr_docs:
            code = getattr(g, "gr_code", None)
            if code and str(code) not in included_gr_codes:
                included_gr_codes.append(str(code))
        for a in alerts:
            if a.gr_document_id and a.gr_document_id in gr_map:
                code = getattr(gr_map[a.gr_document_id], "gr_code", None)
                if code and str(code) not in included_gr_codes:
                    included_gr_codes.append(str(code))

        return {
            "subject": subject,
            "html": html_content,
            "text": text_content,
            "recipient": recipients_str,
            "schedule": "08:00 AM IST Daily Automated Run",
            "included_alert_ids": [a.id for a in alerts if a.id is not None],
            "included_gr_ids": list({g.id for g in gr_docs if g.id is not None} | {a.gr_document_id for a in alerts if a.gr_document_id}),
            "included_gr_codes": included_gr_codes,
            "included_officer_movement_ids": [m.id for m in movements if m.id is not None],
            "metrics": {
                "date": date.strftime("%Y-%m-%d"),
                "red_count": len(red_alerts),
                "orange_count": len(orange_alerts),
                "total_cr": round(total_cr, 2),
                "pune_cr": round(pune_cr, 2),
                "officers_count": len(movements),
                "recipient": recipients_str,
            },
        }

    def _build_html_email(
        self,
        date: datetime.date,
        recipient_label: str,
        red_alerts: List[Alert],
        orange_alerts: List[Alert],
        gr_docs: List[GRDocument],
        gr_map: Dict[int, GRDocument],
        dept_map: Dict[int, Department],
        movements: List[OfficerMovement],
        officer_map: Dict[int, Officer],
        total_cr: float,
        pune_cr: float,
        is_rolling_digest: bool = False,
        mahaias_error: str = "",
    ) -> str:
        esc = html_lib.escape
        active_model = GRExtractor.configured_model_name()
        header_sub = (
            "Cumulative Multi-Day Intelligence Digest &bull; Verified Sanctioned Releases"
            if is_rolling_digest
            else "Automated 08:00 AM IST Briefing &bull; Verified Sanctioned Releases"
        )

        exec_rows = ""
        for i, a in enumerate(red_alerts[:5], start=1):
            gr_item = gr_map.get(a.gr_document_id) if a.gr_document_id else None
            gr_number = gr_item.gr_number if gr_item else "GR-MH"
            gr_code = (getattr(gr_item, "gr_code", None) or "") if gr_item else ""
            gr_date_lbl = (
                gr_item.gr_date.isoformat()
                if (gr_item and hasattr(gr_item.gr_date, "isoformat"))
                else ""
            )
            gr_url = _safe_http_url(gr_item.source_url if gr_item else None, fallback_gr_code=gr_code)
            dept = dept_map.get(gr_item.department_id) if gr_item else None
            dept_name = dept.name_en if dept else "Government of Maharashtra"
            product = (
                (getattr(gr_item, "kotak_gbd_product", None) if gr_item else None)
                or a.recommended_banking_product
                or "Single Nodal Account"
            )

            exec_rows += f"""
            <tr style="border-bottom: 1px solid #FEE2E2; background-color: {'#FFF5F5' if i % 2 == 0 else '#FFFFFF'};">
                <td style="padding: 12px 10px; font-weight: 800; color: #991B1B; font-size: 15px; white-space: nowrap; vertical-align: top;">
                    ₹{float(a.amount_cr or 0.0):.2f} Cr
                </td>
                <td style="padding: 12px 10px; vertical-align: top;">
                    <div style="margin-bottom: 4px;">
                        <a href="{esc(gr_url)}" target="_blank" style="display: inline-block; background-color: #DC2626; color: #FFFFFF; font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 3px; text-decoration: none; margin-right: 6px;">
                            📄 {esc(gr_number)} ↗
                        </a>
                        <span style="font-size: 11px; color: #6B7280; font-weight: 600;">{esc(dept_name)}{f' &bull; {esc(gr_date_lbl)}' if gr_date_lbl else ''}</span>
                    </div>
                    <div style="font-weight: 700; font-size: 13px; color: #111827; line-height: 1.4; margin-bottom: 4px;">
                        {esc((a.title or '').replace('🚨 ', ''))}
                    </div>
                    <div style="font-size: 12px; color: #4B5563; line-height: 1.4;">
                        <strong>Action:</strong> {esc(a.action_required or '')}
                    </div>
                </td>
                <td style="padding: 12px 10px; font-size: 12px; font-weight: 600; color: #1E40AF; vertical-align: top; width: 175px;">
                    <span style="background: #EFF6FF; border: 1px solid #BFDBFE; color: #1E40AF; padding: 3px 6px; border-radius: 4px; display: inline-block; font-size: 11px;">
                        {esc(product)}
                    </span>
                    <div style="font-size: 11px; color: #6B7280; margin-top: 4px;">
                        Assigned: <strong>{esc(a.assigned_to_rm or 'Pune Zonal RM')}</strong>
                    </div>
                </td>
            </tr>
            """

        red_detailed_cards = ""
        for a in red_alerts:
            gr_item = gr_map.get(a.gr_document_id) if a.gr_document_id else None
            gr_number = gr_item.gr_number if gr_item else "GR-MH"
            gr_code = (getattr(gr_item, "gr_code", None) or "") if gr_item else ""
            gr_url = _safe_http_url(gr_item.source_url if gr_item else None, fallback_gr_code=gr_code)
            fact = (gr_item.reasoning_fact if gr_item and gr_item.reasoning_fact else a.summary) or ""
            inference = (
                gr_item.reasoning_inference
                if gr_item and gr_item.reasoning_inference
                else "Immediate institutional banking liquidity requirement."
            )
            prediction = (gr_item.reasoning_prediction if gr_item and gr_item.reasoning_prediction else a.action_required) or ""
            proof_quote = getattr(gr_item, "verbatim_financial_proof", None) or "" if gr_item else ""
            proof_page = getattr(gr_item, "proof_page_number", None) if gr_item else None
            ver_conf = (getattr(gr_item, "verification_confidence", None) or "Verify_PDF") if gr_item else "Verify_PDF"
            outlay_cr = float(getattr(gr_item, "total_scheme_outlay_crores", 0.0) or 0.0) if gr_item else 0.0
            product = (
                (getattr(gr_item, "kotak_gbd_product", None) if gr_item else None)
                or a.recommended_banking_product
                or "Single Nodal Account"
            )

            proof_block = ""
            if proof_quote:
                page_badge = f" (Page {proof_page})" if proof_page else ""
                proof_block = f"""
                <div style="background: #FEFCE8; border-left: 3px solid #CA8A04; padding: 8px 10px; margin-bottom: 10px; font-size: 12px; color: #713F12;">
                    <strong>📜 Verbatim Proof{esc(page_badge)} [{esc(ver_conf)}]:</strong> &ldquo;{esc(proof_quote)}&rdquo;
                </div>
                """

            red_detailed_cards += f"""
            <div style="background: #FFFFFF; border: 1px solid #FCA5A5; border-left: 5px solid #DC2626; border-radius: 6px; padding: 16px; margin-bottom: 16px;">
                <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px;">
                    <div>
                        <span style="background: #DC2626; color: #FFFFFF; font-size: 11px; font-weight: 800; padding: 2px 6px; border-radius: 3px; text-transform: uppercase;">RED ALERT</span>
                        <span style="background: #EFF6FF; color: #1E40AF; font-size: 11px; font-weight: 700; padding: 2px 6px; border-radius: 3px; margin-left: 6px;">{esc(product)}</span>
                        <a href="{esc(gr_url)}" target="_blank" style="margin-left: 6px; font-size: 12px; font-weight: 700; color: #C7222A; text-decoration: underline;">
                            GR No: {esc(gr_number)} (Official PDF ↗)
                        </a>
                    </div>
                    <div style="text-align: right;">
                        <div style="font-size: 16px; font-weight: 800; color: #991B1B;">Release: ₹{float(a.amount_cr or 0.0):.2f} Cr</div>
                        <div style="font-size: 11px; color: #64748B;">Total Outlay: ₹{outlay_cr:.2f} Cr</div>
                    </div>
                </div>
                <h3 style="margin: 0 0 8px 0; font-size: 15px; color: #111827; font-weight: 700;">{esc(a.title or '')}</h3>
                {proof_block}
                <div style="background: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 4px; padding: 10px 12px; margin-bottom: 10px; font-size: 12px;">
                    <div style="margin-bottom: 4px;"><strong style="color: #065F46;">📌 Grounded Fact:</strong> {esc(fact)}</div>
                    <div style="margin-bottom: 4px;"><strong style="color: #92400E;">💡 Commercial Inference:</strong> {esc(inference)}</div>
                    <div><strong style="color: #1E40AF;">🎯 Kotak GBD Action:</strong> {esc(prediction)}</div>
                </div>
            </div>
            """

        pune_rows = ""
        pune_grs = [g for g in gr_docs if compute_gr_financials(g)[2]]
        for g in pune_grs:
            gr_url = _safe_http_url(g.source_url, fallback_gr_code=getattr(g, "gr_code", "") or "")
            dept = dept_map.get(g.department_id)
            rel_val = compute_gr_financials(g)[0]
            gr_date_lbl = g.gr_date.isoformat() if hasattr(g.gr_date, "isoformat") else str(g.gr_date or "")
            prod = getattr(g, "kotak_gbd_product", None) or "Escrow/SPV"
            pune_rows += f"""
            <tr style="border-bottom: 1px solid #E5E7EB;">
                <td style="padding: 10px; font-weight: 700; color: #047857; font-size: 14px; width: 115px;">₹{rel_val:.2f} Cr</td>
                <td style="padding: 10px; color: #1F2937;">
                    <div style="margin-bottom: 3px;">
                        <a href="{esc(gr_url)}" target="_blank" style="color: #047857; font-weight: 700; font-size: 11px; background: #ECFDF5; border: 1px solid #A7F3D0; padding: 1px 6px; border-radius: 3px; text-decoration: none;">
                            GR #{esc(g.gr_number)} ↗
                        </a>
                        <span style="font-size: 11px; color: #1E40AF; font-weight: 700; margin-left: 6px;">[{esc(prod)}]</span>
                        <span style="font-size: 11px; color: #6B7280; margin-left: 4px;">{esc(dept.name_en if dept else 'State Dept')}{f' &bull; {esc(gr_date_lbl)}' if gr_date_lbl else ''}</span>
                    </div>
                    <div style="font-weight: 600; font-size: 13px; color: #111827;">{esc(g.subject_en or '')}</div>
                </td>
                <td style="padding: 10px; font-size: 12px; width: 120px; text-align: right;">
                    <a href="{esc(gr_url)}" target="_blank" style="display: inline-block; background: #065F46; color: #FFFFFF; font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 4px; text-decoration: none;">
                        Open PDF
                    </a>
                </td>
            </tr>
            """

        officer_rows = ""
        for m in movements:
            off = officer_map.get(m.officer_id) or getattr(m, "officer", None)
            off_name = off.name if off else "IAS Officer"
            src_raw = getattr(m, "source_url", None) or ""
            src_url = src_raw if src_raw.startswith(("https://", "http://")) else ""
            src_type = getattr(m, "source_type", None) or "GAD_GR"
            src_label = (
                "MahaIAS Official"
                if src_type == "MahaIAS_GAD"
                else ("Google Search Grounded" if "search" in src_type.lower() or "ground" in src_type.lower() else "GAD GR")
            )
            link_html = (
                f'<br/><a href="{esc(src_url)}" target="_blank" style="font-size: 11px; color: #2563EB; font-weight: 700; text-decoration: underline;">Verified Order ({esc(src_label)}) ↗</a>'
                if src_url
                else ""
            )
            officer_rows += f"""
            <tr style="border-bottom: 1px solid #E5E7EB;">
                <td style="padding: 10px; font-weight: 700; color: #1E3A8A; font-size: 13px;">
                    {esc(off_name)}{link_html}
                </td>
                <td style="padding: 10px; font-size: 13px; color: #1F2937;">
                    <strong>New:</strong> {esc(m.new_designation or '')} ({esc(m.new_location or '')})<br/>
                    <span style="font-size: 11px; color: #6B7280;">Dept: {esc(m.new_department or '')} | Former: {esc(m.old_designation or 'N/A')}</span>
                </td>
                <td style="padding: 10px; font-size: 12px; color: #92400E; background-color: #FEF3C7; font-weight: 600;">
                    {esc(m.action_recommended or 'Initiate Signatory Transition relationship call.')}
                </td>
            </tr>
            """

        warning_html = (
            f'<div style="margin-top: 8px; padding: 6px 10px; background: #FEF3C7; border: 1px solid #F59E0B; border-radius: 4px; color: #92400E; font-size: 11px;">'
            f'<strong>⚠️ MahaIAS Radar Warning:</strong> {esc(mahaias_error)}</div>'
            if mahaias_error
            else ""
        )
        return f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Maharashtra Government Intelligence Briefing</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; background-color: #F1F5F9; margin: 0; padding: 20px; color: #0F172A;">
    <div style="max-width: 820px; margin: 0 auto; background: #FFFFFF; border-radius: 8px; overflow: hidden; border: 1px solid #CBD5E1;">
        <div style="background: #C7222A; color: #FFFFFF; padding: 22px 28px; border-bottom: 3px solid #8E1015;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
                <div>
                    <div style="font-size: 10px; text-transform: uppercase; letter-spacing: 1.5px; font-weight: 800;">
                        Kotak Mahindra Bank &bull; Government Business Division
                    </div>
                    <h1 style="margin: 4px 0 0 0; font-size: 21px; font-weight: 800;">
                        Maharashtra Government Intelligence Briefing
                    </h1>
                    <div style="font-size: 12px; opacity: 0.9; margin-top: 3px;">
                        {header_sub}
                    </div>
                </div>
                <div style="text-align: right; font-size: 12px; background: rgba(0,0,0,0.18); padding: 8px 12px; border-radius: 6px;">
                    <div><strong>Recipient:</strong> {esc(recipient_label)}</div>
                    <div><strong>Date:</strong> {date.strftime('%d %b %Y')}</div>
                </div>
            </div>
        </div>

        <div style="background: #0F172A; color: #FFFFFF; padding: 14px 24px; display: flex; justify-content: space-around; text-align: center;">
            <div style="flex: 1; border-right: 1px solid #334155;">
                <div style="font-size: 10px; text-transform: uppercase; color: #94A3B8; font-weight: 700;">🚨 RED ALERTS</div>
                <div style="font-size: 22px; font-weight: 800; color: #EF4444;">{len(red_alerts)}</div>
            </div>
            <div style="flex: 1; border-right: 1px solid #334155;">
                <div style="font-size: 10px; text-transform: uppercase; color: #94A3B8; font-weight: 700;">SANCTIONED RELEASES</div>
                <div style="font-size: 22px; font-weight: 800; color: #38BDF8;">₹{total_cr:.1f} Cr</div>
            </div>
            <div style="flex: 1; border-right: 1px solid #334155;">
                <div style="font-size: 10px; text-transform: uppercase; color: #94A3B8; font-weight: 700;">PUNE PIPELINE</div>
                <div style="font-size: 22px; font-weight: 800; color: #34D399;">₹{pune_cr:.1f} Cr</div>
            </div>
            <div style="flex: 1;">
                <div style="font-size: 10px; text-transform: uppercase; color: #94A3B8; font-weight: 700;">IAS TRANSFERS</div>
                <div style="font-size: 22px; font-weight: 800; color: #FBBF24;">{len(movements)}</div>
            </div>
        </div>

        <div style="padding: 24px 28px;">
            <div style="margin-bottom: 26px; background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 8px; padding: 16px;">
                <h2 style="margin: 0 0 10px 0; font-size: 16px; font-weight: 800; color: #78350F;">
                    Executive Action Matrix (Act Within 24 Hours)
                </h2>
                <table style="width: 100%; border-collapse: collapse; background: #FFFFFF; border: 1px solid #FCA5A5;">
                    <thead>
                        <tr style="background: #991B1B; color: #FFFFFF; font-size: 11px; text-align: left; text-transform: uppercase;">
                            <th style="padding: 8px 10px;">Release</th>
                            <th style="padding: 8px 10px;">GR No. &amp; Resolution</th>
                            <th style="padding: 8px 10px;">Kotak Product &amp; RM</th>
                        </tr>
                    </thead>
                    <tbody>
                        {exec_rows if exec_rows else '<tr><td colspan="3" style="padding: 12px; text-align: center; color: #6B7280;">No new RED action alerts in this window.</td></tr>'}
                    </tbody>
                </table>
            </div>

            <div style="margin-bottom: 26px;">
                <h2 style="margin: 0 0 12px 0; font-size: 16px; color: #0F172A; font-weight: 800;">
                    🚨 Verbatim Proof &amp; Commercial Breakdown
                </h2>
                {red_detailed_cards if red_detailed_cards else '<div style="padding: 16px; background: #F8FAFC; border-radius: 6px; text-align: center; color: #64748B; font-size: 13px;">No RED alerts pending dispatch.</div>'}
            </div>

            <div style="margin-bottom: 26px;">
                <h2 style="margin: 0 0 12px 0; font-size: 16px; color: #0F172A; font-weight: 800;">
                    📍 Pune Regional Watch (₹{pune_cr:.1f} Cr)
                </h2>
                <table style="width: 100%; border-collapse: collapse; background: #FFFFFF; border: 1px solid #CBD5E1;">
                    <thead>
                        <tr style="background: #F1F5F9; color: #334155; font-size: 11px; text-align: left; text-transform: uppercase;">
                            <th style="padding: 8px 10px;">Release</th>
                            <th style="padding: 8px 10px;">Resolution &amp; Kotak Product</th>
                            <th style="padding: 8px 10px; text-align: right;">Source</th>
                        </tr>
                    </thead>
                    <tbody>
                        {pune_rows if pune_rows else '<tr><td colspan="3" style="padding: 12px; text-align: center; color: #64748B;">No new Pune regional releases in this window.</td></tr>'}
                    </tbody>
                </table>
            </div>

            <div style="margin-bottom: 16px;">
                <h2 style="margin: 0 0 12px 0; font-size: 16px; color: #0F172A; font-weight: 800;">
                    👔 Senior IAS Transfers &amp; Signatory Transitions
                </h2>
                <table style="width: 100%; border-collapse: collapse; background: #FFFFFF; border: 1px solid #CBD5E1;">
                    <thead>
                        <tr style="background: #F1F5F9; color: #334155; font-size: 11px; text-align: left; text-transform: uppercase;">
                            <th style="padding: 8px 10px; width: 190px;">Officer &amp; Source</th>
                            <th style="padding: 8px 10px;">New Posting</th>
                            <th style="padding: 8px 10px;">Kotak RM Strategy</th>
                        </tr>
                    </thead>
                    <tbody>
                        {officer_rows if officer_rows else '<tr><td colspan="3" style="padding: 12px; text-align: center; color: #64748B;">No new IAS transfers recorded.</td></tr>'}
                    </tbody>
                </table>
                {warning_html}
            </div>
        </div>

        <div style="background: #F8FAFC; border-top: 1px solid #E2E8F0; padding: 14px 28px; font-size: 11px; color: #64748B; text-align: center;">
            <strong>Kotak Mahindra Bank &bull; Government Business Division Workflow Prototype</strong><br/>
            Sources: gr.maharashtra.gov.in, mahaias.maharashtra.gov.in &amp; Orgpedia Live Archive &bull; Extracted via Google {esc(active_model)} Multimodal<br/>
            <span style="font-size: 10px; color: #94A3B8;">Independent open-source prototype built on public Government of Maharashtra resolutions; not affiliated with or endorsed by Kotak Mahindra Bank Ltd.</span>
        </div>
    </div>
</body>
</html>"""

    def _build_plain_text_email(
        self,
        date: datetime.date,
        recipient_label: str,
        red_alerts: List[Alert],
        orange_alerts: List[Alert],
        gr_docs: List[GRDocument],
        gr_map: Dict[int, GRDocument],
        dept_map: Dict[int, Department],
        movements: List[OfficerMovement],
        officer_map: Dict[int, Officer],
        total_cr: float,
        pune_cr: float,
    ) -> str:
        lines = [
            "=" * 80,
            "KOTAK MAHINDRA BANK - GOVERNMENT BUSINESS DIVISION (GBD)",
            "MAHARASHTRA GOVERNMENT INTELLIGENCE DAILY BRIEFING",
            f"Date: {date.strftime('%Y-%m-%d')} | Schedule: 08:00 AM IST | Recipient: {recipient_label}",
            "=" * 80,
            "",
            "EXECUTIVE SUMMARY:",
            f"- RED Alerts (Act Today): {len(red_alerts)}",
            f"- ORANGE Alerts: {len(orange_alerts)}",
            f"- Sanctioned Funds Released: ₹{total_cr:.2f} Cr",
            f"- Pune Regional Pipeline: ₹{pune_cr:.2f} Cr",
            f"- Senior IAS Transfers Tracked: {len(movements)}",
            "",
            "-" * 80,
            "1. URGENT RED ALERTS & VERBATIM FINANCIAL PROOF",
            "-" * 80,
        ]

        if not red_alerts:
            lines.append("No new RED alerts in this run.")
        for a in red_alerts:
            gr_item = gr_map.get(a.gr_document_id) if a.gr_document_id else None
            gr_no = gr_item.gr_number if gr_item else "GR-MH"
            gr_code = (getattr(gr_item, "gr_code", None) or "") if gr_item else ""
            gr_url = _safe_http_url(gr_item.source_url if gr_item else None, fallback_gr_code=gr_code)
            product = (
                (getattr(gr_item, "kotak_gbd_product", None) if gr_item else None)
                or a.recommended_banking_product
                or "Single Nodal Account"
            )
            proof = getattr(gr_item, "verbatim_financial_proof", None) or "" if gr_item else ""
            page = getattr(gr_item, "proof_page_number", None) if gr_item else None
            page_str = f" (Page {page})" if page else ""
            lines.append(f"\n* ₹{float(a.amount_cr or 0.0):.2f} Cr | GR No: {gr_no} | Product: {product}")
            lines.append(f"  Link: {gr_url}")
            lines.append(f"  Title: {a.title}")
            if proof:
                lines.append(f"  Verbatim Proof{page_str}: \"{proof}\"")
            lines.append(f"  Action: {a.action_required}")

        lines.extend(
            [
                "",
                "-" * 80,
                f"2. PUNE REGIONAL WATCH (₹{pune_cr:.2f} Cr)",
                "-" * 80,
            ]
        )
        pune_grs = [g for g in gr_docs if compute_gr_financials(g)[2]]
        if not pune_grs:
            lines.append("No new Pune regional releases in this run.")
        for g in pune_grs:
            dept = dept_map.get(g.department_id)
            rel_val = compute_gr_financials(g)[0]
            prod = getattr(g, "kotak_gbd_product", None) or "Escrow/SPV"
            lines.append(
                f"\n* ₹{rel_val:.2f} Cr | GR No: {g.gr_number} | Product: {prod} | Dept: {dept.name_en if dept else 'State'}"
            )
            lines.append(f"  Subject: {g.subject_en}")
            lines.append(f"  Link: {g.source_url or ''}")

        lines.extend(
            [
                "",
                "-" * 80,
                "3. SENIOR IAS OFFICER TRANSFERS & VERIFIED ORDERS",
                "-" * 80,
            ]
        )
        if not movements:
            lines.append("No new IAS officer transfers recorded.")
        for m in movements:
            off = officer_map.get(m.officer_id) or getattr(m, "officer", None)
            off_name = off.name if off else "IAS Officer"
            src_url = getattr(m, "source_url", None) or "N/A"
            lines.append(f"\n* {off_name}: {m.new_designation} ({m.new_location})")
            lines.append(f"  Department: {m.new_department} | Action: {m.action_recommended}")
            lines.append(f"  Source URL: {src_url}")

        lines.append(
            "\n---\nIndependent open-source GBD workflow prototype built on public Maharashtra GRs; not affiliated with Kotak Mahindra Bank Ltd."
        )
        return "\n".join(lines)

    # ==========================================================================
    # Transport Waterfall: Resend HTTPS -> Corporate SMTP -> Preview File
    # ==========================================================================
    def _dispatch_message(
        self,
        subject: str,
        html: Optional[str],
        text: str,
        recipients: Optional[Union[List[str], str]] = None,
    ) -> Dict[str, Any]:
        recipients_list = self._normalize_recipients(recipients)
        resend_key = (os.getenv("RESEND_API_KEY") or "").strip()
        email_from = (os.getenv("EMAIL_FROM") or "").strip() or "onboarding@resend.dev"

        # 1. Resend HTTPS API (primary corporate firewall-friendly transport)
        if resend_key:
            payload: Dict[str, Any] = {
                "from": email_from,
                "to": recipients_list,
                "subject": subject,
                "text": text,
            }
            if html:
                payload["html"] = html
            try:
                resp = requests.post(
                    RESEND_API_URL,
                    headers={
                        "Authorization": f"Bearer {resend_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=20,
                )
                if 200 <= resp.status_code < 300:
                    msg_id = None
                    try:
                        msg_id = resp.json().get("id")
                    except Exception:
                        pass
                    logger.info("Dispatched email via Resend HTTPS API to %s (id=%s)", recipients_list, msg_id)
                    return {
                        "sent": True,
                        "transport": "resend",
                        "message": f"Dispatched live email via Resend API to {', '.join(recipients_list)}",
                        "subject": subject,
                        "id": msg_id,
                    }
                # Resend `onboarding@resend.dev` sandbox rejects batch sends when 1 recipient isn't the owner email;
                # retry individually so verified owner inbox still receives the morning briefing immediately.
                if resp.status_code == 403 and len(recipients_list) > 1 and "resend.dev" in email_from.lower():
                    delivered: List[str] = []
                    skipped_sandbox: List[str] = []
                    last_id: Optional[str] = None
                    for single_rcpt in recipients_list:
                        single_payload = dict(payload, to=[single_rcpt])
                        r_one = requests.post(
                            RESEND_API_URL,
                            headers={
                                "Authorization": f"Bearer {resend_key}",
                                "Content-Type": "application/json",
                            },
                            json=single_payload,
                            timeout=20,
                        )
                        if 200 <= r_one.status_code < 300:
                            delivered.append(single_rcpt)
                            try:
                                last_id = r_one.json().get("id")
                            except Exception:
                                pass
                        else:
                            skipped_sandbox.append(single_rcpt)
                    if delivered:
                        note = (
                            f" (verify a sender domain in Resend to also deliver to {', '.join(skipped_sandbox)})"
                            if skipped_sandbox
                            else ""
                        )
                        return {
                            "sent": True,
                            "transport": "resend",
                            "message": f"Dispatched live email via Resend API to {', '.join(delivered)}{note}",
                            "subject": subject,
                            "id": last_id,
                        }
                logger.error("Resend API returned HTTP %d: %s", resp.status_code, resp.text[:250])
                if not os.getenv("SMTP_HOST"):
                    return {
                        "sent": False,
                        "transport": "resend",
                        "message": f"Resend API failed (HTTP {resp.status_code}): {resp.text[:200]}",
                        "subject": subject,
                    }
            except Exception as exc:
                logger.error("Resend API transport error: %s", exc)
                if not os.getenv("SMTP_HOST"):
                    return {
                        "sent": False,
                        "transport": "resend",
                        "message": f"Resend API network error: {exc}",
                        "subject": subject,
                    }

        # 2. Corporate SMTP Fallback
        smtp_host = (os.getenv("SMTP_HOST") or "").strip()
        smtp_user = (os.getenv("SMTP_USER") or "").strip()
        smtp_pass = os.getenv("SMTP_PASSWORD") or ""
        smtp_port = int(os.getenv("SMTP_PORT", "587") or 587)

        if smtp_host and smtp_user and smtp_pass:
            try:
                msg = MIMEMultipart("alternative")
                msg["Subject"] = subject
                msg["From"] = f"Kotak GBD Intel <{smtp_user}>"
                msg["To"] = ", ".join(recipients_list)
                msg.attach(MIMEText(text, "plain", "utf-8"))
                if html:
                    msg.attach(MIMEText(html, "html", "utf-8"))

                with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.sendmail(smtp_user, recipients_list, msg.as_string())

                logger.info("Dispatched email via SMTP (%s) to %s", smtp_host, recipients_list)
                return {
                    "sent": True,
                    "transport": "smtp",
                    "message": f"Dispatched live email via SMTP to {', '.join(recipients_list)}",
                    "subject": subject,
                }
            except Exception as exc:
                logger.error("SMTP dispatch failed: %s", exc)
                return {
                    "sent": False,
                    "transport": "smtp",
                    "message": f"SMTP dispatch error: {exc}",
                    "subject": subject,
                }

        # 3. Honest local preview file fallback (never faking a live email send)
        preview_payload = html or f"<html><body><pre>{html_lib.escape(text)}</pre></body></html>"
        for candidate_path in ("briefing_preview.html", "/tmp/briefing_preview.html"):
            try:
                with open(candidate_path, "w", encoding="utf-8") as f:
                    f.write(preview_payload)
                break
            except OSError:
                continue

        return {
            "sent": False,
            "transport": "preview_file",
            "message": "Saved preview locally (configure RESEND_API_KEY or SMTP_HOST to send live emails)",
            "subject": subject,
        }

    def send_email(
        self,
        recipients: Optional[Union[List[str], str]] = None,
        only_unemailed: bool = True,
    ) -> Dict[str, Any]:
        """
        Generates and dispatches the daily intelligence briefing.
        Stamps `emailed_at` + `run_ledger.json` ONLY when `only_unemailed=True`
        and a live transport (`resend` or `smtp`) succeeded.
        """
        if self.mode == "demo":
            raise ValueError("Refusing to dispatch Demo Sandbox showcase data to live email recipients.")

        session = self._ensure_session()
        briefing = self.generate_daily_briefing(include_already_emailed=not only_unemailed)

        if (
            only_unemailed
            and not briefing["included_gr_codes"]
            and not briefing["included_alert_ids"]
            and not briefing.get("included_officer_movement_ids")
        ):
            logger.info("No new unemailed GRs, alerts, or officer transfers to dispatch; skipping duplicate morning email.")
            return {
                "sent": False,
                "skipped": True,
                "transport": "noop_already_emailed",
                "message": "No new unemailed GRs, alerts, or officer transfers to dispatch.",
                "subject": briefing["subject"],
            }

        res = self._dispatch_message(
            subject=briefing["subject"],
            html=briefing["html"],
            text=briefing["text"],
            recipients=recipients,
        )

        if only_unemailed and res.get("sent") and res.get("transport") in ("resend", "smtp"):
            now_utc = _utcnow()
            alert_ids = briefing.get("included_alert_ids") or []
            gr_ids = briefing.get("included_gr_ids") or []
            gr_codes = briefing.get("included_gr_codes") or []
            movement_ids = briefing.get("included_officer_movement_ids") or []

            if alert_ids:
                for al in session.query(Alert).filter(Alert.id.in_(alert_ids)).all():
                    al.emailed_at = now_utc
            if gr_ids:
                for gr in session.query(GRDocument).filter(GRDocument.id.in_(gr_ids)).all():
                    gr.emailed_at = now_utc
            if movement_ids:
                for mv in session.query(OfficerMovement).filter(OfficerMovement.id.in_(movement_ids)).all():
                    mv.emailed_at = now_utc

            latest_run = session.query(DailyRun).order_by(DailyRun.id.desc()).first()
            if latest_run:
                latest_run.email_dispatched = True

            session.commit()
            record_ledger_run(
                run_summary={
                    "dispatched_at": now_utc.isoformat() + "Z",
                    "transport": res["transport"],
                    "subject": briefing["subject"],
                    "gr_count": len(gr_codes),
                    "alert_count": len(alert_ids),
                },
                emailed_gr_codes=gr_codes,
                path=self.ledger_path,
            )

        return res

    def send_connectivity_alert(
        self,
        error_detail: str,
        recipients: Optional[Union[List[str], str]] = None,
    ) -> Dict[str, Any]:
        """Dispatches a plain-text operational connectivity alert when both Tier 1 & Tier 2 fail."""
        now_utc = _utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        subject = f"[Maharashtra Gov Intel] ⚠️ Source Connectivity Alert ({datetime.date.today().isoformat()})"
        text_body = (
            "KOTAK MAHINDRA BANK GBD — MAHARASHTRA INTELLIGENCE MONITOR\n"
            "SOURCE CONNECTIVITY ALERT (ZERO SYNTHETIC DATA INJECTED)\n"
            "========================================================================\n"
            f"Timestamp: {now_utc}\n"
            "Status: Live ingestion waterfall could not reach upstream Maharashtra GR sources.\n\n"
            f"Exact Diagnostic Error:\n{error_detail}\n\n"
            "Data Integrity Guarantee:\n"
            "- Production Turso/SQLite database was NOT polluted with mock or sample GRs.\n"
            "- Next scheduled/manual sync will automatically retry Tier 1 (gr.maharashtra.gov.in)\n"
            "  and Tier 2 (Orgpedia GitHub archive).\n"
        )
        res = self._dispatch_message(subject=subject, html=None, text=text_body, recipients=recipients)
        res["text"] = text_body
        return res

    def send_dead_man_alert(
        self,
        error_detail: str,
        recipients: Optional[Union[List[str], str]] = None,
    ) -> Dict[str, Any]:
        """Dispatches a plain-text dead-man switch alert when the scheduled GitHub Actions worker crashes."""
        now_utc = _utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        subject = f"[Maharashtra Gov Intel] 🚨 CRITICAL Dead-Man Alert — Worker Failure ({datetime.date.today().isoformat()})"
        text_body = (
            "KOTAK MAHINDRA BANK GBD — MAHARASHTRA INTELLIGENCE MONITOR\n"
            "CRITICAL DEAD-MAN SWITCH ALERT (08:00 AM IST WORKER FAILURE)\n"
            "========================================================================\n"
            f"Timestamp: {now_utc}\n"
            "Alert Type: Scheduled background ingestion / briefing workflow failed.\n\n"
            f"Failure Reason:\n{error_detail}\n\n"
            "Recommended Action:\n"
            "1. Inspect GitHub Actions `.github/workflows/daily_run.yml` logs.\n"
            "2. Verify TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, GEMINI_API_KEY, and RESEND_API_KEY secrets.\n"
        )
        res = self._dispatch_message(subject=subject, html=None, text=text_body, recipients=recipients)
        res["text"] = text_body
        return res


def _main() -> None:
    parser = argparse.ArgumentParser(description="Kotak GBD Maharashtra Intelligence Email Dispatcher")
    parser.add_argument("--dead-man-alert", dest="dead_man_alert", type=str, default=None, help="Send dead-man failure alert")
    parser.add_argument(
        "--connectivity-alert",
        dest="connectivity_alert",
        type=str,
        default=None,
        help="Send upstream connectivity failure alert",
    )
    parser.add_argument("--preview-only", action="store_true", help="Generate local briefing_preview.html without sending")
    args = parser.parse_args()

    generator = IntelligenceEmailGenerator(mode=os.getenv("APP_MODE", "production"))
    if args.dead_man_alert:
        result = generator.send_dead_man_alert(args.dead_man_alert)
        print(json.dumps({k: v for k, v in result.items() if k != "text"}, indent=2))
        return

    if args.connectivity_alert:
        result = generator.send_connectivity_alert(args.connectivity_alert)
        print(json.dumps({k: v for k, v in result.items() if k != "text"}, indent=2))
        return

    if args.preview_only:
        briefing = generator.generate_daily_briefing(include_already_emailed=True)
        with open("briefing_preview.html", "w", encoding="utf-8") as f:
            f.write(briefing["html"])
        print(f"Saved preview: {briefing['subject']}")
        return

    result = generator.send_email(only_unemailed=True)
    print(json.dumps(result, indent=2))
    has_live_transport = bool((os.getenv("RESEND_API_KEY") or "").strip() or (os.getenv("SMTP_HOST") or "").strip())
    if has_live_transport and not result.get("sent") and not result.get("skipped"):
        sys.exit(1)


if __name__ == "__main__":
    _main()

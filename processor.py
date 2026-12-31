from __future__ import annotations

"""
processor.py
================================================================================
Production Processing & Scoring Engine for Maharashtra Government Intelligence.
- Strict Production Quarantine: refuses non-production pipeline execution and
  contains ZERO synthetic GRs or mock IAS officer injections.
- Deduplicates by unique `gr_code` + `pdf_sha256` to preserve Gemini API quota.
- Anchors `total_amount_cr` and all alert thresholds strictly on
  `current_sanctioned_release_crores` (real liquidity in motion, never multi-year
  outlay announcements or Shuddhipatrak corrigendums).
- Records live GAD GR transfers + Google Search-grounded IAS movements with
  clickable `source_url`.
================================================================================
"""

import argparse
import base64
import datetime
import hashlib
import json
import logging
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

import yaml
from sqlalchemy import func

from ai_extractor import GRExtractor, detect_pune_entities
from database import (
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
    init_db,
    is_actionable_senior_officer,
    is_pune_posting,
    ist_today,
    normalize_officer_name,
    parse_json_list_field,
    record_ledger_run,
)
from ingestion import MahGRsGitHubSource, normalize_gr_code

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("processor")

_SEVERITY_ORDER = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "GREEN": 3}


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _is_pdf_starved_stub(g: GRDocument) -> bool:
    """Identifies JSONL metadata-only rows that missed PDF download on an earlier budget-capped run."""
    return (
        (g.verification_confidence or "") == "Verify_PDF"
        and float(g.current_sanctioned_release_crores or 0.0) == 0.0
        and not (g.verbatim_financial_proof or "").strip()
        and (g.raw_text_en or "").startswith("Department: ")
        and "[PDF_ANALYZED]" not in (g.raw_text_en or "")
        and (g.source_url or "").lower().endswith(".pdf")
    )


def _format_alert_title(prefix: str, agency_label: str, amt: float, subject: str, max_len: int = 180) -> str:
    head = f"{prefix} [{agency_label}]: ₹{amt:.2f} Cr — "
    budget = max(40, max_len - len(head))
    clean_subj = re.sub(r"\s+", " ", (subject or "").strip())
    if len(clean_subj) <= budget:
        return f"{head}{clean_subj}"
    cut = clean_subj[: budget - 1].rsplit(" ", 1)[0] or clean_subj[: budget - 1]
    return f"{head}{cut}…"


def _canonicalize_scheme_name(raw_name: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw_name or "").strip())
    low = cleaned.lower()
    if not cleaned:
        return ""
    if "uidf" in low or "urban infrastructure development fund" in low:
        return "Urban Infrastructure Development Fund (UIDF)"
    if "vaishishtyapurna" in low or "वैशिष्ट्यपूर्ण" in cleaned or "distinctive works" in low:
        return "Vaishishtyapurna Municipal Development Grant"
    if (
        ("basic amenities" in low or "basic infrastructure" in low or "मूलभूत सोई" in cleaned or "मुलभूत सोई" in cleaned)
        and ("municipal corporation" in low or "महानगरपालिका" in cleaned)
    ):
        return "Municipal Corporation Basic Amenities Special Provision"
    if (
        "3604" in low
        or "नागरी सेवा व सुविध" in cleaned
        or "notified urban civic" in low
        or ("amenities" in low and ("civic" in low or "urban services" in low))
    ):
        return "Urban Local Bodies Civic Services & Amenities Scheme"
    # Strip trailing parenthetical Marathi/duplicate translations for clean grouping
    cleaned = re.sub(r"\s*\([^)]*[\u0900-\u097F][^)]*\)\s*$", "", cleaned).strip()
    return cleaned


class GRProcessor:
    """
    Coordinates 3-tier live GR ingestion, Gemini multimodal extraction,
    scoring, alert evaluation, MahaIAS/GAD transfer tracking, and Turso/SQLite persistence.
    """

    def __init__(self, config_path: str = "config.yaml", mode: str = "production"):
        self.mode = (mode or "production").strip().lower()
        self.config_path = config_path
        self.config = self._load_config(config_path)

        self.engine = init_db(mode=self.mode)
        self.session = get_session(self.engine, mode=self.mode)
        self.ingestion_source = MahGRsGitHubSource(config_path)
        self.extractor = GRExtractor(config_path=config_path)

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        return {}

    def _compute_incremental_since_date(self, last_completed: Optional[DailyRun]) -> str:
        """
        Returns `YYYY-MM-DD` watermark with a 1-day safety overlap so late-evening `.gov.in`
        uploads are caught while `exclude_codes` prevents any duplicate processing.
        """
        max_gr_date = self.session.query(func.max(GRDocument.gr_date)).scalar()
        if (
            last_completed is not None
            and last_completed.run_date is not None
            and (last_completed.ingestion_tier or "") != "partial_window"
        ):
            anchor = last_completed.run_date
        elif max_gr_date is not None:
            anchor = max_gr_date
        else:
            return (ist_today() - datetime.timedelta(days=2)).isoformat()
        return (anchor - datetime.timedelta(days=1)).isoformat()

    def run_daily_pipeline(
        self,
        max_items: Optional[int] = None,
        allow_playwright: bool = True,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
        financial_only: bool = False,
        archive_historical_emails: bool = False,
        ledger_path: str = "data/run_ledger.json",
    ) -> Dict[str, Any]:
        """
        Executes the live Maharashtra Government Intelligence pipeline.
        - Supports explicit historical backfills (`since_date="2026-11-01"`).
        - When `since_date` is omitted, automatically runs incrementally from the last
          completed watermark (minus 1-day overlap) and skips all stored `gr_code` rows.
        Refuses to run if `mode != "production"`.
        """
        if self.mode != "production":
            raise RuntimeError(
                f"Refusing to run live ingestion pipeline in '{self.mode}' mode (strict production quarantine)."
            )

        run_date = ist_today()
        start_time = _utcnow()
        batch_limit = (
            int(max_items)
            if max_items is not None
            else int(self.config.get("ingestion", {}).get("primary_source", {}).get("batch_size", 25))
        )

        last_completed = (
            self.session.query(DailyRun)
            .filter(DailyRun.status == "Completed")
            .order_by(DailyRun.id.desc())
            .first()
        )
        last_commit = last_completed.last_commit_hash if last_completed else None
        existing_rows = self.session.query(GRDocument).all()
        existing_codes: set[str] = {
            str(g.gr_code) for g in existing_rows if g.gr_code and not _is_pdf_starved_stub(g)
        }

        effective_since = (since_date or "").strip()[:10] or None
        effective_until = (until_date or "").strip()[:10] or None
        is_explicit_backfill = effective_since is not None
        if effective_since is None and (last_completed is not None or existing_codes):
            effective_since = self._compute_incremental_since_date(last_completed)

        logger.info(
            "Starting live Maharashtra GR pipeline (date=%s, since=%s, until=%s, existing_db_grs=%d, max_items=%d, allow_playwright=%s)",
            run_date,
            effective_since or "initial",
            effective_until or "today",
            len(existing_codes),
            batch_limit,
            allow_playwright,
        )

        ing_result = self.ingestion_source.fetch_latest_updates(
            last_commit_hash=None if is_explicit_backfill else last_commit,
            max_items=batch_limit,
            allow_playwright=allow_playwright,
            since_date=effective_since,
            until_date=effective_until,
            exclude_codes=existing_codes,
            financial_only=financial_only,
        )
        if len(ing_result) == 4:
            gr_records, new_commit, tier_used, error_detail = ing_result
        else:
            gr_records, new_commit = ing_result[0], ing_result[1]
            tier_used, error_detail = "tier2_orgpedia", None

        daily_run = DailyRun(
            run_date=run_date,
            start_time=start_time,
            status="Running",
            last_commit_hash=new_commit or last_commit,
            ingestion_tier=tier_used,
            error_detail=error_detail,
            grs_fetched=len(gr_records),
            grs_processed=0,
            red_alerts_count=0,
            orange_alerts_count=0,
            total_fund_tracked_cr=0.0,
            pune_fund_tracked_cr=0.0,
        )
        self.session.add(daily_run)
        self.session.commit()

        if tier_used == "failed":
            err_msg = error_detail or "All live ingestion tiers failed to connect."
            daily_run.status = "Failed"
            daily_run.end_time = _utcnow()
            daily_run.ingestion_tier = "failed"
            daily_run.error_detail = err_msg
            daily_run.log_messages = f"Pipeline failed during ingestion: {err_msg}"
            self.session.commit()
            logger.error("Pipeline marked Failed: %s", err_msg)
            return {
                "run_id": daily_run.id,
                "status": "Failed",
                "ingestion_tier": "failed",
                "error_detail": err_msg,
                "grs_fetched": 0,
                "grs_processed": 0,
                "red_alerts": 0,
                "orange_alerts": 0,
                "total_fund_cr": 0.0,
                "pune_fund_cr": 0.0,
                "commit_hash": last_commit,
            }

        processed_count = 0
        skipped_existing = 0
        red_count = 0
        orange_count = 0
        total_funds = 0.0
        pune_funds = 0.0
        had_gr_errors = False
        archived_email_codes: List[str] = []
        historical_cutoff = run_date - datetime.timedelta(days=2)

        try:
            for gr_raw in gr_records:
                try:
                    gr_code = normalize_gr_code(
                        gr_raw.get("gr_code") or gr_raw.get("gr_number"),
                        fallback_seed=f"{gr_raw.get('source_url', '')}:{gr_raw.get('subject_en', '')}",
                    )
                    gr_raw["gr_code"] = gr_code

                    pdf_bytes: Optional[bytes] = gr_raw.get("pdf_bytes")
                    incoming_sha = gr_raw.get("pdf_sha256")
                    if not incoming_sha and pdf_bytes:
                        incoming_sha = hashlib.sha256(pdf_bytes).hexdigest()

                    existing_gr = self.session.query(GRDocument).filter(GRDocument.gr_code == gr_code).first()
                    if existing_gr is not None:
                        is_stub_upgrade = _is_pdf_starved_stub(existing_gr) and pdf_bytes is not None
                        if not is_stub_upgrade and (incoming_sha is None or existing_gr.pdf_sha256 == incoming_sha):
                            skipped_existing += 1
                            logger.info("Skipping unchanged GR %s (already stored, saving Gemini quota).", gr_code)
                            continue

                    extraction = self.extractor.extract(gr_raw, pdf_bytes=pdf_bytes)
                    if pdf_bytes is not None and (gr_raw.get("raw_text_en") or "").startswith("Department: "):
                        gr_raw["raw_text_en"] = f"{gr_raw['raw_text_en']}\n[PDF_ANALYZED]"
                    gr_doc, alerts = self._save_gr_and_score(
                        gr_raw=gr_raw,
                        ext=extraction,
                        gr_code=gr_code,
                        pdf_sha256=incoming_sha,
                        commit_hash=new_commit,
                        existing_gr=existing_gr,
                    )
                    if gr_doc:
                        processed_count += 1
                        ev_rows = self.session.query(FinancialEvent).filter(FinancialEvent.gr_document_id == gr_doc.id).all()
                        rel_cr, _, _, pune_rel_cr = compute_gr_financials(gr_doc, ev_rows)
                        total_funds += rel_cr
                        pune_funds += pune_rel_cr

                        for alert in alerts:
                            if alert.level == "RED":
                                red_count += 1
                            elif alert.level == "ORANGE":
                                orange_count += 1

                        if archive_historical_emails and gr_doc.gr_date and gr_doc.gr_date < historical_cutoff:
                            stamp = _utcnow()
                            gr_doc.emailed_at = stamp
                            for alert in alerts:
                                alert.emailed_at = stamp
                            self.session.commit()
                            archived_email_codes.append(gr_code)

                        self._save_officer_transfers_from_extraction(
                            transfers=extraction.get("officer_transfers") or [],
                            source_url=gr_doc.source_url or "",
                            source_type="GAD_GR",
                            fallback_date=gr_doc.gr_date,
                        )
                except Exception as exc:
                    had_gr_errors = True
                    self.session.rollback()
                    logger.error(
                        "Error processing GR %s: %s",
                        gr_raw.get("gr_code") or gr_raw.get("gr_number"),
                        exc,
                        exc_info=True,
                    )

            mahaias_cutoff = (run_date - datetime.timedelta(days=60)).isoformat()
            if effective_until and effective_until < mahaias_cutoff:
                mahaias_count, mahaias_err = 0, None
            else:
                mahaias_count, mahaias_err = self._ingest_mahaias_transfers(
                    since_date=effective_since,
                    until_date=effective_until,
                )

            if effective_until and effective_until < run_date.isoformat():
                grounded_count, grounded_err = 0, None
            else:
                grounded_count, grounded_err = self._ingest_grounded_ias_transfers()
            self._recalculate_department_and_agency_scores()

            effective_tier = (
                "partial_window"
                if (
                    tier_used == "partial_window"
                    or had_gr_errors
                    or (effective_until and effective_until < run_date.isoformat())
                )
                else tier_used
            )
            daily_run.status = "Completed"
            daily_run.end_time = _utcnow()
            daily_run.ingestion_tier = effective_tier
            daily_run.grs_processed = processed_count
            daily_run.red_alerts_count = red_count
            daily_run.orange_alerts_count = orange_count
            daily_run.total_fund_tracked_cr = round(total_funds, 2)
            daily_run.pune_fund_tracked_cr = round(pune_funds, 2)
            daily_run.log_messages = (
                f"Completed via {effective_tier} (since={effective_since}, until={effective_until or 'today'}): "
                f"processed={processed_count}, skipped_existing={skipped_existing}, "
                f"red_alerts={red_count}, archived_historical={len(archived_email_codes)}, "
                f"mahaias_officers={mahaias_count}, mahaias_error={mahaias_err or 'none'}, "
                f"grounded_officers={grounded_count}, grounded_error={grounded_err or 'none'}."
            )
            self.session.commit()
        except Exception as crash_exc:
            self.session.rollback()
            daily_run.status = "Failed"
            daily_run.end_time = _utcnow()
            daily_run.error_detail = str(crash_exc)[:500]
            self.session.commit()
            raise

        if archived_email_codes:
            record_ledger_run(
                {"mode": "historical_backfill", "since_date": effective_since, "archived_count": len(archived_email_codes)},
                emailed_gr_codes=archived_email_codes,
                path=ledger_path,
            )

        logger.info(
            "Pipeline completed (%s, since=%s): %d processed, %d skipped, %d RED alerts, ₹%.2f Cr released.",
            tier_used,
            effective_since or "initial",
            processed_count,
            skipped_existing,
            red_count,
            total_funds,
        )
        return {
            "run_id": daily_run.id,
            "status": "Completed",
            "ingestion_tier": tier_used,
            "since_date": effective_since,
            "until_date": effective_until,
            "grs_fetched": len(gr_records),
            "grs_processed": processed_count,
            "grs_skipped_existing": skipped_existing,
            "archived_historical_emails": len(archived_email_codes),
            "red_alerts": red_count,
            "orange_alerts": orange_count,
            "total_fund_cr": round(total_funds, 2),
            "pune_fund_cr": round(pune_funds, 2),
            "mahaias_officers": mahaias_count,
            "mahaias_error": mahaias_err,
            "grounded_officers": grounded_count,
            "grounded_error": grounded_err,
            "commit_hash": new_commit,
        }

    def _save_gr_and_score(
        self,
        gr_raw: Dict[str, Any],
        ext: Dict[str, Any],
        gr_code: str,
        pdf_sha256: Optional[str],
        commit_hash: Optional[str],
        existing_gr: Optional[GRDocument] = None,
    ) -> Tuple[Optional[GRDocument], List[Alert]]:
        raw_gr_number = str(ext.get("gr_number") or gr_raw.get("gr_number") or f"GR-{gr_code}").strip()[:95]
        dept_name = str(ext.get("department") or gr_raw.get("department_name") or "General Administration Department")
        dept = self._resolve_department(dept_name, gr_raw.get("department_code"))
        gr_date = self._parse_date(gr_raw.get("gr_date") or ext.get("gr_date"))

        if existing_gr is None:
            existing_gr = self.session.query(GRDocument).filter(GRDocument.gr_code == gr_code).first()

        if existing_gr is not None:
            gr_doc = existing_gr
        else:
            collision = self.session.query(GRDocument).filter(GRDocument.gr_number == raw_gr_number).first()
            if collision is not None and getattr(collision, "gr_code", None) != gr_code:
                raw_gr_number = f"{raw_gr_number[:80]}-{gr_code[-6:]}"
            gr_doc = GRDocument(
                gr_code=gr_code,
                gr_number=raw_gr_number,
                gr_date=gr_date,
                department_id=dept.id,
                subject_en=str(ext.get("subject") or gr_raw.get("subject_en") or f"Resolution {gr_code}"),
            )
            self.session.add(gr_doc)

        doc_type = str(ext.get("document_type") or "Fresh Sanction")
        outlay_cr = round(float(ext.get("total_scheme_outlay_crores") or 0.0), 4)
        release_cr = round(float(ext.get("current_sanctioned_release_crores") or 0.0), 4)
        if doc_type in ("Corrigendum (Shuddhipatrak)", "Policy Circular", "IAS/Officer Transfer"):
            release_cr = 0.0
        if release_cr > 0.0 and outlay_cr == 0.0:
            outlay_cr = release_cr

        pune_matches = ext.get("pune_region_match") or []
        if not isinstance(pune_matches, list):
            pune_matches = []

        events_data = ext.get("financial_events") or []
        primary_type = (
            str(events_data[0].get("type") or "fund_release")
            if events_data and release_cr > 0
            else ("fund_release" if release_cr > 0 else "allocation")
        )

        gr_doc.gr_code = gr_code
        gr_doc.pdf_sha256 = pdf_sha256
        gr_doc.gr_date = gr_date
        gr_doc.department_id = dept.id
        gr_doc.subject_en = str(ext.get("subject") or gr_raw.get("subject_en") or f"Resolution {gr_code}")
        gr_doc.subject_mr = str(ext.get("subject_mr") or gr_raw.get("subject_mr") or gr_doc.subject_mr or "")
        gr_doc.raw_text_en = str(gr_raw.get("raw_text_en") or "")
        gr_doc.raw_text_mr = str(gr_raw.get("raw_text_mr") or "")
        gr_doc.file_path = str(gr_raw.get("file_path") or "")
        gr_doc.source_url = str(gr_raw.get("source_url") or "")
        gr_doc.commit_hash = commit_hash

        # Strict Banking Rule: total_amount_cr reflects ONLY current_sanctioned_release_crores
        gr_doc.document_type = doc_type
        gr_doc.total_scheme_outlay_crores = outlay_cr
        gr_doc.current_sanctioned_release_crores = release_cr
        gr_doc.total_amount_cr = release_cr
        gr_doc.primary_event_type = primary_type
        gr_doc.is_new_scheme = bool(ext.get("new_scheme", False))
        gr_doc.scheme_name = str(ext.get("scheme_name") or "")

        gr_doc.verbatim_financial_proof = str(ext.get("verbatim_financial_proof") or "")
        gr_doc.proof_page_number = ext.get("proof_page_number")
        gr_doc.verification_confidence = (
            "Verify_PDF"
            if (release_cr > 0 and not gr_doc.verbatim_financial_proof.strip())
            else str(ext.get("verification_confidence") or "Verify_PDF")
        )
        gr_doc.kotak_gbd_product = str(ext.get("kotak_gbd_product") or "CASA Float")
        gr_doc.pune_region_match = json.dumps(pune_matches, ensure_ascii=False)

        gr_doc.fund_flow_score = int(ext.get("fund_flow_score", 0) or 0)
        gr_doc.banking_opportunity_score = int(ext.get("banking_opportunity_score", 0) or 0)
        gr_doc.pune_relevance_score = int(ext.get("pune_score", 0) or 0)
        gr_doc.ai_confidence = float(ext.get("confidence", 0.85) or 0.85)

        reasoning = ext.get("reasoning") or {}
        gr_doc.reasoning_fact = str(reasoning.get("fact") or "")
        gr_doc.reasoning_inference = str(reasoning.get("inference") or "")
        gr_doc.reasoning_prediction = str(reasoning.get("prediction") or "")
        gr_doc.processed_at = _utcnow()

        self.session.flush()

        self.session.query(FinancialEvent).filter(FinancialEvent.gr_document_id == gr_doc.id).delete()
        if release_cr > 0:
            is_pune = bool(gr_doc.pune_relevance_score >= 70 or pune_matches)
            if events_data:
                raw_sum = sum(float(ev.get("amount_cr") or 0.0) for ev in events_data)
                scale = (release_cr / raw_sum) if raw_sum > 0 else 1.0
                for ev in events_data:
                    ev_amt = round(float(ev.get("amount_cr") or 0.0) * scale, 4)
                    if ev_amt <= 0:
                        continue
                    ev_agency = str(ev.get("agency") or (pune_matches[0] if pune_matches else dept.name_en))
                    ev_pune_hits = detect_pune_entities(ev_agency)
                    ev_is_pune = bool(
                        ev_pune_hits
                        or "pune" in ev_agency.lower()
                        or "पुणे" in ev_agency
                        or (len(events_data) == 1 and is_pune)
                    )
                    pune_comp = (
                        ev_amt
                        if ev_is_pune
                        else (round(ev_amt * 0.2, 4) if (not pune_matches and gr_doc.pune_relevance_score >= 30) else 0.0)
                    )
                    self.session.add(
                        FinancialEvent(
                            gr_document_id=gr_doc.id,
                            amount_cr=ev_amt,
                            event_type=str(ev.get("type") or primary_type),
                            agency_name=ev_agency,
                            purpose=gr_doc.subject_en[:200],
                            is_pune_related=ev_is_pune,
                            pune_component_cr=pune_comp,
                        )
                    )
            else:
                pune_comp = release_cr if is_pune else 0.0
                self.session.add(
                    FinancialEvent(
                        gr_document_id=gr_doc.id,
                        amount_cr=release_cr,
                        event_type=primary_type,
                        agency_name=pune_matches[0] if pune_matches else dept.name_en,
                        purpose=gr_doc.subject_en[:200],
                        is_pune_related=is_pune,
                        pune_component_cr=pune_comp,
                    )
                )

        clean_scheme_name = _canonicalize_scheme_name(gr_doc.scheme_name or "")
        gr_doc.scheme_name = clean_scheme_name
        if clean_scheme_name and (outlay_cr > 0 or release_cr > 0):
            self._track_scheme(gr_doc, dept, outlay_cr=outlay_cr, release_cr=release_cr)
        else:
            self.session.query(SchemeAllocation).filter(SchemeAllocation.gr_document_id == gr_doc.id).delete()

        # Reconcile alerts so re-scored GRs (e.g. Administrative Approval = 0 Cr) drop obsolete alerts cleanly
        new_alerts: List[Alert] = []
        evaluated = self._evaluate_alerts(gr_doc, dept, pune_matches)
        wanted_levels = {c.level for c in evaluated}
        for stale_al in self.session.query(Alert).filter(Alert.gr_document_id == gr_doc.id).all():
            if stale_al.level not in wanted_levels:
                self.session.delete(stale_al)

        for cand_alert in evaluated:
            existing_alert = (
                self.session.query(Alert)
                .filter(Alert.gr_document_id == gr_doc.id, Alert.level == cand_alert.level)
                .first()
            )
            if existing_alert:
                existing_alert.title = cand_alert.title
                existing_alert.summary = cand_alert.summary
                existing_alert.action_required = cand_alert.action_required
                existing_alert.recommended_banking_product = cand_alert.recommended_banking_product
                existing_alert.amount_cr = cand_alert.amount_cr
                existing_alert.pune_score = cand_alert.pune_score
                existing_alert.banking_opportunity_score = cand_alert.banking_opportunity_score
                existing_alert.is_pune_lead = cand_alert.is_pune_lead
            else:
                self.session.add(cand_alert)
                new_alerts.append(cand_alert)

        self.session.commit()
        return gr_doc, new_alerts

    def _resolve_department(self, dept_name: str, dept_code: Optional[str] = None) -> Department:
        if dept_code:
            dept = self.session.query(Department).filter(Department.code == dept_code.upper()[:10]).first()
            if dept:
                return dept

        clean_name = (dept_name or "General Administration Department").strip()
        dept = (
            self.session.query(Department)
            .filter(Department.name_en.ilike(f"%{clean_name[:25]}%"))
            .first()
        )
        if dept:
            return dept

        base_slug = clean_name.lower().replace("&", "and").replace(",", "").replace(" ", "-")[:45] or "general"
        code = ((dept_code or "".join(w[0] for w in clean_name.split()[:3])) or "GEN").upper()[:10]
        if self.session.query(Department).filter(Department.code == code).first():
            code = f"{code[:6]}{hashlib.sha1(clean_name.encode()).hexdigest()[:3].upper()}"
        if self.session.query(Department).filter(Department.slug == base_slug).first():
            base_slug = f"{base_slug[:38]}-{hashlib.sha1(clean_name.encode()).hexdigest()[:4]}"

        dept = Department(code=code, name_en=clean_name, slug=base_slug, total_budget_fy_cr=0.0)
        self.session.add(dept)
        self.session.flush()
        return dept

    def _track_scheme(
        self,
        gr_doc: GRDocument,
        dept: Department,
        outlay_cr: float,
        release_cr: float,
    ) -> None:
        clean_name = _canonicalize_scheme_name(gr_doc.scheme_name or "")
        scheme = (
            self.session.query(Scheme)
            .filter(func.lower(Scheme.name_en) == clean_name.lower())
            .first()
        )
        is_pune = gr_doc.pune_relevance_score >= 70
        if not scheme:
            scheme = Scheme(
                name_en=clean_name,
                department_id=dept.id,
                is_new=gr_doc.is_new_scheme,
                launch_date=gr_doc.gr_date,
                total_allocation_cr=max(outlay_cr, release_cr),
                current_fy_released_cr=release_cr,
                coverage_scope="Pune Region" if is_pune else "Statewide",
            )
            self.session.add(scheme)
            self.session.flush()

        fy = f"{gr_doc.gr_date.year}-{str(gr_doc.gr_date.year + 1)[-2:]}"
        milestone = (
            self.session.query(SchemeAllocation)
            .filter(SchemeAllocation.scheme_id == scheme.id, SchemeAllocation.gr_document_id == gr_doc.id)
            .first()
        )
        alloc_val = max(outlay_cr, release_cr)
        if milestone:
            milestone.financial_year = fy
            milestone.allocation_amount_cr = alloc_val
            milestone.release_amount_cr = release_cr
            milestone.allocation_type = "New Launch" if gr_doc.is_new_scheme else (gr_doc.document_type or "Tranche")
            milestone.districts_covered = "Pune Division" if is_pune else "Statewide"
        else:
            self.session.add(
                SchemeAllocation(
                    scheme_id=scheme.id,
                    gr_document_id=gr_doc.id,
                    financial_year=fy,
                    allocation_amount_cr=alloc_val,
                    release_amount_cr=release_cr,
                    allocation_type="New Launch" if gr_doc.is_new_scheme else (gr_doc.document_type or "Tranche"),
                    districts_covered="Pune Division" if is_pune else "Statewide",
                )
            )
        self.session.flush()

        all_allocs = self.session.query(SchemeAllocation).filter(SchemeAllocation.scheme_id == scheme.id).all()
        sum_released = round(sum(float(a.release_amount_cr or 0.0) for a in all_allocs), 4)
        max_alloc = max([float(a.allocation_amount_cr or 0.0) for a in all_allocs] + [outlay_cr, sum_released])
        scheme.current_fy_released_cr = sum_released
        scheme.total_allocation_cr = round(max(float(scheme.total_allocation_cr or 0.0), max_alloc, sum_released), 4)

    def _evaluate_alerts(
        self,
        gr_doc: GRDocument,
        dept: Department,
        pune_matches: List[str],
    ) -> List[Alert]:
        doc_type = gr_doc.document_type or ""
        if doc_type in ("Corrigendum (Shuddhipatrak)", "Policy Circular"):
            return []

        amt = float(gr_doc.current_sanctioned_release_crores or 0.0)
        pune = int(gr_doc.pune_relevance_score or 0)
        is_pune_lead = bool(pune >= 70 or pune_matches)
        product = gr_doc.kotak_gbd_product or "Single Nodal Account"
        agency_tag = pune_matches[0] if pune_matches else (dept.code or "STATE")
        default_rm = (
            "Rahul Deshmukh (Zonal Head Pune)"
            if is_pune_lead
            else "Amitabh Sen (Head GBD Mumbai)"
        )

        thresholds = self.config.get("alerts", {}).get("thresholds", {})
        red_min_cr = float(thresholds.get("red_min_fund_release_cr", 50.0))
        red_new_scheme_cr = float(thresholds.get("red_new_scheme_min_cr", 10.0))
        orange_min_cr = float(thresholds.get("orange_min_fund_release_cr", 10.0))
        yellow_min_cr = float(thresholds.get("yellow_min_fund_release_cr", 1.0))

        red_reasons: List[str] = []
        if gr_doc.is_new_scheme and amt >= red_new_scheme_cr:
            red_reasons.append(f"New Scheme launched with ₹{amt:.2f} Cr sanctioned release")
        if amt >= red_min_cr:
            red_reasons.append(f"High-value tranche release of ₹{amt:.2f} Cr")
        if pune >= 80 and amt >= 25.0:
            red_reasons.append(f"High-priority Pune allocation (₹{amt:.2f} Cr across {', '.join(pune_matches) or 'Pune'})")

        if red_reasons:
            return [
                Alert(
                    gr_document_id=gr_doc.id,
                    level="RED",
                    title=_format_alert_title("🚨 RED ALERT", agency_tag, amt, gr_doc.subject_en),
                    summary=f"{'; '.join(red_reasons)}. Dept: {dept.name_en}.",
                    action_required=(
                        f"ACTION TODAY: Kotak GBD RM must engage {pune_matches[0] if pune_matches else dept.name_en} "
                        f"within 24 hours to pitch {product}."
                    ),
                    recommended_banking_product=product,
                    amount_cr=amt,
                    pune_score=pune,
                    banking_opportunity_score=gr_doc.banking_opportunity_score,
                    is_pune_lead=is_pune_lead,
                    assigned_to_rm=default_rm,
                )
            ]

        if amt >= orange_min_cr or (pune >= 50 and amt >= 5.0):
            return [
                Alert(
                    gr_document_id=gr_doc.id,
                    level="ORANGE",
                    title=_format_alert_title("⚡ HIGH PRIORITY", agency_tag, amt, gr_doc.subject_en),
                    summary=f"Verified release of ₹{amt:.2f} Cr in {dept.name_en} (Pune Score: {pune}/100).",
                    action_required=f"Initiate RM outreach within 48 hours to pitch {product}.",
                    recommended_banking_product=product,
                    amount_cr=amt,
                    pune_score=pune,
                    banking_opportunity_score=gr_doc.banking_opportunity_score,
                    is_pune_lead=is_pune_lead,
                    assigned_to_rm=default_rm,
                )
            ]

        if amt >= yellow_min_cr:
            return [
                Alert(
                    gr_document_id=gr_doc.id,
                    level="YELLOW",
                    title=_format_alert_title("📋 MONITORING", agency_tag, amt, gr_doc.subject_en),
                    summary=f"Sanctioned release of ₹{amt:.2f} Cr under {dept.name_en}.",
                    action_required=f"Track disbursement schedule and position {product}.",
                    recommended_banking_product=product,
                    amount_cr=amt,
                    pune_score=pune,
                    banking_opportunity_score=gr_doc.banking_opportunity_score,
                    is_pune_lead=is_pune_lead,
                    assigned_to_rm=default_rm,
                )
            ]

        return []

    _SOURCE_PRIORITY = {"MahaIAS_GAD": 3, "GAD_GR": 2, "Google_Search_Grounded": 1}

    def _save_officer_transfers_from_extraction(
        self,
        transfers: List[Dict[str, Any]],
        source_url: str,
        source_type: str,
        fallback_date: datetime.date,
    ) -> int:
        saved = 0
        existing_officers = {
            normalize_officer_name(o.name).lower(): o for o in self.session.query(Officer).all()
        }
        for item in transfers:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("officer_name") or item.get("name") or "").strip()
            name = normalize_officer_name(raw_name)
            new_desig = str(item.get("new_designation") or "").strip()
            if not name or not new_desig:
                continue

            old_desig = str(item.get("old_designation") or "").strip()
            old_loc = str(item.get("old_location") or "").strip()
            new_loc = str(item.get("new_location") or "").strip()
            eff_url = str(item.get("source_url") or source_url or "").strip()
            eff_source_type = str(item.get("source_type") or source_type)
            t_date = self._parse_date(item.get("transfer_date")) if item.get("transfer_date") else fallback_date
            cadre_val = str(item.get("cadre") or "IAS").strip()
            if not is_actionable_senior_officer(cadre_val, new_desig, transfer_date=t_date):
                continue
            is_pune = bool(
                item.get("is_pune_relevant")
                or is_pune_posting(f"{old_desig} {old_loc} {new_desig} {new_loc}")
            )
            prio = 92 if is_pune else 80

            officer = existing_officers.get(name.lower())
            if not officer:
                officer = Officer(
                    name=name,
                    cadre=cadre_val,
                    batch_year=item.get("batch_year") if isinstance(item.get("batch_year"), int) else None,
                    current_designation=new_desig,
                    current_posting_location=new_loc or ("Pune" if is_pune else "Maharashtra"),
                    pune_connection_flag=is_pune,
                    influence_score=90 if is_pune else 80,
                    priority_score=prio,
                    relationship_status="Prospect",
                )
                self.session.add(officer)
                self.session.flush()
                existing_officers[name.lower()] = officer
            else:
                officer.current_designation = new_desig
                officer.current_posting_location = new_loc or officer.current_posting_location or "Maharashtra"
                officer.pune_connection_flag = bool(officer.pune_connection_flag or is_pune)
                officer.priority_score = max(int(officer.priority_score or 50), prio)
                if officer.batch_year is None and isinstance(item.get("batch_year"), int):
                    officer.batch_year = item["batch_year"]

            exists = (
                self.session.query(OfficerMovement)
                .filter(
                    OfficerMovement.officer_id == officer.id,
                    OfficerMovement.new_designation == new_desig,
                    OfficerMovement.transfer_date == t_date,
                )
                .first()
            )
            if not exists:
                self.session.add(
                    OfficerMovement(
                        officer_id=officer.id,
                        transfer_date=t_date,
                        old_designation=old_desig,
                        new_designation=new_desig,
                        old_department=str(item.get("old_department") or ""),
                        new_department=str(item.get("new_department") or new_desig),
                        old_location=old_loc,
                        new_location=new_loc or ("Pune" if is_pune else "Maharashtra"),
                        is_pune_relevant=is_pune,
                        officer_priority_score=prio,
                        action_recommended=str(
                            item.get("action_recommended")
                            or f"Engage {name} on Signatory Transition and institutional banking mandates."
                        ),
                        source_url=eff_url,
                        source_type=eff_source_type,
                    )
                )
                saved += 1
            elif self._SOURCE_PRIORITY.get(eff_source_type, 0) > self._SOURCE_PRIORITY.get(exists.source_type or "", 0):
                exists.source_type = eff_source_type
                if eff_url:
                    exists.source_url = eff_url
                if old_desig and not exists.old_designation:
                    exists.old_designation = old_desig
                if old_loc and not exists.old_location:
                    exists.old_location = old_loc
                exists.is_pune_relevant = bool(exists.is_pune_relevant or is_pune)
                exists.officer_priority_score = max(int(exists.officer_priority_score or 50), prio)
                if item.get("action_recommended"):
                    exists.action_recommended = str(item["action_recommended"])
                self.session.flush()

        if saved:
            self.session.commit()
        return saved

    def _ingest_mahaias_transfers(
        self,
        since_date: Optional[str] = None,
        until_date: Optional[str] = None,
    ) -> Tuple[int, Optional[str]]:
        notices, err = self.ingestion_source.fetch_mahaias_transfer_notices(
            months_back=1,
            since_date=since_date,
            until_date=until_date,
        )
        total_saved = 0
        for notice in notices:
            n_date = self._parse_date(notice.get("date"))
            parsed = self.extractor._parse_mahaias_notice_text(
                notice.get("details") or "",
                fallback_date=n_date.isoformat(),
            )
            if not parsed and notice.get("transferpdf"):
                try:
                    pdf_bytes = base64.b64decode(notice["transferpdf"])
                    if pdf_bytes.startswith(b"%PDF"):
                        ext = self.extractor.extract(
                            {
                                "gr_number": notice.get("title") or f"MahaIAS-{n_date.isoformat()}",
                                "gr_date": n_date.isoformat(),
                                "department_name": "General Administration Department",
                                "subject_en": notice.get("title") or "IAS Transfer Order",
                            },
                            pdf_bytes=pdf_bytes,
                        )
                        parsed = ext.get("officer_transfers") or []
                except Exception as exc:
                    logger.warning("MahaIAS PDF fallback failed for %s: %s", n_date, exc)

            if parsed:
                total_saved += self._save_officer_transfers_from_extraction(
                    transfers=parsed,
                    source_url=notice.get("source_url") or "",
                    source_type="MahaIAS_GAD",
                    fallback_date=n_date,
                )
        return total_saved, err

    def _ingest_grounded_ias_transfers(self) -> Tuple[int, Optional[str]]:
        grounded, status_err = self.extractor.fetch_grounded_ias_transfers()
        verified = [g for g in grounded if str(g.get("source_url") or "").startswith(("http://", "https://"))]
        if not verified:
            return 0, status_err
        saved = self._save_officer_transfers_from_extraction(
            transfers=verified,
            source_url="",
            source_type="Google_Search_Grounded",
            fallback_date=ist_today(),
        )
        return saved, status_err

    def _recalculate_department_and_agency_scores(self) -> None:
        # Prune orphaned schemes whose GR allocations were zeroed out or deleted
        for sch in self.session.query(Scheme).all():
            if str(sch.code or "").startswith("DEMO-"):
                continue
            alloc_cnt = self.session.query(SchemeAllocation).filter(SchemeAllocation.scheme_id == sch.id).count()
            if alloc_cnt == 0:
                self.session.delete(sch)
        self.session.flush()

        all_grs = self.session.query(GRDocument).all()
        grs_by_dept: Dict[int, List[GRDocument]] = {}
        for g in all_grs:
            grs_by_dept.setdefault(g.department_id, []).append(g)

        for dept in self.session.query(Department).all():
            d_grs = grs_by_dept.get(dept.id, [])
            released_cr = sum(compute_gr_financials(g)[0] for g in d_grs)
            pune_grs = [g for g in d_grs if compute_gr_financials(g)[2]]
            dept.current_fy_allocation_cr = round(released_cr, 2)
            dept.active_schemes_count = self.session.query(Scheme).filter(Scheme.department_id == dept.id).count()
            score = (
                (min(released_cr, 2000.0) / 2000.0 * 55.0)
                + (min(dept.active_schemes_count or 0, 10) / 10.0 * 20.0)
                + (15.0 if d_grs else 0.0)
                + (10.0 if pune_grs else 0.0)
            )
            dept.department_score = round(min(100.0, score), 1)

        # Sync Pune agency totals from canonical tags & events (disambiguating MIDCs vs Municipal Councils)
        canon_by_agency_code = {
            "PMC": "PMC",
            "PCMC": "PCMC",
            "PMRDA": "PMRDA",
            "PUNE_ZP": "ZP Pune",
            "MAHA_METRO_PUNE": "MahaMetro Pune",
            "SARTHI_PUNE": "SARTHI Pune",
            "PUNE_SMART_CITY": "Pune Smart City",
            "MIDC_HINJAWADI": "MIDC Hinjawadi",
            "MIDC_CHAKAN": "MIDC Chakan",
            "MIDC_RANJANGAON": "MIDC Ranjangaon",
            "MIDC_TALEGAON": "MIDC Talegaon",
        }
        agencies = self.session.query(ImplementingAgency).all()
        for ag in agencies:
            canon_tag = canon_by_agency_code.get((ag.code or "").upper(), "")
            ag_name_low = (ag.name or "").lower()
            matched_flow = 0.0
            for g in all_grs:
                tags = parse_json_list_field(g.pune_region_match)
                if (canon_tag and canon_tag in tags) or (ag_name_low and any(ag_name_low in t.lower() for t in tags)):
                    matched_flow += compute_gr_financials(g)[0]
            ag.total_fund_flow_cr = round(matched_flow, 2)

        self.session.commit()

    @staticmethod
    def _parse_date(val: Any) -> datetime.date:
        if isinstance(val, datetime.date) and not isinstance(val, datetime.datetime):
            return val
        if isinstance(val, str) and val.strip():
            try:
                return datetime.date.fromisoformat(val.strip()[:10])
            except ValueError:
                pass
        return datetime.date.today()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Maharashtra Government GR Ingestion & Incremental Intelligence Processor"
    )
    parser.add_argument(
        "--since",
        dest="since_date",
        default="",
        help="Backfill start date in YYYY-MM-DD (e.g. 2026-11-01). Omit for automatic daily incremental mode.",
    )
    parser.add_argument(
        "--until",
        dest="until_date",
        default="",
        help="Optional end date in YYYY-MM-DD (defaults to today).",
    )
    parser.add_argument(
        "--max-items",
        type=int,
        default=None,
        help="Maximum unseen GRs to process in this run (default: config batch_size=25, or 100 when --since is set).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all matching unseen GRs in the date window (sets max_items=2000).",
    )
    parser.add_argument(
        "--financial-only",
        action="store_true",
        help="Filter backfill to actionable financial/scheme/IAS/Pune GRs.",
    )
    parser.add_argument(
        "--no-playwright",
        action="store_true",
        help="Use direct Orgpedia mirror + .gov.in PDF fetch without launching Chromium.",
    )
    parser.add_argument(
        "--send-historical-emails",
        action="store_true",
        help="Allow backfilled GRs older than 2 days to remain queued for morning email (default archives them).",
    )
    args = parser.parse_args()

    effective_max = 2000 if args.all else (args.max_items if args.max_items is not None else (100 if args.since_date else None))
    app_mode = os.getenv("APP_MODE", "production").strip().lower()
    processor = GRProcessor(mode=app_mode)
    summary = processor.run_daily_pipeline(
        max_items=effective_max,
        allow_playwright=not args.no_playwright,
        since_date=args.since_date or None,
        until_date=args.until_date or None,
        financial_only=args.financial_only,
        archive_historical_emails=bool(args.since_date and not args.send_historical_emails),
    )
    print("Pipeline Execution Summary:", json.dumps(summary, indent=2, default=str))
    if summary.get("status") == "Failed":
        from email_generator import IntelligenceEmailGenerator

        IntelligenceEmailGenerator(mode="production").send_connectivity_alert(
            str(summary.get("error_detail") or "Live Maharashtra GR ingestion failed across all tiers.")
        )
        sys.exit(1)

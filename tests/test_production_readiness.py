from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import database  # noqa: E402
import turso_http  # noqa: E402
from ai_extractor import GRExtractor  # noqa: E402
import api.index as api_index  # noqa: E402
from api.index import app  # noqa: E402
from database import (  # noqa: E402
    Alert,
    DailyRun,
    Department,
    GRDocument,
    Officer,
    OfficerMovement,
    get_database_url,
    get_engine,
    get_session,
    get_storage_backend_name,
    init_db,
    is_gr_emailed_in_ledger,
    load_run_ledger,
)
from demo_seed import ensure_demo_seeded  # noqa: E402
from email_generator import IntelligenceEmailGenerator  # noqa: E402
from processor import GRProcessor  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env_and_caches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Isolate every test from live Turso/SQLite/Gemini/Resend credentials and disk files."""
    for key in (
        "TURSO_DATABASE_URL",
        "TURSO_AUTH_TOKEN",
        "USE_LIBSQL_NATIVE",
        "DATABASE_URL",
        "VERCEL",
        "GEMINI_API_KEY",
        "RESEND_API_KEY",
        "EMAIL_FROM",
        "ALERT_RECIPIENT_EMAILS",
        "RECIPIENT_EMAILS",
        "SMTP_HOST",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "GITHUB_WORKFLOW_TOKEN",
        "GITHUB_TOKEN",
        "GITHUB_REPOSITORY",
        "TEAM_ACCESS_PASSCODE",
        "GEMINI_MODEL",
        "GEMINI_FALLBACK_MODEL",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_GENAI_USE_ENTERPRISE",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "K_SERVICE",
        "CLOUD_RUN_REGION",
        "SESSION_SECRET",
        "CORS_ORIGINS",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("APP_MODE", "production")

    # Point default production DB to an isolated temp SQLite file per test
    prod_db = tmp_path / "prod_maharashtra_gbd.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{prod_db}")

    # Isolate demo_sandbox.db inside tmp_path by monkeypatching database.get_database_url when mode == 'demo'
    orig_get_db_url = database.get_database_url
    demo_db = tmp_path / "demo_sandbox.db"

    def _isolated_get_db_url(mode: str = "production") -> str:
        if (mode or "").strip().lower() == "demo":
            return f"sqlite:///{demo_db}"
        return orig_get_db_url(mode=mode)

    monkeypatch.setattr(database, "get_database_url", _isolated_get_db_url)
    api_index._RATE_BUCKETS.clear()
    api_index._READ_CACHE.clear()

    yield

    # Clean up any preview HTML generated in CWD if created during tests
    preview_file = ROOT_DIR / "briefing_preview.html"
    if preview_file.exists():
        preview_file.unlink()


# ==============================================================================
# TEST 1: SQLite WAL Mode & Concurrent Read/Write Safety
# ==============================================================================
def test_1_sqlite_wal_and_concurrent_sessions(tmp_path: Path):
    wal_file = tmp_path / "concurrent_wal.db"
    db_url = f"sqlite:///{wal_file}"
    engine = init_db(db_url=db_url, mode="production")

    with engine.connect() as conn:
        journal_mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
        busy_timeout = conn.execute(text("PRAGMA busy_timeout;")).scalar()
        fk_enabled = conn.execute(text("PRAGMA foreign_keys;")).scalar()

    assert str(journal_mode).lower() == "wal"
    assert int(busy_timeout) >= 5000
    assert int(fk_enabled) == 1

    def _writer(idx: int) -> str:
        sess = get_session(engine, mode="production")
        try:
            dept = sess.query(Department).filter(Department.code == "UDD").first()
            assert dept is not None
            code = f"WAL-CONC-{idx:04d}"
            gr = GRDocument(
                gr_code=code,
                gr_number=f"GR-UDD-{idx:04d}",
                gr_date=database._utcnow().date(),
                department_id=dept.id,
                subject_en=f"Concurrent WAL Sanction {idx}",
                current_sanctioned_release_crores=1.25,
                total_amount_cr=1.25,
            )
            sess.add(gr)
            sess.commit()
            return code
        finally:
            sess.close()

    def _reader(_idx: int) -> int:
        sess = get_session(engine, mode="production")
        try:
            return sess.query(GRDocument).count()
        finally:
            sess.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for i in range(16):
            futures.append(pool.submit(_writer, i))
            futures.append(pool.submit(_reader, i))
        for fut in futures:
            fut.result(timeout=15)

    verify_sess = get_session(engine, mode="production")
    try:
        assert verify_sess.query(GRDocument).count() == 16
    finally:
        verify_sess.close()


# ==============================================================================
# TEST 2: Turso Hrana `/v2/pipeline` HTTP Client & SQLAlchemy Dialect
# ==============================================================================
def test_2_turso_http_pipeline_client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://kotak-maharashtra-gbd.aws-ap-south-1.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "eyJhbGciOiJFZERTQSJ9.test-turso-token")

    assert get_storage_backend_name("production") == "turso_cloud"
    assert get_storage_backend_name("demo") == "demo_sandbox"

    sa_url = get_database_url("production")
    assert sa_url.startswith("sqlite+tursohttp://kotak-maharashtra-gbd.aws-ap-south-1.turso.io")
    assert "authToken=eyJhbGciOiJFZERTQSJ9.test-turso-token" in sa_url

    endpoint, inline_tok = turso_http.resolve_pipeline_endpoint(
        "libsql://kotak-maharashtra-gbd.aws-ap-south-1.turso.io"
    )
    assert endpoint == "https://kotak-maharashtra-gbd.aws-ap-south-1.turso.io/v2/pipeline"
    assert inline_tok is None

    captured_calls: List[Dict[str, Any]] = []

    def _mock_transport(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        captured_calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        stmt = payload["requests"][0]["stmt"]
        sql = stmt["sql"].upper()

        if "DUPLICATE_ERR" in sql:
            return {
                "results": [
                    {
                        "type": "error",
                        "error": {
                            "code": "SQLITE_CONSTRAINT_UNIQUE",
                            "message": "UNIQUE constraint failed: gr_documents.gr_code",
                        },
                    },
                    {"type": "ok", "response": {"type": "close"}},
                ]
            }

        if sql.startswith("INSERT"):
            return {
                "results": [
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {
                                "cols": [],
                                "rows": [],
                                "affected_row_count": 1,
                                "last_insert_rowid": "42",
                            },
                        },
                    },
                    {"type": "ok", "response": {"type": "close"}},
                ]
            }

        raw_blob = b"%PDF-1.7-marathi"
        return {
            "results": [
                {
                    "type": "ok",
                    "response": {
                        "type": "execute",
                        "result": {
                            "cols": [
                                {"name": "id", "decltype": "INTEGER"},
                                {"name": "gr_code", "decltype": "TEXT"},
                                {"name": "release_cr", "decltype": "FLOAT"},
                                {"name": "notes", "decltype": "TEXT"},
                                {"name": "pdf_head", "decltype": "BLOB"},
                            ],
                            "rows": [
                                [
                                    {"type": "integer", "value": "42"},
                                    {"type": "text", "value": "2026031911223344"},
                                    {"type": "float", "value": 25.5},
                                    {"type": "null"},
                                    {"type": "blob", "base64": base64.b64encode(raw_blob).decode("ascii")},
                                ]
                            ],
                            "affected_row_count": 0,
                            "last_insert_rowid": None,
                        },
                    },
                },
                {"type": "ok", "response": {"type": "close"}},
            ]
        }

    conn = turso_http.connect(
        "libsql://kotak-maharashtra-gbd.aws-ap-south-1.turso.io",
        auth_token="eyJhbGciOiJFZERTQSJ9.test-turso-token",
        transport=_mock_transport,
    )
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO gr_documents (gr_code, current_sanctioned_release_crores, raw_blob, empty_col) VALUES (?, ?, ?, ?)",
        ("2026031911223344", 25.5, b"abc", None),
    )
    assert cur.lastrowid == 42
    assert cur.rowcount == 1

    assert len(captured_calls) == 1
    first_call = captured_calls[0]
    assert first_call["url"] == "https://kotak-maharashtra-gbd.aws-ap-south-1.turso.io/v2/pipeline"
    assert first_call["headers"]["Authorization"] == "Bearer eyJhbGciOiJFZERTQSJ9.test-turso-token"
    assert first_call["payload"]["requests"][-1] == {"type": "close"}
    sent_args = first_call["payload"]["requests"][0]["stmt"]["args"]
    assert sent_args == [
        {"type": "text", "value": "2026031911223344"},
        {"type": "float", "value": 25.5},
        {"type": "blob", "base64": base64.b64encode(b"abc").decode("ascii")},
        {"type": "null"},
    ]

    cur.execute("SELECT id, gr_code, release_cr, notes, pdf_head FROM gr_documents WHERE id = :id", {"id": 42})
    assert [col[0] for col in cur.description] == ["id", "gr_code", "release_cr", "notes", "pdf_head"]
    row = cur.fetchone()
    assert row == (42, "2026031911223344", 25.5, None, b"%PDF-1.7-marathi")
    assert captured_calls[1]["payload"]["requests"][0]["stmt"]["named_args"] == [
        {"name": "id", "value": {"type": "integer", "value": "42"}}
    ]

    with pytest.raises(turso_http.IntegrityError):
        cur.execute("INSERT INTO gr_documents VALUES ('DUPLICATE_ERR')")
    conn.close()


# ==============================================================================
# TEST 3: Strict Production vs. Demo Quarantine & Failed Ingestion Zero-Leakage
# ==============================================================================
def test_3_strict_production_vs_demo_quarantine(monkeypatch: pytest.MonkeyPatch):
    client = TestClient(app)

    # 1. Default Production mode on fresh DB -> strictly 0 GRs & ₹0.0 Cr
    r_prod_1 = client.get("/api/intelligence/summary")
    assert r_prod_1.status_code == 200
    s_prod_1 = r_prod_1.json()
    assert s_prod_1["mode"] == "production"
    assert s_prod_1["total_grs_count"] == 0
    assert s_prod_1["total_funds_cr"] == 0.0
    assert s_prod_1["pune_pipeline_cr"] == 0.0
    assert s_prod_1["red_alerts_count"] == 0
    assert s_prod_1["department_breakdown"] == []

    r_grs_prod_1 = client.get("/api/intelligence/grs")
    assert r_grs_prod_1.status_code == 200
    assert r_grs_prod_1.json() == []

    # 2. Demo mode header -> showcase dataset isolated in demo_sandbox.db
    r_demo = client.get("/api/intelligence/summary", headers={"X-Kotak-Data-Mode": "demo"})
    assert r_demo.status_code == 200
    s_demo = r_demo.json()
    assert s_demo["mode"] == "demo"
    assert s_demo["storage_backend"] == "demo_sandbox"
    assert s_demo["total_grs_count"] >= 6
    assert s_demo["total_funds_cr"] > 0.0
    assert s_demo["pune_pipeline_cr"] > 0.0

    r_grs_demo = client.get("/api/intelligence/grs", headers={"X-Kotak-Data-Mode": "demo"})
    assert r_grs_demo.status_code == 200
    demo_grs = r_grs_demo.json()
    assert len(demo_grs) >= 6
    assert all(str(g["gr_code"]).startswith("DEMO-") for g in demo_grs)

    # 3. Subsequent Production request STILL returns 0 GRs & ₹0.0 Cr
    r_prod_2 = client.get("/api/intelligence/summary")
    assert r_prod_2.status_code == 200
    s_prod_2 = r_prod_2.json()
    assert s_prod_2["mode"] == "production"
    assert s_prod_2["total_grs_count"] == 0
    assert s_prod_2["total_funds_cr"] == 0.0
    assert client.get("/api/intelligence/grs").json() == []

    # 4. Hard quarantine guard on ensure_demo_seeded()
    prod_engine = get_engine(mode="production")
    with pytest.raises(RuntimeError, match="demo_sandbox.db"):
        ensure_demo_seeded(prod_engine)

    # 5. Simulated Tier-1 + Tier-2 upstream failure -> status="Failed" & 0 GRs injected
    processor = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    monkeypatch.setattr(
        processor.ingestion_source,
        "fetch_latest_updates",
        lambda **kwargs: ([], "", "failed", "Tier1(gov.in): SSL timeout | Tier2(orgpedia): HTTP 503"),
    )
    run_result = processor.run_daily_pipeline(max_items=5, allow_playwright=False)
    processor.session.close()

    assert run_result["status"] == "Failed"
    assert run_result["ingestion_tier"] == "failed"
    assert run_result["grs_processed"] == 0

    r_prod_after_fail = client.get("/api/intelligence/summary").json()
    assert r_prod_after_fail["total_grs_count"] == 0
    assert r_prod_after_fail["total_funds_cr"] == 0.0
    assert r_prod_after_fail["last_run"]["status"] == "Failed"
    assert "Tier1(gov.in)" in r_prod_after_fail["last_run"]["error_detail"]


# ==============================================================================
# TEST 4: `gr_code` Unique Deduplication + `emailed_at` / `run_ledger.json` Idempotency
# ==============================================================================
def test_4_gr_code_dedup_and_email_ledger_idempotency(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ledger_file = tmp_path / "run_ledger.json"
    sample_gr = {
        "gr_code": "2026031915009988",
        "gr_number": "UDD-2026/CR-55/NV-4",
        "gr_date": "2026-03-19",
        "department_code": "UDD",
        "department_name": "Urban Development Department",
        "subject_en": "Immediate capital release of ₹75.00 Crore out of ₹500.00 Crore outlay for PMRDA Ring Road",
        "raw_text_en": (
            "Total scheme outlay is ₹500.00 Crore. Government sanctions immediate tranche release "
            "of ₹75.00 Crore to PMRDA Pune Ring Road Escrow account."
        ),
        "raw_text_mr": "एकूण प्रकल्प खर्च रु. ५००.०० कोटी पैकी रु. ७५.०० कोटी निधी पीएमआरडीए पुणे यांना वितरित.",
        "source_url": "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/2026031915009988.pdf",
        "pdf_bytes": None,
        "pdf_sha256": "sha256-fixed-digest-001",
    }

    extract_spy_count = {"calls": 0}
    real_extract = GRExtractor.extract

    def _counting_extract(self, gr_record, pdf_bytes=None):
        extract_spy_count["calls"] += 1
        return real_extract(self, gr_record, pdf_bytes=pdf_bytes)

    monkeypatch.setattr(GRExtractor, "extract", _counting_extract)

    processor = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    monkeypatch.setattr(
        processor.ingestion_source,
        "fetch_latest_updates",
        lambda **kwargs: ([dict(sample_gr)], "sha-commit-1", "tier2_orgpedia", None),
    )

    first_run = processor.run_daily_pipeline(max_items=5, allow_playwright=False)
    assert first_run["status"] == "Completed"
    assert first_run["grs_processed"] == 1
    assert extract_spy_count["calls"] == 1

    # Second run with identical gr_code + pdf_sha256 -> skipped, 1 DB row, 0 extra Gemini calls
    second_run = processor.run_daily_pipeline(max_items=5, allow_playwright=False)
    assert second_run["status"] == "Completed"
    assert second_run["grs_processed"] == 0
    assert second_run["grs_skipped_existing"] == 1
    assert extract_spy_count["calls"] == 1
    assert processor.session.query(GRDocument).count() == 1

    # Direct DB unique constraint check on gr_code
    dept = processor.session.query(Department).filter(Department.code == "UDD").first()
    dup_gr = GRDocument(
        gr_code="2026031915009988",
        gr_number="UDD-DIFFERENT-NUMBER-999",
        gr_date=database._utcnow().date(),
        department_id=dept.id,
        subject_en="Duplicate GR Code Check",
    )
    processor.session.add(dup_gr)
    with pytest.raises(IntegrityError):
        processor.session.commit()
    processor.session.rollback()
    processor.session.close()

    # Email idempotency via mocked Resend API + run_ledger.json
    monkeypatch.setenv("RESEND_API_KEY", "mock_resend_key_123")
    resend_posts: List[Dict[str, Any]] = []

    def _mock_resend_post(url: str, headers: Dict[str, str], json: Dict[str, Any], timeout: int = 20):
        resend_posts.append({"url": url, "headers": headers, "json": json})
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"id": "email_msg_001"}
        return resp

    monkeypatch.setattr("email_generator.requests.post", _mock_resend_post)

    email_gen = IntelligenceEmailGenerator(mode="production", ledger_path=str(ledger_file))
    send_1 = email_gen.send_email(recipients=["rm.pune@example.com"], only_unemailed=True)
    assert send_1["sent"] is True
    assert send_1["transport"] == "resend"
    assert len(resend_posts) == 1
    assert is_gr_emailed_in_ledger("2026031915009988", path=str(ledger_file)) is True
    assert len(load_run_ledger(str(ledger_file))["runs"]) == 1

    # Second morning cron run -> skipped, zero duplicate emails sent
    send_2 = email_gen.send_email(recipients=["rm.pune@example.com"], only_unemailed=True)
    assert send_2["sent"] is False
    assert send_2.get("skipped") is True
    assert len(resend_posts) == 1

    # Even if DB `emailed_at` were cleared, `run_ledger.json` blocks re-emailing!
    for gr_row in email_gen.session.query(GRDocument).all():
        gr_row.emailed_at = None
    for al_row in email_gen.session.query(Alert).all():
        al_row.emailed_at = None
    email_gen.session.commit()

    send_3 = email_gen.send_email(recipients=["rm.pune@example.com"], only_unemailed=True)
    assert send_3["sent"] is False
    assert send_3.get("skipped") is True
    assert len(resend_posts) == 1
    email_gen.session.close()


# ==============================================================================
# TEST 5: Devanagari Digits, Lakh-to-Crore Math, Outlay vs Release, Shuddhipatrak
# ==============================================================================
def test_5_devanagari_math_outlay_vs_release_and_shuddhipatrak():
    extractor = GRExtractor(api_key="", config_path=str(ROOT_DIR / "config.yaml"))

    # 5A. ₹ ७५.०० लक्ष -> 0.75 Cr
    res_lakh = extractor.extract(
        {
            "gr_number": "SJD-2026/LAKH-01",
            "department_name": "Social Justice & Special Assistance",
            "raw_text_mr": (
                "# Page 2\nशासन निर्णय: सारथी पुणे संस्थेस शिष्यवृत्ती वाटपासाठी ₹ ७५.०० लक्ष निधी वितरित करण्यास मान्यता देण्यात येत आहे."
            ),
        }
    )
    assert res_lakh["current_sanctioned_release_crores"] == pytest.approx(0.75, abs=1e-3)
    assert "SARTHI Pune" in res_lakh["pune_region_match"]
    assert res_lakh["proof_page_number"] == 2
    assert res_lakh["verbatim_financial_proof"] != ""

    # 5B. ₹ २५.५० कोटी -> 25.5 Cr
    res_crore = extractor.extract(
        {
            "gr_number": "UDD-2026/CRORE-02",
            "department_name": "Urban Development Department",
            "raw_text_mr": (
                "पिंपरी चिंचवड महानगरपालिका पाणीपुरवठा प्रकल्पासाठी ₹ २५.५० कोटी निधी तत्काळ वितरित करण्यात येत आहे."
            ),
        }
    )
    assert res_crore["current_sanctioned_release_crores"] == pytest.approx(25.5, abs=1e-3)
    assert "PCMC" in res_crore["pune_region_match"]

    # 5C. Outlay (₹1200 Cr) vs Tranche Release (₹18.5 Cr) strict separation
    res_tranche = extractor.extract(
        {
            "gr_number": "AGR-2026/TRANCHE-03",
            "department_name": "Agriculture & Farmers Welfare",
            "raw_text_en": (
                "Under the total scheme outlay of ₹1200 Cr for Maha Krishi Mission, "
                "the Government hereby sanctions a tranche release of ₹18.5 Cr via SNA-SPARSH."
            ),
            "raw_text_mr": (
                "एकूण निधी रु. १२०० कोटी प्रकल्प खर्चापैकी प्रथम हप्ता म्हणून रु. १८.५० कोटी निधी वितरित."
            ),
        }
    )
    assert res_tranche["total_scheme_outlay_crores"] == pytest.approx(1200.0, abs=1e-2)
    assert res_tranche["current_sanctioned_release_crores"] == pytest.approx(18.5, abs=1e-2)
    assert res_tranche["document_type"] == "Tranche Release"
    assert res_tranche["kotak_gbd_product"] == "SNA-SPARSH"

    # 5C-2. Pure Marathi split outlay-vs-tranche phrasing ("एकूण ₹१२००.०० कोटी तरतुदीपैकी ... ₹३५०.०० कोटी पहिला हप्ता वितरित")
    res_pmrda_mr = extractor.extract(
        {
            "gr_number": "GR-UDD-2026-PMRDA-SPEC-350",
            "department_name": "Urban Development Department",
            "raw_text_mr": (
                "विषय : पुणे महानगर प्रदेश विकास प्राधिकरण (PMRDA) अंतर्गत रिंग रोड टप्पा-१ भूसंपादन व मेट्रो मार्गिकेसाठी "
                "₹१२००.०० कोटी एकूण प्रकल्प मंजुरीपैकी ₹३५०.०० कोटी पहिला हप्ता वितरित करण्याबाबत.\n"
                "१. सदर प्रकल्पासाठी एकूण ₹१२००.०० कोटी तरतुदीपैकी सद्यस्थितीत ₹३५०.०० कोटी निधी तत्काळ "
                "पीएमआरडीएच्या विशेष प्रकल्पीय बँक खात्यात (Escrow Account) वर्ग करण्यास प्रशासकीय व वित्तीय मंजुरी देण्यात येत आहे."
            ),
        }
    )
    assert res_pmrda_mr["total_scheme_outlay_crores"] == pytest.approx(1200.0, abs=1e-2)
    assert res_pmrda_mr["current_sanctioned_release_crores"] == pytest.approx(350.0, abs=1e-2)
    assert "PMRDA" in res_pmrda_mr["pune_region_match"]

    # 5D. Shuddhipatrak Corrigendum -> forces current_sanctioned_release_crores == 0.0
    res_corr = extractor.extract(
        {
            "gr_number": "UDD-2026/SHUDDHI-04",
            "department_name": "Urban Development Department",
            "raw_text_mr": (
                "शुद्धिपत्रक: पुणे स्मार्ट सिटी संदर्भातील दि. १० मार्च रोजीच्या रु. १५०.०० कोटी शासन निर्णयातील "
                "लेखाशीर्ष २२१७-०५०१ ऐवजी २२१७-०५०२ असे वाचावे."
            ),
        }
    )
    assert res_corr["document_type"] == "Corrigendum (Shuddhipatrak)"
    assert res_corr["current_sanctioned_release_crores"] == 0.0
    assert res_corr["financial_events"] == []


# ==============================================================================
# TEST 6: Email Briefing HTML (No `a.gr_id` Crash), Connectivity/Dead-Man Alerts & Resend Payload
# ==============================================================================
def test_6_email_generator_html_alerts_and_resend_payload(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    engine = init_db(mode="production")
    sess = get_session(engine, mode="production")
    try:
        dept = sess.query(Department).filter(Department.code == "UDD").first()
        gr = GRDocument(
            gr_code="2026031988887777",
            gr_number="UDD-2026/CR-99/PUNE",
            gr_date=database._utcnow().date(),
            department_id=dept.id,
            document_type="Fresh Sanction",
            subject_en="Release of ₹120.00 Cr for Pune Metro & PMRDA Escrow",
            total_scheme_outlay_crores=950.0,
            current_sanctioned_release_crores=120.0,
            total_amount_cr=120.0,
            verbatim_financial_proof="पृष्ठ ३: रु. १२०.०० कोटी निधी समर्पित एस्क्रो खात्यात वितरित.",
            proof_page_number=3,
            verification_confidence="High",
            kotak_gbd_product="Escrow/SPV",
            pune_region_match=json.dumps(["PMRDA", "MahaMetro Pune"]),
            pune_relevance_score=98,
            banking_opportunity_score=95,
            source_url="https://gr.maharashtra.gov.in/test-120cr.pdf",
        )
        sess.add(gr)
        sess.flush()

        alert = Alert(
            gr_document_id=gr.id,
            level="RED",
            title="🚨 RED ALERT: ₹120.00 Cr — PMRDA & MahaMetro Escrow",
            summary="Immediate ₹120 Cr release.",
            action_required="Meet PMRDA Commissioner within 24h.",
            recommended_banking_product="Escrow/SPV",
            amount_cr=120.0,
            pune_score=98,
            banking_opportunity_score=95,
            is_pune_lead=True,
        )
        sess.add(alert)

        off = Officer(name="Dr. Suhas Diwase, IAS", cadre="IAS", pune_connection_flag=True, priority_score=95)
        sess.add(off)
        sess.flush()
        sess.add(
            OfficerMovement(
                officer_id=off.id,
                transfer_date=database._utcnow().date(),
                old_designation="Collector, Pune",
                new_designation="Metropolitan Commissioner, PMRDA",
                old_department="Revenue",
                new_department="Urban Development Department",
                old_location="Pune",
                new_location="Pune",
                is_pune_relevant=True,
                officer_priority_score=95,
                action_recommended="Pitch Signatory Transition & Escrow.",
                source_url="https://gr.maharashtra.gov.in/gad-ias-order.pdf",
                source_type="GAD_GR",
            )
        )
        sess.commit()
    finally:
        sess.close()

    ledger_path = tmp_path / "email_test_ledger.json"
    gen = IntelligenceEmailGenerator(mode="production", ledger_path=str(ledger_path))
    briefing = gen.generate_daily_briefing(include_already_emailed=False)

    assert "120.00 Cr" in briefing["html"]
    assert "UDD-2026/CR-99/PUNE" in briefing["html"]
    assert "पृष्ठ ३: रु. १२०.०० कोटी" in briefing["html"]
    assert "Page 3" in briefing["html"]
    assert "Escrow/SPV" in briefing["html"]
    assert "https://gr.maharashtra.gov.in/gad-ias-order.pdf" in briefing["html"]

    # Verify connectivity & dead-man plain-text alerts + Resend HTTPS payload format
    monkeypatch.setenv("RESEND_API_KEY", "re_test_token_xyz")
    monkeypatch.setenv("EMAIL_FROM", "gbd-intel@kotak-alerts.example.com")
    captured_payloads: List[Dict[str, Any]] = []

    def _fake_post(url: str, headers: Dict[str, str], json: Dict[str, Any], timeout: int = 20):
        captured_payloads.append({"url": url, "headers": headers, "json": json})
        resp = MagicMock()
        resp.status_code = 202
        resp.json.return_value = {"id": "re_msg_999"}
        return resp

    monkeypatch.setattr("email_generator.requests.post", _fake_post)

    conn_res = gen.send_connectivity_alert("Tier1 timeout | Tier2 HTTP 502", recipients="ops@example.com")
    assert conn_res["sent"] is True
    assert conn_res["transport"] == "resend"
    assert "SOURCE CONNECTIVITY ALERT" in conn_res["text"]
    assert "Tier1 timeout | Tier2 HTTP 502" in conn_res["text"]

    dead_res = gen.send_dead_man_alert("Workflow run 778899 failed", recipients=["head.gbd@example.com"])
    assert dead_res["sent"] is True
    assert "CRITICAL DEAD-MAN SWITCH ALERT" in dead_res["text"]
    assert "Workflow run 778899 failed" in dead_res["text"]

    assert len(captured_payloads) == 2
    assert captured_payloads[0]["url"] == "https://api.resend.com/emails"
    assert captured_payloads[0]["headers"]["Authorization"] == "Bearer re_test_token_xyz"
    assert captured_payloads[0]["json"]["from"] == "gbd-intel@kotak-alerts.example.com"
    assert captured_payloads[0]["json"]["to"] == ["ops@example.com"]
    assert "html" not in captured_payloads[0]["json"]  # Plain-text alert
    gen.session.close()

    # Also verify CLI `--dead-man-alert` exits 0 without RESEND_API_KEY (preview_file fallback)
    isolated_child_env = {
        **os.environ,
        "RESEND_API_KEY": "",
        "EMAIL_FROM": "",
        "SMTP_HOST": "",
        "SMTP_PASSWORD": "",
        "TURSO_DATABASE_URL": "",
    }
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "email_generator.py"), "--dead-man-alert", "CI smoke test"],
        cwd=str(tmp_path),
        env=isolated_child_env,
        capture_output=True,
        text=True,
        check=True,
    )
    cli_out = json.loads(proc.stdout)
    assert cli_out["sent"] is False
    assert cli_out["transport"] == "preview_file"


# ==============================================================================
# TEST 7: All FastAPI Endpoints & Open Peer-Review Access (No Login Gate)
# ==============================================================================
def test_7_all_fastapi_endpoints_and_open_peer_review(monkeypatch: pytest.MonkeyPatch):
    client = TestClient(app)
    demo_headers = {"X-Kotak-Data-Mode": "demo"}

    # 1. /api/health (open access, no cookie/token needed)
    h_prod = client.get("/api/health")
    assert h_prod.status_code == 200
    assert h_prod.json()["ok"] is True
    assert h_prod.json()["mode"] == "production"

    h_demo = client.get("/api/health", headers=demo_headers)
    assert h_demo.status_code == 200
    assert h_demo.json()["storage"] == "demo_sandbox"

    # 2. /api/intelligence/summary
    summary = client.get("/api/intelligence/summary", headers=demo_headers).json()
    for key in (
        "mode",
        "storage_backend",
        "total_grs_count",
        "total_funds_cr",
        "total_outlay_cr",
        "pune_pipeline_cr",
        "red_alerts_count",
        "orange_alerts_count",
        "officers_tracked_count",
        "schemes_count",
        "avg_confidence_pct",
        "department_breakdown",
    ):
        assert key in summary
    assert len(summary["department_breakdown"]) >= 3

    # 3. /api/intelligence/alerts + PATCH /api/intelligence/alerts/{id}
    alerts_resp = client.get("/api/intelligence/alerts", headers=demo_headers)
    assert alerts_resp.status_code == 200
    alerts_list = alerts_resp.json()
    assert len(alerts_list) >= 4
    target_alert_id = alerts_list[0]["id"]

    patch_resp = client.patch(
        f"/api/intelligence/alerts/{target_alert_id}",
        json={"assigned_to_rm": "Vikram Gokhale (VP Institutional Pune)", "status": "In Progress"},
        headers=demo_headers,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["assigned_to_rm"] == "Vikram Gokhale (VP Institutional Pune)"
    assert patch_resp.json()["status"] == "In Progress"

    # Confirm persistence across subsequent GET
    alerts_after = client.get("/api/intelligence/alerts", headers=demo_headers).json()
    updated = next(a for a in alerts_after if a["id"] == target_alert_id)
    assert updated["assigned_to_rm"] == "Vikram Gokhale (VP Institutional Pune)"

    # 4. /api/intelligence/grs
    grs = client.get("/api/intelligence/grs", headers=demo_headers).json()
    assert len(grs) >= 6
    assert any(g["document_type"] == "Corrigendum (Shuddhipatrak)" and g["current_sanctioned_release_crores"] == 0.0 for g in grs)
    assert all("verbatim_financial_proof" in g and isinstance(g["pune_region_match"], list) for g in grs)

    # 5. /api/intelligence/pune
    pune = client.get("/api/intelligence/pune", headers=demo_headers).json()
    assert pune["total_pune_cr"] > 0.0
    agency_codes = {a["code"] for a in pune["target_agencies"]}
    for expected_code in ("PMC", "PCMC", "PMRDA", "MAHA_METRO_PUNE", "SARTHI_PUNE", "MIDC_HINJAWADI", "MIDC_CHAKAN"):
        assert expected_code in agency_codes

    # 6. /api/intelligence/schemes
    schemes = client.get("/api/intelligence/schemes", headers=demo_headers).json()
    assert len(schemes) >= 4
    assert all("history" in s and len(s["history"]) >= 1 for s in schemes)

    # 7. /api/intelligence/officers
    officers = client.get("/api/intelligence/officers", headers=demo_headers).json()
    assert len(officers) >= 3
    assert all("source_url" in o and "source_type" in o for o in officers)

    # 8. POST /api/intelligence/ai-analyze-custom (JSON text + multipart PDF upload + >20MB 413 check)
    ai_json = client.post(
        "/api/intelligence/ai-analyze-custom",
        json={
            "gr_number": "IND-2026/CHAKAN-77",
            "department": "Industries, Energy & Labour",
            "gr_text": "चाकण व हिंजवडी एमआयडीसी प्रकल्पासाठी एकूण खर्च रु. ५०० कोटी पैकी ₹ ४५.५० कोटी निधी तत्काळ वितरित करण्यात येत आहे.",
        },
    )
    assert ai_json.status_code == 200
    ai_data = ai_json.json()
    assert ai_data["total_scheme_outlay_crores"] == pytest.approx(500.0, abs=1e-2)
    assert ai_data["current_sanctioned_release_crores"] == pytest.approx(45.5, abs=1e-2)
    assert "MIDC Chakan" in ai_data["pune_region_match"]
    assert "MIDC Hinjawadi" in ai_data["pune_region_match"]

    fake_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
    ai_multipart = client.post(
        "/api/intelligence/ai-analyze-custom",
        data={
            "gr_number": "PMC-PDF-2026",
            "department": "Urban Development Department",
            "gr_text": "पुणे महानगरपालिका पाणीपुरवठा योजनेसाठी ₹ ७५.०० लक्ष निधी वितरित.",
        },
        files={"file": ("pmc_order.pdf", fake_pdf, "application/pdf")},
    )
    assert ai_multipart.status_code == 200
    mp_data = ai_multipart.json()
    assert mp_data["current_sanctioned_release_crores"] == pytest.approx(0.75, abs=1e-3)
    assert "PMC" in mp_data["pune_region_match"]

    oversized_pdf = b"%PDF-" + (b"0" * (20 * 1024 * 1024 + 2048))
    ai_too_large = client.post(
        "/api/intelligence/ai-analyze-custom",
        files={"file": ("huge.pdf", oversized_pdf, "application/pdf")},
    )
    assert ai_too_large.status_code == 413

    # 9. /api/intelligence/email-preview & /api/intelligence/email-dispatch
    preview_demo = client.get("/api/intelligence/email-preview", headers=demo_headers)
    assert preview_demo.status_code == 200
    assert "Kotak Mahindra Bank" in preview_demo.json()["html"]

    dispatch_demo = client.post("/api/intelligence/email-dispatch", headers=demo_headers)
    assert dispatch_demo.status_code == 400  # Demo quarantine blocks live email dispatch

    # Fail-closed (503) when TEAM_ACCESS_PASSCODE is unset on production email dispatch
    dispatch_unconfigured = client.post("/api/intelligence/email-dispatch")
    assert dispatch_unconfigured.status_code == 503

    monkeypatch.setenv("TEAM_ACCESS_PASSCODE", "KotakPeerPin2026")
    dispatch_prod = client.post("/api/intelligence/email-dispatch", headers={"X-Kotak-Pin": "KotakPeerPin2026"})
    assert dispatch_prod.status_code == 200
    assert dispatch_prod.json()["sent"] is False
    assert dispatch_prod.json()["transport"] == "preview_file"

    # 10. POST /api/sync-now (Demo block + GitHub Actions workflow_dispatch on Vercel)
    sync_demo = client.post("/api/sync-now", headers=demo_headers)
    assert sync_demo.status_code == 200
    assert sync_demo.json()["status"] == "DemoMode"

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("TEAM_ACCESS_PASSCODE", "KotakPeerPin2026")
    monkeypatch.setenv("GITHUB_WORKFLOW_TOKEN", "ghp_mock_workflow_token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "kotak-gbd/mahagovgr-monitor")

    gh_calls: List[Dict[str, Any]] = []

    def _mock_gh_dispatch(url: str, headers: Dict[str, str], json: Dict[str, Any], timeout: int = 15):
        gh_calls.append({"url": url, "headers": headers, "json": json})
        resp = MagicMock()
        resp.status_code = 204
        return resp

    monkeypatch.setattr("api.index.requests.post", _mock_gh_dispatch)
    sync_prod = client.post("/api/sync-now", headers={"X-Kotak-Pin": "KotakPeerPin2026"})
    assert sync_prod.status_code == 200
    assert sync_prod.json()["status"] == "Dispatched"
    assert sync_prod.json()["worker"] == "github_actions"
    assert gh_calls[0]["url"] == "https://api.github.com/repos/kotak-gbd/mahagovgr-monitor/actions/workflows/daily_run.yml/dispatches"


# ==============================================================================
# TEST 8: Sprint Judge Frictionless Access + TEAM_ACCESS_PASSCODE Gate on Email
# ==============================================================================
def test_8_judge_frictionless_access_and_email_pin_gate(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TEAM_ACCESS_PASSCODE", "KotakActionPin#42")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    client = TestClient(app)
    demo_headers = {"X-Kotak-Data-Mode": "demo"}

    # 1. All 7 dashboard tabs + Demo preview remain 100% open WITHOUT passcode
    for path in (
        "/api/health",
        "/api/auth/session",
        "/api/intelligence/summary",
        "/api/intelligence/alerts",
        "/api/intelligence/grs",
        "/api/intelligence/pune",
        "/api/intelligence/schemes",
        "/api/intelligence/officers",
        "/api/intelligence/email-preview",
    ):
        resp = client.get(path, headers=demo_headers)
        assert resp.status_code == 200, f"Dashboard route {path} should stay open for sprint judges"

    session_info = client.get("/api/auth/session").json()
    assert session_info == {"pin_required": True, "unlocked": False}
    assert client.get("/api/intelligence/summary").json()["gemini_model"] == "gemini-3.8-flash"

    # 2. Live AI Analyzer & RM lead updates remain frictionless for sprint judges WITHOUT passcode
    alerts = client.get("/api/intelligence/alerts", headers=demo_headers).json()
    alert_id = alerts[0]["id"]

    ai_open = client.post(
        "/api/intelligence/ai-analyze-custom",
        json={"gr_text": "पुणे महानगरपालिका ₹ २५.०० कोटी वितरित."},
    )
    assert ai_open.status_code == 200
    assert ai_open.json()["current_sanctioned_release_crores"] == pytest.approx(25.0, abs=1e-2)

    patch_open = client.patch(
        f"/api/intelligence/alerts/{alert_id}",
        json={"assigned_to_rm": "Judge Test RM"},
        headers=demo_headers,
    )
    assert patch_open.status_code == 200
    assert client.post("/api/sync-now", headers=demo_headers).status_code == 200

    # 3. Outbound email dispatch (/api/send-email & /api/intelligence/email-dispatch) IS gated behind PIN
    assert client.post("/api/send-email").status_code == 401
    assert client.post("/api/intelligence/email-dispatch").status_code == 401

    # 4. Wrong PIN rejected with 401; right PIN sets HttpOnly signed session cookie
    bad_unlock = client.post("/api/auth/unlock", json={"passcode": "wrong-pin"})
    assert bad_unlock.status_code == 401

    ok_unlock = client.post("/api/auth/unlock", json={"passcode": "KotakActionPin#42"})
    assert ok_unlock.status_code == 200
    assert ok_unlock.json() == {"unlocked": True, "pin_required": True}
    assert "kotak_gbd_action_session" in ok_unlock.cookies
    assert "httponly" in ok_unlock.headers.get("set-cookie", "").lower()

    # 5. With signed HttpOnly cookie, /api/send-email succeeds; logout re-locks email dispatch
    email_ok = client.post("/api/send-email")
    assert email_ok.status_code == 200
    assert email_ok.json()["transport"] == "preview_file"

    client.post("/api/auth/logout")
    assert client.post("/api/send-email").status_code == 401


# ==============================================================================
# TEST 9: Dual-Mode Vertex AI (`geminisprints26pnq-4824`) + API Key Fallback
# ==============================================================================
def test_9_vertex_ai_dual_mode_and_cloud_run_health(monkeypatch: pytest.MonkeyPatch):
    import ai_extractor

    init_calls: List[Dict[str, Any]] = []

    class DummyClient:
        def __init__(self, **kwargs: Any):
            init_calls.append(kwargs)
            self.models = MagicMock()
            self.models.list.return_value = []

    monkeypatch.setattr(ai_extractor.genai, "Client", DummyClient)

    # 1. Vertex AI mode (`GOOGLE_GENAI_USE_VERTEXAI=true` + `GOOGLE_CLOUD_PROJECT=geminisprints26pnq-4824`)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "geminisprints26pnq-4824")
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    ext_vertex = GRExtractor()
    assert ext_vertex.use_vertex is True
    assert ext_vertex.model_name == "gemini-3.8-flash"
    assert GRExtractor.configured_auth_backend() == "vertex_ai"
    assert init_calls[0]["vertexai"] is True
    assert init_calls[0]["project"] == "geminisprints26pnq-4824"
    assert init_calls[0]["location"] == "global"

    # Also verify GOOGLE_GENAI_USE_ENTERPRISE=true alias
    init_calls.clear()
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    ext_ent = GRExtractor()
    assert ext_ent.use_vertex is True
    assert init_calls[0]["vertexai"] is True
    assert init_calls[0]["project"] == "geminisprints26pnq-4824"

    # 2. Cloud Run /api/health reports region asia-south1 + vertex_ai + geminisprints26pnq-4824
    monkeypatch.setenv("K_SERVICE", "kotak-maha-gbd-monitor")
    monkeypatch.setenv("CLOUD_RUN_REGION", "asia-south1")
    h_run = TestClient(app).get("/api/health").json()
    assert h_run["region"] == "asia-south1"
    assert h_run["ai_backend"] == "vertex_ai"
    assert h_run["gcp_project"] == "geminisprints26pnq-4824"
    assert h_run["gemini_model"] == "gemini-3.8-flash"

    # 3. Smooth fallback to GEMINI_API_KEY when Vertex mode is off
    init_calls.clear()
    monkeypatch.delenv("GOOGLE_GENAI_USE_ENTERPRISE", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "mock-gemini-key-123456")

    ext_key = GRExtractor()
    assert ext_key.use_vertex is False
    assert GRExtractor.configured_auth_backend() == "gemini_api_key"
    assert init_calls[0]["api_key"] == "mock-gemini-key-123456"
    assert "vertexai" not in init_calls[0]


# ==============================================================================
# TEST 10: SSRF Metadata/Private-IP Block, Email PII Masking, Roster Guard & Rate Limit
# ==============================================================================
def test_10_ssrf_email_masking_roster_guard_and_rate_limit(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TEAM_ACCESS_PASSCODE", "SprintGuard#2026")
    monkeypatch.setenv("RECIPIENT_EMAILS", "private.lead@example.org,personal.inbox@example.net")
    client = TestClient(app)

    # 1. SSRF blocking against GCP metadata server, private RFC1918 IPs, loopback aliases, and integer IPs
    for malicious_url in (
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal.pdf",
        "http://192.168.1.5/secret.pdf",
        "http://127.0.0.2/admin.pdf",
        "http://2130706433/decimal-loopback.pdf",
    ):
        resp = client.post("/api/intelligence/ai-analyze-custom", json={"pdf_url": malicious_url})
        assert resp.status_code == 400, f"Expected SSRF block (400) for {malicious_url}, got {resp.status_code}"

    # 2. Email recipient PII masking when unauthenticated vs. unlocked
    locked_preview = client.get("/api/intelligence/email-preview").json()
    assert "private.lead@example.org" not in locked_preview["recipient"]
    assert "personal.inbox@example.net" not in locked_preview["html"]
    assert "Configured GBD Distribution List" in locked_preview["recipient"]

    client.post("/api/auth/unlock", json={"passcode": "SprintGuard#2026"})
    unlocked_preview = client.get("/api/intelligence/email-preview").json()
    assert "private.lead@example.org" in unlocked_preview["recipient"]
    client.post("/api/auth/logout")

    # 3. Production alert mutations require PIN (both RM and status), while Demo stays open
    engine = init_db(mode="production")
    sess = get_session(engine, mode="production")
    dept = sess.query(Department).first()
    gr = GRDocument(
        gr_code="2026122099990001",
        gr_number="UDD-2026-GUARD-01",
        gr_date=database._utcnow().date(),
        department_id=dept.id,
        subject_en="PMRDA Ring Road Sanction",
        current_sanctioned_release_crores=25.0,
        total_amount_cr=25.0,
    )
    sess.add(gr)
    sess.flush()
    al = Alert(
        gr_document_id=gr.id,
        level="RED",
        title="PMRDA Lead",
        summary="Test lead",
        action_required="Contact PMRDA",
        amount_cr=25.0,
    )
    sess.add(al)
    sess.commit()
    prod_alert_id = al.id
    sess.close()

    unauth_rm = client.patch(
        f"/api/intelligence/alerts/{prod_alert_id}",
        json={"assigned_to_rm": "Pooja Kulkarni (Senior RM PMRDA)"},
    )
    assert unauth_rm.status_code == 401

    unauth_status = client.patch(
        f"/api/intelligence/alerts/{prod_alert_id}",
        json={"status": "Closed"},
    )
    assert unauth_status.status_code == 401

    pin_hdr = {"X-Kotak-Pin": "SprintGuard#2026"}
    roster_ok = client.patch(
        f"/api/intelligence/alerts/{prod_alert_id}",
        json={"assigned_to_rm": "Pooja Kulkarni (Senior RM PMRDA)", "status": "In Progress"},
        headers=pin_hdr,
    )
    assert roster_ok.status_code == 200
    assert roster_ok.json()["status"] == "In Progress"

    vandal_blocked = client.patch(
        f"/api/intelligence/alerts/{prod_alert_id}",
        json={"assigned_to_rm": "DEFACED BY BOT"},
        headers=pin_hdr,
    )
    assert vandal_blocked.status_code == 400

    # 4. Per-IP sliding-window rate limit returns 429 after 12 AI calls/min
    api_index._RATE_BUCKETS.clear()
    statuses = [
        client.post("/api/intelligence/ai-analyze-custom", json={"gr_text": "पुणे मनपा ₹ १० कोटी वितरित."}).status_code
        for _ in range(13)
    ]
    assert statuses[:12] == [200] * 12
    assert statuses[12] == 429


# ==============================================================================
# TEST 11: Nov 1+ Backfill Window, Historical Email Archive & Incremental Watermark
# ==============================================================================
def test_11_date_range_backfill_and_incremental_watermark_dedup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    import datetime as dt
    from ingestion import _in_date_window

    today = dt.date.today()
    yesterday_iso = (today - dt.timedelta(days=1)).isoformat()
    today_iso = today.isoformat()
    ledger_file = tmp_path / "incremental_ledger.json"

    catalog = [
        {
            "gr_code": "2026102511110001",
            "gr_number": "UDD-OCT-OLD",
            "gr_date": "2026-10-25",
            "department_code": "UDD",
            "department_name": "Urban Development Department",
            "subject_en": "October sanction of ₹30.00 Crore to PMC",
            "raw_text_en": "Sanctioned release of ₹30.00 Crore to PMC Pune.",
            "source_url": "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/2026102511110001.pdf",
            "pdf_sha256": "sha-oct-1",
        },
        {
            "gr_code": "2026110511110002",
            "gr_number": "UDD-NOV-05",
            "gr_date": "2026-11-05",
            "department_code": "UDD",
            "department_name": "Urban Development Department",
            "subject_en": "November sanction of ₹40.00 Crore to PMRDA Pune",
            "raw_text_en": "Immediate release of ₹40.00 Crore to PMRDA Pune Escrow.",
            "source_url": "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/2026110511110002.pdf",
            "pdf_sha256": "sha-nov-2",
        },
        {
            "gr_code": "2026112211110003",
            "gr_number": "SJD-NOV-22",
            "gr_date": "2026-11-22",
            "department_code": "SJD",
            "department_name": "Social Justice & Special Assistance",
            "subject_en": "November scholarship release of ₹18.00 Crore to SARTHI Pune",
            "raw_text_en": "Immediate release of ₹18.00 Crore to SARTHI Pune.",
            "source_url": "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/2026112211110003.pdf",
            "pdf_sha256": "sha-nov-3",
        },
    ]

    captured_calls: List[Dict[str, Any]] = []
    extract_calls = {"count": 0}
    orig_extract = GRExtractor.extract

    def _spy_extract(self, gr_record, pdf_bytes=None):
        extract_calls["count"] += 1
        return orig_extract(self, gr_record, pdf_bytes=pdf_bytes)

    monkeypatch.setattr(GRExtractor, "extract", _spy_extract)

    def _mock_windowed_fetch(
        last_commit_hash=None,
        max_items=25,
        allow_playwright=True,
        since_date=None,
        until_date=None,
        exclude_codes=None,
        financial_only=False,
    ):
        skip = set(exclude_codes or set())
        captured_calls.append({"since_date": since_date, "until_date": until_date, "excluded_count": len(skip)})
        matched = [
            dict(r)
            for r in catalog
            if _in_date_window(r["gr_date"], since_date, until_date) and r["gr_code"] not in skip
        ]
        return matched[:max_items], "sha-nov-backfill", "tier2_orgpedia", None

    proc = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    monkeypatch.setattr(proc.ingestion_source, "fetch_latest_updates", _mock_windowed_fetch)
    monkeypatch.setattr(proc.ingestion_source, "fetch_mahaias_transfer_notices", lambda **kw: ([], None))

    # 1. Run backfill from Nov 1 (`2026-11-01`): Oct 25 excluded, 2 Nov GRs ingested & archived for email
    backfill_res = proc.run_daily_pipeline(
        max_items=100,
        allow_playwright=False,
        since_date="2026-11-01",
        archive_historical_emails=True,
        ledger_path=str(ledger_file),
    )
    assert backfill_res["grs_processed"] == 2
    assert backfill_res["archived_historical_emails"] == 2
    assert extract_calls["count"] == 2
    assert proc.session.query(GRDocument).count() == 2

    # Morning email cron right after backfill -> 0 historical November emails spammed!
    email_gen = IntelligenceEmailGenerator(mode="production", ledger_path=str(ledger_file))
    briefing_after_backfill = email_gen.generate_daily_briefing(include_already_emailed=False)
    assert briefing_after_backfill["included_gr_codes"] == []

    # 2. Next execution with NO flags -> automatically runs incrementally (`today - 1 day`) with 2 codes excluded
    inc_noop = proc.run_daily_pipeline(allow_playwright=False, ledger_path=str(ledger_file))
    assert inc_noop["since_date"] == yesterday_iso
    assert captured_calls[-1]["excluded_count"] == 2
    assert inc_noop["grs_processed"] == 0
    assert extract_calls["count"] == 2  # Zero duplicate Gemini calls

    # 3. Simulate a 3-day weekend/outage gap + 1 brand-new incremental GR arriving today
    last_run_row = proc.session.query(DailyRun).order_by(DailyRun.id.desc()).first()
    last_run_row.run_date = today - dt.timedelta(days=3)
    proc.session.commit()

    catalog.append(
        {
            "gr_code": "2026122011110099",
            "gr_number": "UDD-TODAY-NEW",
            "gr_date": today_iso,
            "department_code": "UDD",
            "department_name": "Urban Development Department",
            "subject_en": "Fresh today sanction of ₹60.00 Crore to PCMC Pune",
            "raw_text_en": "Immediate release of ₹60.00 Crore to PCMC Pune.",
            "source_url": "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/2026122011110099.pdf",
            "pdf_sha256": "sha-today-99",
        }
    )

    inc_delta = proc.run_daily_pipeline(allow_playwright=False, ledger_path=str(ledger_file))
    assert inc_delta["since_date"] == (today - dt.timedelta(days=4)).isoformat()
    assert inc_delta["grs_processed"] == 1
    assert extract_calls["count"] == 3  # Only the 1 new GR extracted!
    assert proc.session.query(GRDocument).count() == 3

    # Morning email ONLY includes the 1 brand-new incremental GR (`2026122011110099`), never November rows
    fresh_briefing = email_gen.generate_daily_briefing(include_already_emailed=False)
    assert fresh_briefing["included_gr_codes"] == ["2026122011110099"]
    email_gen.session.close()
    proc.session.close()


# ==============================================================================
# TEST 12: Turso Hrana Interactive Transaction Baton & Rollback Atomicity
# ==============================================================================
def test_12_turso_http_atomic_transaction_baton_rollback():
    recorded: List[Dict[str, Any]] = []

    def _tx_transport(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        recorded.append({"url": url, "payload": payload})
        reqs = payload["requests"]
        results = []
        for r in reqs:
            if r["type"] == "close":
                results.append({"type": "ok", "response": {"type": "close"}})
            else:
                results.append(
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {"cols": [], "rows": [], "affected_row_count": 1, "last_insert_rowid": "7"},
                        },
                    }
                )
        has_close = any(r["type"] == "close" for r in reqs)
        return {
            "baton": None if has_close else f"baton-step-{len(recorded)}",
            "base_url": None if has_close else "https://sticky-node-1.turso.io",
            "results": results,
        }

    conn = turso_http.connect(
        "libsql://mahagov-aiworld.aws-ap-south-1.turso.io",
        auth_token="test-tok",
        transport=_tx_transport,
        transactional=True,
    )
    cur = conn.cursor()
    # Read outside transaction stays 1-roundtrip stateless with close
    cur.execute("SELECT 1")
    assert recorded[0]["payload"]["requests"][-1] == {"type": "close"}

    # First DML auto-pipelines BEGIN without closing stream
    cur.execute("INSERT INTO gr_documents (gr_code) VALUES (?)", ("TX-001",))
    assert [r["stmt"]["sql"] for r in recorded[1]["payload"]["requests"]] == [
        "BEGIN",
        "INSERT INTO gr_documents (gr_code) VALUES (?)",
    ]
    assert "baton" not in recorded[1]["payload"]

    # Second DML reuses sticky base_url + baton
    cur.execute("DELETE FROM financial_events WHERE gr_document_id = ?", (7,))
    assert recorded[2]["url"] == "https://sticky-node-1.turso.io/v2/pipeline"
    assert recorded[2]["payload"]["baton"] == "baton-step-2"

    # Rollback sends ROLLBACK + close on sticky stream
    conn.rollback()
    assert recorded[3]["url"] == "https://sticky-node-1.turso.io/v2/pipeline"
    assert recorded[3]["payload"]["baton"] == "baton-step-3"
    assert recorded[3]["payload"]["requests"] == [
        {"type": "execute", "stmt": {"sql": "ROLLBACK"}},
        {"type": "close"},
    ]
    conn.close()


# ==============================================================================
# TEST 13: Proxy IP Anti-Spoofing, Corrupt PDF Reject & Recipient Relay Lockdown
# ==============================================================================
def test_13_proxy_ip_spoofing_corrupt_pdf_and_recipient_lockdown(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("K_SERVICE", "kotak-maha-gbd-monitor")
    monkeypatch.setenv("TEAM_ACCESS_PASSCODE", "LockdownPin#99")
    monkeypatch.setenv("RESEND_API_KEY", "re_mock_lockdown")
    monkeypatch.setenv("RECIPIENT_EMAILS", "authorized.team@example.com")
    api_index._RATE_BUCKETS.clear()

    client = TestClient(app)

    # 1. Corrupt non-PDF upload rejected with HTTP 400
    bad_pdf = client.post(
        "/api/intelligence/ai-analyze-custom",
        files={"file": ("not_a_pdf.pdf", b"<html>not a pdf</html>", "application/pdf")},
    )
    assert bad_pdf.status_code == 400
    assert "%PDF" in bad_pdf.json()["detail"]

    # 2. Rotating leftmost X-Forwarded-For values CANNOT bypass Cloud Run rate limit
    api_index._RATE_BUCKETS.clear()
    codes = []
    for i in range(13):
        # Google Front End appends `<real_client_ip>, <gfe_ip>` after caller's spoofed header
        spoofed_xff = f"198.51.100.{i + 1}, 203.0.113.50, 35.191.0.1"
        r = client.post(
            "/api/intelligence/ai-analyze-custom",
            headers={"X-Forwarded-For": spoofed_xff},
            json={"gr_text": "पुणे मनपा ₹ १० कोटी वितरित."},
        )
        codes.append(r.status_code)
    assert codes[:12] == [200] * 12
    assert codes[12] == 429

    # 3. /api/send-email ignores caller-supplied `recipients` override in JSON body
    sent_to: List[Any] = []

    def _capture_resend(url: str, headers: Dict[str, str], json: Dict[str, Any], timeout: int = 20):
        sent_to.append(json.get("to"))
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"id": "re_safe_1"}
        return resp

    monkeypatch.setattr("email_generator.requests.post", _capture_resend)
    send_res = client.post(
        "/api/send-email",
        headers={"X-Kotak-Pin": "LockdownPin#99"},
        json={"recipients": ["attacker@evil.example"], "recipient": "attacker2@evil.example"},
    )
    assert send_res.status_code == 200
    assert sent_to == [["authorized.team@example.com"]]


# ==============================================================================
# TEST 14: Work-Selection Pre-Approval Guardrail, MIDC Disambiguation & Scheme Cap
# ==============================================================================
def test_14_work_selection_guardrail_midc_disambiguation_and_scheme_cap():
    extractor = GRExtractor(api_key="", config_path=str(ROOT_DIR / "config.yaml"))

    # 1. Planning Dept `विकास कामांची निवड` without disbursement -> Administrative Approval, 0.0 Cr release
    res_plan = extractor.extract(
        {
            "gr_number": "PLN-2026/MLA-WORK-11",
            "department_name": "Planning Department",
            "raw_text_mr": (
                "आमदार स्थानिक विकास कार्यक्रमांतर्गत रु. १५.०० कोटी रकमेच्या विकास कामांची निवड करण्याबाबत "
                "व जिल्हाधिकाऱ्यांना प्रशासकीय मान्यता देण्याचे अधिकार."
            ),
        }
    )
    assert res_plan["document_type"] == "Administrative Approval"
    assert res_plan["current_sanctioned_release_crores"] == 0.0
    assert res_plan["total_scheme_outlay_crores"] == pytest.approx(15.0, abs=1e-2)

    # 2. Talegaon Dabhade Municipal Council is NOT mis-tagged as `MIDC Talegaon`
    res_muni = extractor.extract(
        {
            "gr_number": "UDD-2026/TALEGAON-MUNI",
            "department_name": "Urban Development Department",
            "raw_text_en": (
                "Sanctioned immediate grant release of ₹12.00 Crore to Talegaon Dabhade Municipal Council "
                "in Pune District for urban water supply pipeline."
            ),
        }
    )
    assert "MIDC Talegaon" not in res_muni["pune_region_match"]
    assert res_muni["pune_score"] >= 80
    assert res_muni["current_sanctioned_release_crores"] == pytest.approx(12.0, abs=1e-2)

    # 3. Canonical Scheme tracking guarantees Total Outlay >= Released YTD across multi-GR tranches
    proc = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    for idx, rel in enumerate((60.0, 75.0), start=1):
        raw = {
            "gr_code": f"202612208888000{idx}",
            "gr_number": f"UDD-SCH-CAP-{idx}",
            "gr_date": "2026-12-15",
            "department_code": "UDD",
            "department_name": "Urban Development Department",
            "subject_en": f"Tranche {idx} release of ₹{rel} Cr",
        }
        ext = {
            "department": "Urban Development Department",
            "gr_number": raw["gr_number"],
            "gr_date": "2026-12-15",
            "subject": raw["subject_en"],
            "document_type": "Tranche Release",
            "new_scheme": idx == 1,
            "scheme_name": "Maharashtra Urban Renewal Mission",
            "total_scheme_outlay_crores": 100.0,
            "current_sanctioned_release_crores": rel,
            "verbatim_financial_proof": f"Released ₹{rel} Cr",
            "verification_confidence": "High",
            "kotak_gbd_product": "Single Nodal Account",
            "pune_region_match": ["PMC"],
            "financial_events": [{"amount_cr": rel, "type": "fund_release", "agency": "PMC"}],
            "pune_score": 95,
            "fund_flow_score": 85,
            "banking_opportunity_score": 90,
            "confidence": 0.95,
            "reasoning": {"fact": "Fact", "inference": "Inf", "prediction": "Pred"},
        }
        proc._save_gr_and_score(raw, ext, raw["gr_code"], f"sha-{idx}", "commit-1")

    from database import Scheme

    sch = proc.session.query(Scheme).filter(Scheme.name_en == "Maharashtra Urban Renewal Mission").one()
    assert sch.current_fy_released_cr == pytest.approx(135.0, abs=1e-2)
    assert sch.total_allocation_cr >= sch.current_fy_released_cr
    proc.session.close()


# ==============================================================================
# TEST 15: MahaIAS Transfer Parser & Official JSON Pipeline Regression Suite
# ==============================================================================
_DEC_29_2026_TEXT = """Transfer order  dated 29.12.2026
1. Shri Santosh Kumar (IAS:RR:1994) Additional Chief Secretary (and Officer on Special Duty (Appeals)) Revenue & Forest Department. MUMBAI has been posted as Additional Chief Secretary and Development Commissioner, Planning Department, MUMBAI.
2. Smt. Anshu Sinha (IAS:RR:1999) has been posted as Principal Secretary (Expenditure), Finance Department, MUMBAI.
3. Shri Vijay Balkrishna Waghmare (IAS:RR:2004) Secretary to GOM, Tribal Development Department, MUMBAI has been posted as Secretary (Reforms) Finance Department, MUMBAI.
4. Shri Anilkumar Khanderao Pawar (IAS:SCS:2014) has been posted as Member Secretary, Rest of Maharashtra Statutory Board, Mumbai.
5. Shri Vijaysingh Shankarrao Deshmukh (IAS:SCS:2016) has been posted as Managing Director, Haffkine Bio-Pharma Corporation, Mumbai.
6. Shri Shubham Gupta (IAS:RR:2019) Change the order dated 03.12.2026 and has been posted as Additional Project Director, DAKSHA, Mumbai.
7. Smt. Yashni Nagarajan (IAS:RR:2020) Chief Executive Officer Z.P., SATARA has been posted as Municipal Commissioner, Solapur Municipal Corporation, SOLAPUR.
8. Shri. Amol Abhiman Yadav (Appointment by Promotion, DoPT Notification dated 17.12.2026) Chairman, District Caste Validity Committee, Pune has been posted as Chief Officer, Mumbai Building Repairs and Reconstruction Board, Mumbai.
9. Shri. Ajay Subhash More (Appointment by Promotion, DoPT Notification dated 17.12.2026) Additional Divisional Commissioner, Nashik Division, Nashik has been posted as Managing Director, Maharashtra Petrochemicals Corporation Limited, Navi Mumbai.
10. Smt. Pradnya Bade-Misal (Appointment by Promotion, DoPT Notification dated 17.12.2026) Chairman, District Caste Validity Committee, Nashik has been posted as Managing Director, Mah.State Tribal Development Corporation, Nashik.
11. Smt. Farogh Gulam Rasool Mukadam (Appointment by Promotion, DoPT Notification dated 17.12.2026) Additional Divisional Commissioner (General), Konkan Division, Mumbai has been posted as Chief Executive Officer, MMRSRA, Thane.
12. Shri. Prakash Nathu Ahirrao (Appointment by Promotion, DoPT Notification dated 17.12.2026) Chairman, District Caste Validity Committee, Dharashiv has been posted as Chief Executive Officer, Mahtma Phule Jivandai Arogya Yojna Society, Mumbai.
13. Dr. Navnath Mukan Jare (Appointment by Promotion, DoPT Notification dated 17.12.2026) Joint Secretary to Deputy Chief Minister (Smt.Sunetra Pawar), Mantralaya, Mumbai has been posted as Joint Secretary to Deputy Chief Minister (Smt. Sunetra Pawar), Mantralaya, Mumbai.
14. Shri. Jitendra Sitaram Wagh (Appointment by Promotion, DoPT Notification dated 17.12.2026) Additional Divisional Commissioner (Revenue), Nashik Division, Nashik has been posted as Municipal Commissioner, Bhiwandi-Nijampur Municipal Corporation, Bhiwandi.
15. Shri. Jitendra Sahebrao Kakuste (Appointment by Promotion, DoPT Notification dated 17.12.2026) Chairman, District Caste Validity Committee, Akola has been posted as Managing Director, SICOM, Mumbai.
16. Shri. Pravin Chudaman Mahajan (Appointment by Promotion, DoPT Notification dated 17.12.2026) Private Secretary to Minister of Revenue, Mantralaya, Mumbai has been posted as Joint Secretary, Revenue Department, Mantralaya, Mumbai.
17. Smt. Vidyut Ashok Varkhedkar (Appointment by Promotion, DoPT Notification dated 17.12.2026) Joint Secretary to Chief Minister office, Mantralaya, Mumbai has been posted as Chief Executive Officer, Zilla Parishad, Satara.
18. Shri. Ravindra Pralhadrao Dhurjad (Appointment by Promotion, DoPT Notification dated 17.12.2026) Director (Disaster Management), Disaster Management, Revenue & Forest Department, Mumbai has been posted as Director (Disaster Management), Disaster Management, Revenue & Forest Department, Mumbai.
19. Smt. Poonam Vijay Mehta (Appointment by Promotion, DoPT Notification dated 17.12.2026) Additional Commissioner, PMRDA, Pune has been posted as State Project Director, Samgra Siksha Abhiyan, Mumbai.
20. Dr. Swati Kiransinh Deshmukh-Patil (Appointment by Promotion, DoPT Notification dated 17.12.2026) Additional Divisional Commissioner (Revenue), Pune Division, Pune has been posted as Managing Director, SARATHI, Pune.
21. Shri. Dipak Vasant Kshirsagar (Appointment by Promotion, DoPT Notification dated 17.12.2026) Chairman, District Caste Validity Committee, Chandrapur has been posted as Chief Executive Officer, Zilla Parishad, Parbhani.
"""

_DEC_03_2026_TEXT = (
    "Transfer order  dated 03.12.2026\r\n"
    "1.\t\tSmt. Ashima Mittal (IAS:RR:2018) Collector, Jalna has been posted as Collector, Mumbai City.\r\n\r\n"
    "2.\t\tShri Anmol Sagar (IAS:RR:2019) Municipal Commissioner, Bhiwandi-Nijampur Municipal Corporation, Bhiwandi has been posted as Collector, Jalna.\r\n"
)


def test_parse_mahaias_29_dec_2026_all_21_officers():
    items = GRExtractor._parse_mahaias_notice_text(_DEC_29_2026_TEXT)
    assert len(items) == 21
    by_name = {i["officer_name"]: i for i in items}

    assert by_name["Shri Santosh Kumar"]["batch_year"] == 1994
    assert by_name["Smt Anshu Sinha"]["old_designation"] == ""
    assert by_name["Shri Anilkumar Khanderao Pawar"]["batch_year"] == 2014
    assert by_name["Shri Shubham Gupta"]["batch_year"] == 2019
    assert "DAKSHA" in by_name["Shri Shubham Gupta"]["new_designation"]
    assert by_name["Smt Yashni Nagarajan"]["new_location"] == "Solapur"
    # Hyphenated surnames preserved
    assert "Smt Pradnya Bade-Misal" in by_name
    assert "Dr Swati Kiransinh Deshmukh-Patil" in by_name
    # DoPT promotions have no batch_year and keep Pune flag for outgoing & incoming Pune posts
    assert by_name["Shri Amol Abhiman Yadav"]["batch_year"] is None
    assert by_name["Shri Amol Abhiman Yadav"]["is_pune_relevant"] is True
    assert by_name["Smt Poonam Vijay Mehta"]["is_pune_relevant"] is True
    assert by_name["Dr Swati Kiransinh Deshmukh-Patil"]["is_pune_relevant"] is True
    assert by_name["Shri Santosh Kumar"]["is_pune_relevant"] is False
    # Same-post retentions flagged (#13 and #18)
    assert "retained in same post" in by_name["Dr Navnath Mukan Jare"]["action_recommended"].lower()
    assert "retained in same post" in by_name["Shri Ravindra Pralhadrao Dhurjad"]["action_recommended"].lower()
    # Tab-delimited 03.12.2026 format
    dec3 = GRExtractor._parse_mahaias_notice_text(_DEC_03_2026_TEXT)
    assert len(dec3) == 2
    assert dec3[0]["transfer_date"] == "2026-12-03"
    assert dec3[0]["batch_year"] == 2018
    # Bracketed Chief Secretary format (`1) Smt.Name [IAS:MH:1992] ... Posted / appointed as ...`)
    cs_txt = "1) Smt.Manisha Patankar-Mhaiskar  [IAS:MH:1992], Additional Chief Secretary (Home), Home Department, Mantralaya, Mumbai has been Posted / appointed as Chief Secretary, Government of Maharashtra, Mantralaya, Mumbai in place of Shri Rajesh Aggarwal."
    cs = GRExtractor._parse_mahaias_notice_text(cs_txt, fallback_date="2026-11-30")
    assert len(cs) == 1
    assert cs[0]["officer_name"] == "Smt Manisha Patankar-Mhaiskar"
    assert cs[0]["batch_year"] == 1992
    assert cs[0]["new_designation"] == "Chief Secretary, Government of Maharashtra, Mantralaya, Mumbai"


def test_mahaias_ingestion_dedup_and_source_upgrade(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"date": "03/12/2026", "title": "IAS Transfer order information dated 03.12.2026", "details": _DEC_03_2026_TEXT, "transferpdf": "", "noticepdf": ""},
        {"date": "29/12/2026", "title": "IAS Transfer order information dated 29.12.2026", "details": _DEC_29_2026_TEXT, "transferpdf": "", "noticepdf": ""},
    ]
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = payload
    monkeypatch.setattr("ingestion.requests.get", lambda *a, **kw: mock_resp)

    proc = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    # Seed a lower-priority grounded row with punctuation drift ("Shri. Santosh Kumar")
    proc._save_officer_transfers_from_extraction(
        transfers=[{
            "officer_name": "Shri. Santosh Kumar, IAS",
            "cadre": "IAS",
            "new_designation": "Additional Chief Secretary and Development Commissioner, Planning Department, MUMBAI",
            "transfer_date": "2026-12-29",
            "source_url": "https://news.example/rumor",
            "source_type": "Google_Search_Grounded",
        }],
        source_url="https://news.example/rumor",
        source_type="Google_Search_Grounded",
        fallback_date=database.ist_today(),
    )

    saved_1, err_1 = proc._ingest_mahaias_transfers(since_date="2026-12-01", until_date="2026-12-31")
    saved_2, err_2 = proc._ingest_mahaias_transfers(since_date="2026-12-01", until_date="2026-12-31")
    assert err_1 is None and err_2 is None
    assert saved_1 == 22  # 23 total minus the 1 upgraded Shri Santosh Kumar row
    assert saved_2 == 0
    assert proc.session.query(OfficerMovement).count() == 23
    assert proc.session.query(Officer).filter(Officer.name.like("%Santosh Kumar%")).count() == 1
    sk = proc.session.query(Officer).filter(Officer.name == "Shri Santosh Kumar").one()
    sk_mv = proc.session.query(OfficerMovement).filter(OfficerMovement.officer_id == sk.id).one()
    assert sk_mv.source_type == "MahaIAS_GAD"
    assert "mahaias.maharashtra.gov.in" in sk_mv.source_url
    proc.session.close()


def test_email_sends_on_transfer_only_day_without_truncating_21(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    proc = GRProcessor(config_path=str(ROOT_DIR / "config.yaml"), mode="production")
    items = GRExtractor._parse_mahaias_notice_text(_DEC_29_2026_TEXT)
    proc._save_officer_transfers_from_extraction(
        transfers=items,
        source_url="https://mahaias.maharashtra.gov.in/mahaias/public/notification",
        source_type="MahaIAS_GAD",
        fallback_date=database.ist_today(),
    )
    proc.session.close()

    emailer = IntelligenceEmailGenerator(mode="production", ledger_path=str(tmp_path / "test_ledger.json"))
    sent_calls: List[Dict[str, Any]] = []

    def _fake_dispatch(subject: str, html: str, text: str, recipients=None):
        sent_calls.append({"subject": subject, "html": html})
        return {"sent": True, "transport": "resend", "message": "mocked"}

    monkeypatch.setattr(emailer, "_dispatch_message", _fake_dispatch)
    res1 = emailer.send_email(only_unemailed=True)
    res2 = emailer.send_email(only_unemailed=True)
    assert res1["sent"] is True
    assert res2["sent"] is False and res2["skipped"] is True
    assert len(sent_calls) == 1
    # All 21 officers must appear in the HTML (no silent [:8] truncation)
    for item in items:
        assert item["officer_name"] in sent_calls[0]["html"]


def test_is_ias_transfer_does_not_zero_land_transfer_gr():
    ext = GRExtractor(api_key="", config_path=str(ROOT_DIR / "config.yaml"))
    res = ext.extract({
        "gr_code": "202612231716550327",
        "gr_number": "RFD-LAND-168",
        "gr_date": "2026-12-23",
        "department_name": "Revenue & Forest Department",
        "subject_en": "Transfer of 168.25 hectares of land to Municipal Commissioner with ₹12.50 Cr compensation released",
        "raw_text_en": "Sanction for transfer of land measuring 168.25 hectares to Municipal Commissioner. Funds of ₹12.50 Cr are hereby released immediately.",
    })
    assert res["document_type"] != "IAS/Officer Transfer"
    assert res["current_sanctioned_release_crores"] == pytest.approx(12.5, abs=1e-2)


def test_grounded_citation_matching_no_surname_collision(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENABLE_GROUNDED_IAS_SEARCH", "true")
    ext = GRExtractor(api_key="", config_path=str(ROOT_DIR / "config.yaml"))

    fake_cand = MagicMock()
    chunk = MagicMock()
    chunk.web.uri = "https://example.gov.in/santosh-kumar-order"
    sup = MagicMock()
    sup.segment.text = "Shri Santosh Kumar posted as ACS Planning"
    sup.grounding_chunk_indices = [0]
    fake_cand.grounding_metadata.grounding_chunks = [chunk]
    fake_cand.grounding_metadata.grounding_supports = [sup]

    fake_resp = MagicMock()
    fake_resp.candidates = [fake_cand]
    fake_resp.text = json.dumps([
        {
            "officer_name": "Shri Rajesh Kumar",
            "cadre": "IAS",
            "new_designation": "Secretary Finance",
            "new_location": "Mumbai",
            "source_url": "https://ungrounded.example/fake",
        },
        {
            "officer_name": "Shri Santosh Kumar",
            "cadre": "IAS",
            "new_designation": "ACS Planning",
            "new_location": "Mumbai",
            "source_url": "",
        },
    ])
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_resp
    ext.client = fake_client

    items, err = ext.fetch_grounded_ias_transfers()
    assert err is None
    assert [i["officer_name"] for i in items] == ["Shri Santosh Kumar"]
    assert items[0]["source_url"] == "https://example.gov.in/santosh-kumar-order"

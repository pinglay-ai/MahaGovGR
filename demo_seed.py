"""
demo_seed.py
================================================================================
Strict Sandbox Showcase Seeder (`demo_sandbox.db` ONLY) for Kotak Mahindra Bank
GBD Maharashtra Government Business Intelligence Monitor.

HARD QUARANTINE RULE:
`ensure_demo_seeded(engine)` refuses and raises `RuntimeError` if `engine.url`
does not target `demo_sandbox.db`, guaranteeing zero synthetic contamination of
Turso Cloud or `data/maharashtra_gbd.db`.
================================================================================
"""

from __future__ import annotations

import datetime
import json
from typing import Dict, List

from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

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
    seed_reference_data,
)


def ensure_demo_seeded(engine: Engine) -> None:
    """
    Populates realistic Kotak GBD showcase GRs, Alerts, Schemes, Pune Agencies,
    and IAS Officer transfers strictly into `demo_sandbox.db`.
    """
    url_str = str(engine.url)
    if "demo_sandbox.db" not in url_str:
        raise RuntimeError(
            f"Hard quarantine violation: ensure_demo_seeded only permits demo_sandbox.db, got {url_str!r}"
        )

    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    with SessionLocal() as session:
        seed_reference_data(session)

        already_seeded = (
            session.query(GRDocument.id)
            .filter(GRDocument.gr_code.like("DEMO-%"))
            .first()
        )
        if already_seeded is not None:
            return

        today = datetime.date.today()
        yesterday = today - datetime.timedelta(days=1)
        two_days_ago = today - datetime.timedelta(days=2)

        dept_map: Dict[str, Department] = {
            d.code: d for d in session.query(Department).all()
        }

        # ------------------------------------------------------------------
        # 1. Showcase GR Documents (incl. Outlay vs Release + Shuddhipatrak)
        # ------------------------------------------------------------------
        gr_specs = [
            {
                "gr_code": "DEMO-202603191104501",
                "gr_number": "DEMO-UDD-2026/CR-89/NV-12",
                "gr_date": today,
                "dept_code": "UDD",
                "document_type": "Fresh Sanction",
                "subject_en": (
                    "Sanction and immediate capital release of ₹450.00 Crore (out of ₹2,850.00 Crore "
                    "approved project outlay) for Pune Ring Road Land Acquisition and PMRDA-MahaMetro "
                    "Line 3 Multimodal Infrastructure Escrow."
                ),
                "subject_mr": (
                    "पुणे रिंग रोड भूसंपादन व पीएमआरडीए-महामेट्रो मार्ग ३ बहुउद्देशीय पायाभूत सुविधा "
                    "प्रकल्पासाठी एकूण रु. २,८५०.०० कोटी आराखड्यापैकी रु. ४५०.०० कोटी निधी वितरित करण्याबाबत."
                ),
                "raw_text_en": (
                    "Urban Development Department sanctions immediate capital release of ₹450.00 Crore "
                    "out of total project outlay ₹2,850.00 Crore to PMRDA and MahaMetro Pune for Ring Road "
                    "land compensation escrow and Hinjawadi-Shivajinagar Metro Line 3 interchanges."
                ),
                "raw_text_mr": (
                    "शासन निर्णय क्र. पीएमआरडीए-२०२६/प्र.क्र.८९/नवि-१२: पुणे रिंग रोड भूसंपादन व मेट्रो मार्ग-३ "
                    "प्रकल्पाकरिता एकूण रु. २,८५०.०० कोटी प्रकल्प खर्चापैकी चालू आर्थिक वर्षात रु. ४५०.०० कोटी "
                    "निधी समर्पित एस्क्रो खात्यात वितरित करण्यास शासन मान्यता देण्यात येत आहे."
                ),
                "total_scheme_outlay_crores": 2850.0,
                "current_sanctioned_release_crores": 450.0,
                "primary_event_type": "fund_release",
                "is_new_scheme": False,
                "scheme_name": "Pune Ring Road & Metro Line-3 Capital Expansion",
                "verbatim_financial_proof": (
                    "शासन निर्णय पृष्ठ २, परिच्छेद ३: 'पुणे रिंग रोड भूसंपादन व मेट्रो मार्ग-३ प्रकल्पाकरिता "
                    "एकूण रु. २,८५०.०० कोटी प्रकल्प खर्चापैकी चालू आर्थिक वर्षात रु. ४५०.०० कोटी (अक्षरी रुपये "
                    "चारशे पन्नास कोटी फक्त) इतका निधी समर्पित एस्क्रो खात्यात वितरित करण्यास मान्यता देण्यात येत आहे.'"
                ),
                "proof_page_number": 2,
                "verification_confidence": "High",
                "kotak_gbd_product": "Escrow/SPV",
                "pune_region_match": ["PMRDA", "MahaMetro Pune", "PMC", "MIDC Hinjawadi"],
                "fund_flow_score": 97,
                "banking_opportunity_score": 96,
                "pune_relevance_score": 100,
                "ai_confidence": 0.97,
                "reasoning_fact": (
                    "Authorizes ₹450.00 Cr immediate capital release (against ₹2,850.00 Cr multi-year outlay) "
                    "to PMRDA & MahaMetro Pune for land acquisition across Pune talukas."
                ),
                "reasoning_inference": (
                    "Landowner compensation payouts across 14 villages require a high-liquidity Project Escrow "
                    "account with automated bulk RTGS/NEFT reconciliation and short-term CASA float capture."
                ),
                "reasoning_prediction": (
                    "Kotak GBD Pune team should pitch SPV Land Compensation Escrow + Flexi Deposit sweep "
                    "to Metropolitan Commissioner PMRDA within 24 hours."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [
                    {"amount_cr": 320.0, "event_type": "fund_release", "agency_name": "Pune Metropolitan Region Development Authority", "is_pune_related": True, "pune_component_cr": 320.0},
                    {"amount_cr": 130.0, "event_type": "fund_release", "agency_name": "Maha-Metro Rail Corporation (Pune Project)", "is_pune_related": True, "pune_component_cr": 130.0},
                ],
            },
            {
                "gr_code": "DEMO-202603191208802",
                "gr_number": "DEMO-AGR-2026/CR-14/KRISHI-7",
                "gr_date": today,
                "dept_code": "AGR",
                "document_type": "Tranche Release",
                "subject_en": (
                    "Launch & First Tranche Release of ₹280.00 Crore under 'Maha Krishi Urja Solar Pump "
                    "& Micro-Irrigation Mission' (Total Approved State Outlay: ₹1,200.00 Crore) via SNA-SPARSH."
                ),
                "subject_mr": (
                    "'महा कृषी ऊर्जा सौर पंप व सूक्ष्म सिंचन अभियान' (एकूण तरतूद रु. १,२००.०० कोटी) अंतर्गत "
                    "प्रथम हप्ता रु. २८०.०० कोटी SNA-SPARSH खात्याद्वारे वितरित करण्याबाबत."
                ),
                "raw_text_en": (
                    "Agriculture Department releases 1st tranche of ₹280.00 Cr from ₹1,200.00 Cr total scheme "
                    "outlay to Commissionerate of Agriculture (Pune HQ) via SNA-SPARSH nodal mandate."
                ),
                "raw_text_mr": (
                    "महा कृषी ऊर्जा सौर पंप व सूक्ष्म सिंचन अभियानांतर्गत एकूण रु. १,२००.०० कोटी मंजूर तरतुदीपैकी "
                    "पहिला हप्ता म्हणून रु. २८०.०० कोटी निधी कृषी आयुक्तालय, पुणे यांच्या SNA-SPARSH खात्यात वर्ग."
                ),
                "total_scheme_outlay_crores": 1200.0,
                "current_sanctioned_release_crores": 280.0,
                "primary_event_type": "fund_release",
                "is_new_scheme": True,
                "scheme_name": "Maha Krishi Urja Solar & Micro-Irrigation Mission",
                "verbatim_financial_proof": (
                    "शासन निर्णय पृष्ठ ३, तक्ता क्र. १: 'महा कृषी ऊर्जा अभियानाच्या एकूण रु. १,२००.०० कोटी "
                    "मंजूर आराखड्यापैकी सन २०२६-२७ करिता प्रथम हप्ता रु. २८०.०० कोटी कृषी आयुक्त, पुणे यांच्या "
                    "SNA-SPARSH सिंगल नोडल खात्यावर तात्काळ उपलब्ध करून देण्यात येत आहे.'"
                ),
                "proof_page_number": 3,
                "verification_confidence": "High",
                "kotak_gbd_product": "SNA-SPARSH",
                "pune_region_match": ["ZP Pune"],
                "fund_flow_score": 93,
                "banking_opportunity_score": 95,
                "pune_relevance_score": 82,
                "ai_confidence": 0.95,
                "reasoning_fact": (
                    "Separates ₹1,200.00 Cr 3-year scheme outlay from ₹280.00 Cr actual current tranche "
                    "routed through Agriculture Commissionerate headquartered in Pune."
                ),
                "reasoning_inference": (
                    "Requires RBI-integrated SNA-SPARSH just-in-time nodal banking plus MahaDBT beneficiary "
                    "validation across Pune, Satara, Solapur, and Kolhapur Zilla Parishads."
                ),
                "reasoning_prediction": (
                    "High-probability SNA-SPARSH + DBT API mandate for Kotak GBD Pune Institutional Desk."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [
                    {"amount_cr": 185.0, "event_type": "fund_release", "agency_name": "Commissionerate of Agriculture (Statewide SNA)", "is_pune_related": False, "pune_component_cr": 0.0},
                    {"amount_cr": 95.0, "event_type": "fund_release", "agency_name": "Pune Zilla Parishad", "is_pune_related": True, "pune_component_cr": 95.0},
                ],
            },
            {
                "gr_code": "DEMO-202603181402103",
                "gr_number": "DEMO-IND-2026/MIDC-44/UDYOG-3",
                "gr_date": yesterday,
                "dept_code": "IND",
                "document_type": "Fresh Sanction",
                "subject_en": (
                    "Release of ₹145.00 Crore (Phase-I of ₹640.00 Crore Industrial Corridor Outlay) for "
                    "Water Treatment, CETP & 220kV Substation Upgradation across MIDC Chakan, Hinjawadi & Ranjangaon."
                ),
                "subject_mr": (
                    "पुणे विभागातील चाकण, हिंजवडी व रांजणगाव एमआयडीसी औद्योगिक पट्ट्यातील पाणीपुरवठा व "
                    "वीज उपकेंद्र विस्तारीकरणासाठी रु. ६४०.०० कोटी पैकी रु. १४५.०० कोटी निधी मंजूर."
                ),
                "raw_text_en": (
                    "Industries Department sanctions ₹145.00 Crore immediate capex disbursement for Pune MIDC "
                    "clusters (Chakan Auto Hub, Hinjawadi IT Park Phase-4, Ranjangaon EV Zone) with PCMC water tie-up."
                ),
                "raw_text_mr": (
                    "चाकण, हिंजवडी व रांजणगाव औद्योगिक क्षेत्रातील पायाभूत सुविधांसाठी रु. १४५.०० कोटी निधी वितरित."
                ),
                "total_scheme_outlay_crores": 640.0,
                "current_sanctioned_release_crores": 145.0,
                "primary_event_type": "fund_release",
                "is_new_scheme": False,
                "scheme_name": "Pune Industrial Clusters CETP & Bulk Power Upgrade",
                "verbatim_financial_proof": (
                    "शासन निर्णय पृष्ठ ४, परिच्छेद ५: 'हिंजवडी, चाकण व रांजणगाव औद्योगिक क्षेत्रातील रु. ६४०.०० कोटी "
                    "किंमतीच्या कामांपैकी टप्पा-१ करिता रु. १४५.०० कोटी (रुपये एकशे पंचेचाळीस कोटी फक्त) निधी "
                    "प्रादेशिक अधिकारी, एमआयडीसी पुणे यांच्याकडे वर्ग करण्यास मान्यता देण्यात येत आहे.'"
                ),
                "proof_page_number": 4,
                "verification_confidence": "High",
                "kotak_gbd_product": "Escrow/SPV",
                "pune_region_match": ["MIDC Hinjawadi", "MIDC Chakan", "MIDC Ranjangaon", "PCMC"],
                "fund_flow_score": 89,
                "banking_opportunity_score": 91,
                "pune_relevance_score": 98,
                "ai_confidence": 0.94,
                "reasoning_fact": (
                    "₹145.00 Cr Phase-I capex released to MIDC Regional Office Pune and PCMC bulk water division."
                ),
                "reasoning_inference": (
                    "EPC contractors for CETP and 220kV substation tenders will require retention escrow accounts "
                    "and Performance Bank Guarantees (BGs) in Pune/Pimpri-Chinchwad."
                ),
                "reasoning_prediction": (
                    "Engage MIDC Regional Officer Pune & PCMC Chief Accounts Officer for EPC Escrow + BG lines."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [
                    {"amount_cr": 60.0, "event_type": "fund_release", "agency_name": "MIDC Chakan Industrial Area", "is_pune_related": True, "pune_component_cr": 60.0},
                    {"amount_cr": 50.0, "event_type": "fund_release", "agency_name": "MIDC Rajiv Gandhi Infotech Park, Hinjawadi", "is_pune_related": True, "pune_component_cr": 50.0},
                    {"amount_cr": 35.0, "event_type": "fund_release", "agency_name": "MIDC Ranjangaon Five-Star Industrial Area", "is_pune_related": True, "pune_component_cr": 35.0},
                ],
            },
            {
                "gr_code": "DEMO-202603181509904",
                "gr_number": "DEMO-PWD-2026/CR-112/RASTE-4",
                "gr_date": yesterday,
                "dept_code": "PWD",
                "document_type": "Administrative Approval",
                "subject_en": (
                    "Administrative Approval of ₹520.00 Crore and First Milestone Budget Release of ₹92.50 Crore "
                    "for Talegaon MIDC Logistics Connector & Hadapsar-Saswad Elevated Corridor."
                ),
                "subject_mr": (
                    "तळेगाव एमआयडीसी मालवाहतूक जोडरस्ता व हडपसर-सासवड उन्नत मार्गास रु. ५२०.०० कोटी प्रशासकीय "
                    "मान्यता व रु. ९२.५० कोटी प्रथम टप्पा निधी वितरण."
                ),
                "raw_text_en": (
                    "Public Works Department grants ₹520.00 Cr administrative sanction and releases ₹92.50 Cr "
                    "on BDS to Executive Engineer PWD Pune and PMC joint flyover cell."
                ),
                "raw_text_mr": (
                    "सार्वजनिक बांधकाम विभाग पुणे मंडळास रु. ९२.५० कोटी निधी अर्थसंकल्पीय वितरण प्रणालीवर मंजूर."
                ),
                "total_scheme_outlay_crores": 520.0,
                "current_sanctioned_release_crores": 92.5,
                "primary_event_type": "sanction",
                "is_new_scheme": False,
                "scheme_name": "Western Maharashtra Freight & Urban Mobility Corridors",
                "verbatim_financial_proof": (
                    "शासन निर्णय पृष्ठ २, परिच्छेद २: 'एकूण रु. ५२०.०० कोटी प्रशासकीय मान्यता असलेल्या कामांसाठी "
                    "सन २०२६-२७ अर्थसंकल्पीय तरतुदीतून रु. ९२.५० कोटी निधी अधीक्षक अभियंता, सा.बां. मंडळ पुणे "
                    "यांच्या सुपूर्द करण्यात येत आहे.'"
                ),
                "proof_page_number": 2,
                "verification_confidence": "High",
                "kotak_gbd_product": "CASA Float",
                "pune_region_match": ["PMC", "MIDC Talegaon"],
                "fund_flow_score": 84,
                "banking_opportunity_score": 87,
                "pune_relevance_score": 94,
                "ai_confidence": 0.92,
                "reasoning_fact": (
                    "₹92.50 Cr released on Budget Distribution System (BDS) out of ₹520.00 Cr sanctioned road capex."
                ),
                "reasoning_inference": (
                    "Mobilization advances and security deposit floats across PWD Pune division create CASA opportunities."
                ),
                "reasoning_prediction": (
                    "Pitch Institutional CASA + Contractor BG package to Superintending Engineer PWD Pune."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [
                    {"amount_cr": 57.5, "event_type": "sanction", "agency_name": "Pune Municipal Corporation", "is_pune_related": True, "pune_component_cr": 57.5},
                    {"amount_cr": 35.0, "event_type": "sanction", "agency_name": "MIDC Talegaon Industrial Area", "is_pune_related": True, "pune_component_cr": 35.0},
                ],
            },
            {
                "gr_code": "DEMO-202603171603305",
                "gr_number": "DEMO-SJD-2026/SARTHI-19/BARTI-2",
                "gr_date": two_days_ago,
                "dept_code": "SJD",
                "document_type": "Tranche Release",
                "subject_en": (
                    "Disbursement of ₹42.00 Crore (out of ₹180.00 Crore Annual Grant) to SARTHI Pune for "
                    "Doctoral Fellowships, Competitive Exam Stipends & Digital Skill Labs."
                ),
                "subject_mr": (
                    "छत्रपती शाहू महाराज संशोधन, प्रशिक्षण व मानव विकास संस्था (सारथी), पुणे करिता रु. १८०.०० कोटी "
                    "वार्षिक अनुदानापैकी रु. ४२.०० कोटी शिष्यवृत्ती निधी वितरण."
                ),
                "raw_text_en": (
                    "Social Justice Department releases ₹42.00 Crore to Managing Director, SARTHI Pune "
                    "for direct monthly fellowship DBT transfers to 18,500 scholars."
                ),
                "raw_text_mr": (
                    "सारथी, पुणे संस्थेमार्फत राबविण्यात येणाऱ्या शिष्यवृत्तीकरिता रु. ४२.०० कोटी DBT निधी मंजूर."
                ),
                "total_scheme_outlay_crores": 180.0,
                "current_sanctioned_release_crores": 42.0,
                "primary_event_type": "fund_release",
                "is_new_scheme": False,
                "scheme_name": "SARTHI Pune Youth Fellowship & Skill Mission",
                "verbatim_financial_proof": (
                    "शासन निर्णय पृष्ठ १, परिच्छेद ४: 'सारथी, पुणे या स्वायत्त संस्थेस सन २०२६-२७ मधील रु. १८०.०० कोटी "
                    "मंजूर अनुदानापैकी रु. ४२.०० कोटी (अक्षरी रुपये बेचाळीस कोटी फक्त) थेट लाभ हस्तांतरण (DBT) "
                    "वाटपाकरिता व्यवस्थापकीय संचालक, सारथी पुणे यांच्या खात्यात जमा करण्यास मान्यता.'"
                ),
                "proof_page_number": 1,
                "verification_confidence": "High",
                "kotak_gbd_product": "DBT Mandate",
                "pune_region_match": ["SARTHI Pune"],
                "fund_flow_score": 81,
                "banking_opportunity_score": 88,
                "pune_relevance_score": 96,
                "ai_confidence": 0.96,
                "reasoning_fact": (
                    "₹42.00 Cr recurring DBT fellowship grant released directly to SARTHI HQ on Fergusson College Rd, Pune."
                ),
                "reasoning_inference": (
                    "High-volume monthly scholar stipend disbursements + zero-balance student savings accounts."
                ),
                "reasoning_prediction": (
                    "Kotak Shivajinagar/FC Road Institutional RM to pitch SARTHI DBT API + Scholar Salary/Stipend accounts."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [
                    {"amount_cr": 42.0, "event_type": "fund_release", "agency_name": "SARTHI Pune (Chhatrapati Shahu Maharaj Research & Training Institute)", "is_pune_related": True, "pune_component_cr": 42.0},
                ],
            },
            {
                "gr_code": "DEMO-202603171704406",
                "gr_number": "DEMO-UDD-2026/CORR-108/SMART-5",
                "gr_date": two_days_ago,
                "dept_code": "UDD",
                "document_type": "Corrigendum (Shuddhipatrak)",
                "subject_en": (
                    "Corrigendum (Shuddhipatrak): Rectification of Major Account Head code (2217-0501 to 2217-0502) "
                    "for Pune Smart City Command Centre earlier ₹150.00 Cr GR — Zero Fresh Fund Release."
                ),
                "subject_mr": (
                    "शुद्धिपत्रक: पुणे स्मार्ट सिटी कमांड सेंटर संदर्भातील दि. १० मार्च २०२६ रोजीच्या रु. १५०.०० कोटी "
                    "शासन निर्णयातील लेखाशीर्ष दुरुस्तीबाबत (नवीन निधी वितरण नाही)."
                ),
                "raw_text_en": (
                    "Shuddhipatrak correcting accounting DDO head code from 2217-0501 to 2217-0502 in earlier "
                    "₹150.00 Cr Pune Smart City order. No fresh financial sanction or new tranche is released."
                ),
                "raw_text_mr": (
                    "शुद्धिपत्रक: संदर्भित शासन निर्णयातील लेखाशीर्ष २२१७-०५०१ ऐवजी २२१७-०५०२ असे वाचण्यात यावे. "
                    "या शुद्धिपत्रकाद्वारे कोणताही नवीन निधी वितरित करण्यात येत नाही."
                ),
                "total_scheme_outlay_crores": 150.0,
                "current_sanctioned_release_crores": 0.0,
                "primary_event_type": "corrigendum",
                "is_new_scheme": False,
                "scheme_name": "Pune Smart City Integrated Command & Traffic Grid",
                "verbatim_financial_proof": (
                    "शुद्धिपत्रक पृष्ठ १, परिच्छेद २: 'दि. १० मार्च २०२६ रोजीच्या शासन निर्णयातील लेखाशीर्ष २२१७-०५०१ "
                    "ऐवजी २२१७-०५०२ असे वाचण्यात यावे. सदर दुरुस्ती केवळ लेखाशीर्ष बदलापुरती मर्यादित असून यांद्वारे "
                    "कोणताही नवीन निधी मंजूर किंवा वितरित करण्यात येत नाही (रु. ०.०० कोटी).'"
                ),
                "proof_page_number": 1,
                "verification_confidence": "High",
                "kotak_gbd_product": "Single Nodal Account",
                "pune_region_match": ["Pune Smart City", "PMC"],
                "fund_flow_score": 20,
                "banking_opportunity_score": 35,
                "pune_relevance_score": 90,
                "ai_confidence": 0.98,
                "reasoning_fact": (
                    "Shuddhipatrak (corrigendum) only updates treasury budget head 2217-0502; "
                    "current_sanctioned_release_crores strictly clamped to ₹0.00 Cr to prevent double-counting."
                ),
                "reasoning_inference": (
                    "DDO treasury head update means previously sanctioned funds can now clear treasury objection."
                ),
                "reasoning_prediction": (
                    "Inform existing Pune Smart City RM of corrected DDO code 2217-0502; do not book duplicate pipeline."
                ),
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "events": [],
            },
        ]

        created_grs: List[GRDocument] = []
        agency_totals: Dict[str, float] = {}

        for spec in gr_specs:
            dept = dept_map[spec["dept_code"]]
            release_cr = float(spec["current_sanctioned_release_crores"])
            gr = GRDocument(
                gr_code=spec["gr_code"],
                gr_number=spec["gr_number"],
                gr_date=spec["gr_date"],
                department_id=dept.id,
                document_type=spec["document_type"],
                subject_en=spec["subject_en"],
                subject_mr=spec["subject_mr"],
                raw_text_en=spec["raw_text_en"],
                raw_text_mr=spec["raw_text_mr"],
                source_url=spec["source_url"],
                total_scheme_outlay_crores=spec["total_scheme_outlay_crores"],
                current_sanctioned_release_crores=release_cr,
                total_amount_cr=release_cr,
                primary_event_type=spec["primary_event_type"],
                is_new_scheme=spec["is_new_scheme"],
                scheme_name=spec["scheme_name"],
                verbatim_financial_proof=spec["verbatim_financial_proof"],
                proof_page_number=spec["proof_page_number"],
                verification_confidence=spec["verification_confidence"],
                kotak_gbd_product=spec["kotak_gbd_product"],
                pune_region_match=json.dumps(spec["pune_region_match"], ensure_ascii=False),
                fund_flow_score=spec["fund_flow_score"],
                banking_opportunity_score=spec["banking_opportunity_score"],
                pune_relevance_score=spec["pune_relevance_score"],
                ai_confidence=spec["ai_confidence"],
                reasoning_fact=spec["reasoning_fact"],
                reasoning_inference=spec["reasoning_inference"],
                reasoning_prediction=spec["reasoning_prediction"],
            )
            session.add(gr)
            session.flush()

            dept.current_fy_allocation_cr = round((dept.current_fy_allocation_cr or 0.0) + release_cr, 2)
            dept.department_score = max(dept.department_score or 0.0, float(spec["banking_opportunity_score"]))

            for ev in spec["events"]:
                session.add(
                    FinancialEvent(
                        gr_document_id=gr.id,
                        amount_cr=ev["amount_cr"],
                        event_type=ev["event_type"],
                        agency_name=ev["agency_name"],
                        purpose=spec["subject_en"][:200],
                        is_pune_related=ev["is_pune_related"],
                        pune_component_cr=ev["pune_component_cr"],
                    )
                )
                agency_totals[ev["agency_name"]] = (
                    agency_totals.get(ev["agency_name"], 0.0) + float(ev["amount_cr"])
                )

            created_grs.append(gr)

        # Enrich Pune agency totals inside demo_sandbox.db
        for agency in session.query(ImplementingAgency).all():
            if agency.name in agency_totals:
                agency.total_fund_flow_cr = round(agency_totals[agency.name], 2)

        # ------------------------------------------------------------------
        # 2. Showcase Alerts (RED / ORANGE / YELLOW)
        # ------------------------------------------------------------------
        alerts_specs = [
            {
                "gr_idx": 0,
                "level": "RED",
                "title": "🚨 PMRDA Ring Road & MahaMetro Line-3 Release: ₹450.0 Cr",
                "summary": "Immediate ₹450.0 Cr release (of ₹2,850.0 Cr outlay) for Pune Ring Road land compensation & Metro Line-3 interchanges.",
                "action_required": "ACTION TODAY: Zonal Head Pune to meet Metropolitan Commissioner PMRDA & CFO MahaMetro Pune to pitch Land Acquisition Escrow & Flexi Sweep.",
                "recommended_banking_product": "Escrow/SPV",
                "amount_cr": 450.0,
                "pune_score": 100,
                "banking_opportunity_score": 96,
                "is_pune_lead": True,
                "assigned_to_rm": "Rahul Deshmukh (Zonal Head Pune)",
            },
            {
                "gr_idx": 1,
                "level": "RED",
                "title": "🚨 New Mission 'Maha Krishi Urja' SNA-SPARSH Tranche: ₹280.0 Cr",
                "summary": "First tranche ₹280.0 Cr released out of ₹1,200.0 Cr scheme to Agriculture Commissionerate (Pune HQ) & ZP Pune.",
                "action_required": "ACTION TODAY: Pitch RBI SNA-SPARSH Nodal Account + MahaDBT bulk farmer subsidy gateway at Krishi Bhavan, Pune.",
                "recommended_banking_product": "SNA-SPARSH",
                "amount_cr": 280.0,
                "pune_score": 82,
                "banking_opportunity_score": 95,
                "is_pune_lead": True,
                "assigned_to_rm": "Pooja Kulkarni (Senior RM Agri & Co-op)",
            },
            {
                "gr_idx": 2,
                "level": "RED",
                "title": "🚨 Pune MIDC Clusters (Chakan, Hinjawadi, Ranjangaon) Capex: ₹145.0 Cr",
                "summary": "Phase-I ₹145.0 Cr disbursement for CETP & 220kV power upgrades across three flagship Pune MIDC estates.",
                "action_required": "ACTION TODAY: Engage Regional Officer MIDC Pune & PCMC Water Division for EPC Retention Escrow and BG lines.",
                "recommended_banking_product": "Escrow/SPV",
                "amount_cr": 145.0,
                "pune_score": 98,
                "banking_opportunity_score": 91,
                "is_pune_lead": True,
                "assigned_to_rm": "Suresh Patil (Senior RM PCMC & MIDC)",
            },
            {
                "gr_idx": 3,
                "level": "ORANGE",
                "title": "⚡ Talegaon MIDC & Hadapsar-Saswad PWD Corridor: ₹92.5 Cr",
                "summary": "₹92.5 Cr BDS milestone release against ₹520.0 Cr administrative approval for Pune freight corridors.",
                "action_required": "Visit Superintending Engineer PWD Pune within 48h for contractor CASA float & performance BG facilities.",
                "recommended_banking_product": "CASA Float",
                "amount_cr": 92.5,
                "pune_score": 94,
                "banking_opportunity_score": 87,
                "is_pune_lead": True,
                "assigned_to_rm": "Suresh Patil (Senior RM PCMC & MIDC)",
            },
            {
                "gr_idx": 4,
                "level": "ORANGE",
                "title": "⚡ SARTHI Pune Scholar Fellowship DBT Grant: ₹42.0 Cr",
                "summary": "₹42.0 Cr tranche released to Managing Director SARTHI Pune for 18,500 monthly fellowship DBT payouts.",
                "action_required": "Pitch automated DBT payout API + Zero-Balance Scholar Accounts at SARTHI Pune HQ (FC Road).",
                "recommended_banking_product": "DBT Mandate",
                "amount_cr": 42.0,
                "pune_score": 96,
                "banking_opportunity_score": 88,
                "is_pune_lead": True,
                "assigned_to_rm": "Sneha Joshi (RM Institutional Pune Central)",
            },
            {
                "gr_idx": 5,
                "level": "YELLOW",
                "title": "📋 Shuddhipatrak: Pune Smart City DDO Head Rectified (₹0.0 Cr New Release)",
                "summary": "Corrigendum updates treasury head to 2217-0502 on prior ₹150.0 Cr order; zero fresh sanction.",
                "action_required": "Update DDO code 2217-0502 on existing Pune Smart City Single Nodal Account documentation.",
                "recommended_banking_product": "Single Nodal Account",
                "amount_cr": 0.0,
                "pune_score": 90,
                "banking_opportunity_score": 35,
                "is_pune_lead": True,
                "assigned_to_rm": "Rahul Deshmukh (Zonal Head Pune)",
            },
        ]

        for a_spec in alerts_specs:
            session.add(
                Alert(
                    gr_document_id=created_grs[a_spec["gr_idx"]].id,
                    level=a_spec["level"],
                    title=a_spec["title"],
                    summary=a_spec["summary"],
                    action_required=a_spec["action_required"],
                    recommended_banking_product=a_spec["recommended_banking_product"],
                    amount_cr=a_spec["amount_cr"],
                    pune_score=a_spec["pune_score"],
                    banking_opportunity_score=a_spec["banking_opportunity_score"],
                    is_pune_lead=a_spec["is_pune_lead"],
                    status="New",
                    assigned_to_rm=a_spec["assigned_to_rm"],
                )
            )

        # ------------------------------------------------------------------
        # 3. Showcase Schemes & Multi-Year Allocation History
        # ------------------------------------------------------------------
        schemes_specs = [
            {
                "code": "DEMO-SCH-PMRDA-RING",
                "name_en": "Pune Ring Road & Metro Line-3 Capital Expansion",
                "name_mr": "पुणे रिंग रोड व मेट्रो मार्ग-३ भांडवली विस्तार योजना",
                "dept_code": "UDD",
                "gr_idx": 0,
                "is_new": False,
                "launch_date": datetime.date(2024, 8, 15),
                "total_allocation_cr": 2850.0,
                "current_fy_released_cr": 450.0,
                "coverage_scope": "Pune Metropolitan Region (PMRDA, PMC, Hinjawadi)",
                "history": [
                    {"fy": "2024-25", "type": "Initial Provision", "alloc": 900.0, "rel": 620.0, "dist": "Pune, Pimpri-Chinchwad"},
                    {"fy": "2025-26", "type": "Supplementary", "alloc": 1100.0, "rel": 890.0, "dist": "Pune (Haveli, Mulshi, Maval, Khed)"},
                    {"fy": "2026-27", "type": "Capital Tranche", "alloc": 850.0, "rel": 450.0, "dist": "PMRDA Ring Road & Hinjawadi-Shivajinagar"},
                ],
            },
            {
                "code": "DEMO-SCH-KRISHI-URJA",
                "name_en": "Maha Krishi Urja Solar & Micro-Irrigation Mission",
                "name_mr": "महा कृषी ऊर्जा सौर पंप व सूक्ष्म सिंचन अभियान",
                "dept_code": "AGR",
                "gr_idx": 1,
                "is_new": True,
                "launch_date": today,
                "total_allocation_cr": 1200.0,
                "current_fy_released_cr": 280.0,
                "coverage_scope": "Statewide (Anchor Hub: Pune Division)",
                "history": [
                    {"fy": "2026-27", "type": "New Mission Launch", "alloc": 1200.0, "rel": 280.0, "dist": "Pune, Satara, Solapur, Kolhapur, Sangli"},
                ],
            },
            {
                "code": "DEMO-SCH-MIDC-PUNE",
                "name_en": "Pune Industrial Clusters CETP & Bulk Power Upgrade",
                "name_mr": "पुणे एमआयडीसी औद्योगिक पट्टा पायाभूत सुविधा श्रेणीसुधारणा",
                "dept_code": "IND",
                "gr_idx": 2,
                "is_new": False,
                "launch_date": datetime.date(2025, 4, 1),
                "total_allocation_cr": 640.0,
                "current_fy_released_cr": 145.0,
                "coverage_scope": "Pune MIDC Belt (Chakan, Hinjawadi, Ranjangaon, Talegaon)",
                "history": [
                    {"fy": "2025-26", "type": "Regular", "alloc": 310.0, "rel": 240.0, "dist": "Chakan & Hinjawadi"},
                    {"fy": "2026-27", "type": "Phase-I Release", "alloc": 330.0, "rel": 145.0, "dist": "Chakan, Hinjawadi, Ranjangaon"},
                ],
            },
            {
                "code": "DEMO-SCH-SARTHI-DBT",
                "name_en": "SARTHI Pune Youth Fellowship & Skill Mission",
                "name_mr": "सारथी पुणे संशोधन अधिछात्रवृत्ती व कौशल्य विकास अभियान",
                "dept_code": "SJD",
                "gr_idx": 4,
                "is_new": False,
                "launch_date": datetime.date(2023, 6, 1),
                "total_allocation_cr": 180.0,
                "current_fy_released_cr": 42.0,
                "coverage_scope": "Statewide via SARTHI Pune HQ",
                "history": [
                    {"fy": "2025-26", "type": "Regular", "alloc": 165.0, "rel": 158.0, "dist": "Pune HQ (Statewide Scholars)"},
                    {"fy": "2026-27", "type": "Q1 DBT Tranche", "alloc": 180.0, "rel": 42.0, "dist": "Pune HQ (18,500 DBT Beneficiaries)"},
                ],
            },
        ]

        for s_spec in schemes_specs:
            dept = dept_map[s_spec["dept_code"]]
            dept.active_schemes_count = (dept.active_schemes_count or 0) + 1
            scheme = Scheme(
                code=s_spec["code"],
                name_en=s_spec["name_en"],
                name_mr=s_spec["name_mr"],
                department_id=dept.id,
                is_new=s_spec["is_new"],
                launch_date=s_spec["launch_date"],
                total_allocation_cr=s_spec["total_allocation_cr"],
                current_fy_released_cr=s_spec["current_fy_released_cr"],
                coverage_scope=s_spec["coverage_scope"],
                status="Active",
            )
            session.add(scheme)
            session.flush()

            for h in s_spec["history"]:
                session.add(
                    SchemeAllocation(
                        scheme_id=scheme.id,
                        gr_document_id=created_grs[s_spec["gr_idx"]].id,
                        financial_year=h["fy"],
                        allocation_amount_cr=h["alloc"],
                        release_amount_cr=h["rel"],
                        allocation_type=h["type"],
                        districts_covered=h["dist"],
                    )
                )

        # ------------------------------------------------------------------
        # 4. Showcase IAS Officer Transfers (GAD_GR & Google Search Grounded)
        # ------------------------------------------------------------------
        officer_specs = [
            {
                "name": "Shri Rajesh Deshmukh, IAS (Demo)",
                "cadre": "IAS",
                "batch_year": 2008,
                "dept_code": "UDD",
                "old_designation": "Managing Director, MSRDC",
                "new_designation": "Municipal Commissioner, Pune Municipal Corporation (PMC)",
                "old_department": "Public Works Department",
                "new_department": "Pune Municipal Corporation (UDD)",
                "old_location": "Mumbai",
                "new_location": "Pune",
                "transfer_date": today,
                "is_pune_relevant": True,
                "budget_cr": 11600.0,
                "priority_score": 96,
                "influence_score": 95,
                "rm": "Rahul Deshmukh (Zonal Head Pune)",
                "action": "Signatory Transition Mandate: Schedule courtesy call at PMC Shivajinagar HQ to transition Smart City SNA & Property Tax payment gateway mandates.",
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "source_type": "GAD_GR",
            },
            {
                "name": "Smt. Snehalata Kulkarni, IAS (Demo)",
                "cadre": "IAS",
                "batch_year": 2011,
                "dept_code": "UDD",
                "old_designation": "District Collector, Satara",
                "new_designation": "Metropolitan Commissioner, PMRDA Pune",
                "old_department": "Revenue & Forest Department",
                "new_department": "Pune Metropolitan Region Development Authority (PMRDA)",
                "old_location": "Satara",
                "new_location": "Pune (Akurdi HQ)",
                "transfer_date": today,
                "is_pune_relevant": True,
                "budget_cr": 4850.0,
                "priority_score": 94,
                "influence_score": 92,
                "rm": "Suresh Patil (Senior RM PCMC & MIDC)",
                "action": "Immediate outreach at PMRDA Akurdi office to align ₹450 Cr Ring Road land acquisition escrow signatory specimen cards.",
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "source_type": "GAD_GR",
            },
            {
                "name": "Shri Ashok Kakade, IAS (Demo)",
                "cadre": "IAS",
                "batch_year": 2013,
                "dept_code": "SJD",
                "old_designation": "Joint Secretary, Finance Department",
                "new_designation": "Managing Director, SARTHI Pune",
                "old_department": "Finance Department",
                "new_department": "SARTHI Pune (Social Justice Dept)",
                "old_location": "Mumbai",
                "new_location": "Pune",
                "transfer_date": yesterday,
                "is_pune_relevant": True,
                "budget_cr": 420.0,
                "priority_score": 89,
                "influence_score": 86,
                "rm": "Sneha Joshi (RM Institutional Pune Central)",
                "action": "Leverage prior Finance Dept familiarity with SNA-SPARSH to pitch automated DBT fellowship banking at SARTHI Pune.",
                "source_url": "https://maharashtra.gov.in/site/1628/Orders-and-Circulars",
                "source_type": "Google_Search_Grounded",
            },
            {
                "name": "Shri Vikramaditya Shinde, IAS (Demo)",
                "cadre": "IAS",
                "batch_year": 2004,
                "dept_code": "IND",
                "old_designation": "Principal Secretary, Water Resources",
                "new_designation": "Chief Executive Officer, MIDC Maharashtra",
                "old_department": "Water Resources Department",
                "new_department": "Maharashtra Industrial Development Corporation (MIDC)",
                "old_location": "Mumbai",
                "new_location": "Mumbai / Pune Industrial Belt",
                "transfer_date": two_days_ago,
                "is_pune_relevant": True,
                "budget_cr": 8900.0,
                "priority_score": 91,
                "influence_score": 96,
                "rm": "Amitabh Sen (Head GBD Mumbai)",
                "action": "Engage at MIDC Andheri HQ on ₹145 Cr Chakan-Hinjawadi-Ranjangaon industrial corridor escrow banking.",
                "source_url": "https://gr.maharashtra.gov.in/1145/Government-Resolutions",
                "source_type": "GAD_GR",
            },
        ]

        for o_spec in officer_specs:
            dept = dept_map[o_spec["dept_code"]]
            officer = Officer(
                name=o_spec["name"],
                cadre=o_spec["cadre"],
                batch_year=o_spec["batch_year"],
                current_designation=o_spec["new_designation"],
                current_department_id=dept.id,
                current_posting_location=o_spec["new_location"],
                pune_connection_flag=o_spec["is_pune_relevant"],
                influence_score=o_spec["influence_score"],
                priority_score=o_spec["priority_score"],
                kotak_rm_assigned=o_spec["rm"],
                relationship_status="Active",
            )
            session.add(officer)
            session.flush()

            session.add(
                OfficerMovement(
                    officer_id=officer.id,
                    transfer_date=o_spec["transfer_date"],
                    old_designation=o_spec["old_designation"],
                    new_designation=o_spec["new_designation"],
                    old_department=o_spec["old_department"],
                    new_department=o_spec["new_department"],
                    old_location=o_spec["old_location"],
                    new_location=o_spec["new_location"],
                    is_pune_relevant=o_spec["is_pune_relevant"],
                    new_dept_annual_budget_cr=o_spec["budget_cr"],
                    officer_priority_score=o_spec["priority_score"],
                    action_recommended=o_spec["action"],
                    source_url=o_spec["source_url"],
                    source_type=o_spec["source_type"],
                )
            )

        # ------------------------------------------------------------------
        # 5. Showcase DailyRun Record
        # ------------------------------------------------------------------
        total_released = sum(
            float(s["current_sanctioned_release_crores"]) for s in gr_specs
        )
        pune_released = sum(
            float(s["current_sanctioned_release_crores"])
            for s in gr_specs
            if s["pune_relevance_score"] >= 70
        )
        session.add(
            DailyRun(
                run_date=today,
                status="Completed",
                ingestion_tier="demo_sandbox",
                error_detail=None,
                last_commit_hash="demo-showcase-snapshot",
                grs_fetched=len(gr_specs),
                grs_processed=len(gr_specs),
                red_alerts_count=3,
                orange_alerts_count=2,
                total_fund_tracked_cr=round(total_released, 2),
                pune_fund_tracked_cr=round(pune_released, 2),
                email_dispatched=False,
                log_messages="Isolated Demo Sandbox dataset initialized (live Turso/SQLite untouched).",
            )
        )

        session.commit()

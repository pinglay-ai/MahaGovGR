export const TERM_TOOLTIPS: Record<string, string> = {
  "SNA-SPARSH":
    "RBI e-Kuber & PFMS just-in-time Single Nodal Account mandate for Centrally Sponsored Schemes.",
  "Single Nodal Account":
    "Dedicated Maharashtra State scheme bank account holding sanctioned grant drawing limits.",
  CNA: "Central Nodal Agency account routing 100% Central Sector scheme funds.",
  "Escrow/SPV":
    "Ring-fenced Project Escrow or Special Purpose Vehicle account for infrastructure capex & land compensation.",
  "DBT Mandate":
    "Direct Benefit Transfer API mandate for high-volume scholarships, stipends, and citizen subsidies.",
  "CASA Float":
    "Current & Savings Account institutional balance float and municipal tax collection gateway.",
  "Signatory Transition":
    "Rapid authorized-signatory onboarding when a newly posted IAS Commissioner, Collector, or CEO assumes charge.",
  "Corrigendum (Shuddhipatrak)":
    "Shuddhipatrak (शुद्धिपत्रक): Administrative correction to an earlier GR — ₹0.00 Cr new funds released.",
  "Administrative Approval":
    "Administrative cost ceiling or work-selection approval — tracked as Outlay until treasury disbursement is sanctioned.",
  "Current Sanctioned Release":
    "Actual funds authorized for immediate treasury disbursement in this GR (drives all pipeline KPIs and alerts).",
  "Total Scheme Outlay":
    "Overall multi-year project cost or administrative envelope ceiling (kept separate from immediate tranche releases).",
  Verify_PDF:
    "Manual PDF Check recommended: verify original scanned Marathi table or annexure before pitching.",
};

export function getTermTooltip(term?: string): string | undefined {
  if (!term) return undefined;
  return TERM_TOOLTIPS[term];
}

export function formatVerificationLabel(conf?: string): string {
  return conf === "Verify_PDF" ? "Manual PDF Check" : "Verified Quote";
}

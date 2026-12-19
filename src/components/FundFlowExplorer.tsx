import React, { useState, useMemo, useEffect } from "react";
import {
  Search,
  Filter,
  ExternalLink,
  CheckCircle,
  Sparkles,
  Building2,
  Layers,
  AlertCircle,
  Quote,
  FileWarning,
  ShieldCheck,
  MapPin,
} from "lucide-react";
import { GRRecord } from "../types";
import { formatVerificationLabel, getTermTooltip, TERM_TOOLTIPS } from "../glossary";

interface FundFlowExplorerProps {
  grs: GRRecord[];
  selectedGrId: number | null;
  onSelectGR: (id: number | null) => void;
}

const DEFAULT_DEPARTMENTS: { code: string; label: string }[] = [
  { code: "UDD", label: "Urban Development (UDD)" },
  { code: "PLN", label: "Planning (PLN)" },
  { code: "PWD", label: "Public Works (PWD)" },
  { code: "AGR", label: "Agriculture (AGR)" },
  { code: "IND", label: "Industries & MIDC (IND)" },
  { code: "WSSD", label: "Water Supply & Sanitation (WSSD)" },
  { code: "PHD", label: "Public Health (PHD)" },
  { code: "MED", label: "Medical Education (MED)" },
  { code: "HTE", label: "Higher & Tech Education (HTE)" },
  { code: "FIN", label: "Finance (FIN)" },
  { code: "RDD", label: "Rural Development (RDD)" },
  { code: "RFD", label: "Revenue & Forest (RFD)" },
  { code: "GAD", label: "General Administration (GAD)" },
];

export const FundFlowExplorer: React.FC<FundFlowExplorerProps> = ({
  grs,
  selectedGrId,
  onSelectGR,
}) => {
  const [searchTerm, setSearchTerm] = useState("");
  const [deptFilter, setDeptFilter] = useState("ALL");
  const [eventTypeFilter, setEventTypeFilter] = useState("ALL");
  const [langView, setLangView] = useState<"EN" | "MR">("EN");

  const departmentOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const d of DEFAULT_DEPARTMENTS) {
      map.set(d.code, d.label);
    }
    for (const g of grs) {
      if (g.department_code && !map.has(g.department_code)) {
        map.set(
          g.department_code,
          g.department_name
            ? `${g.department_name} (${g.department_code})`
            : g.department_code
        );
      }
    }
    return Array.from(map.entries()).map(([code, label]) => ({ code, label }));
  }, [grs]);

  const filteredGRs = grs.filter((g) => {
    const q = searchTerm.toLowerCase();
    const matchesSearch =
      !q ||
      (g.subject_en || "").toLowerCase().includes(q) ||
      (g.subject_mr || "").toLowerCase().includes(q) ||
      (g.gr_number || "").toLowerCase().includes(q) ||
      (g.gr_code || "").toLowerCase().includes(q) ||
      (g.scheme_name || "").toLowerCase().includes(q) ||
      (g.verbatim_financial_proof || "").toLowerCase().includes(q) ||
      (g.kotak_gbd_product || "").toLowerCase().includes(q);
    const matchesDept = deptFilter === "ALL" || g.department_code === deptFilter;
    const matchesEvent = eventTypeFilter === "ALL" || g.primary_event_type === eventTypeFilter;
    return matchesSearch && matchesDept && matchesEvent;
  });

  // When an external `Inspect GR` sets `selectedGrId`, clear restrictive filters if needed
  useEffect(() => {
    if (selectedGrId == null) return;
    const existsInAll = grs.some((g) => g.id === selectedGrId);
    const existsInFiltered = filteredGRs.some((g) => g.id === selectedGrId);
    if (existsInAll && !existsInFiltered) {
      setSearchTerm("");
      setDeptFilter("ALL");
      setEventTypeFilter("ALL");
    }
  }, [selectedGrId, grs]);

  const selectedGR =
    filteredGRs.find((g) => g.id === selectedGrId) || filteredGRs[0] || null;

  const isCorrigendum = (docType?: string) => {
    if (!docType) return false;
    const lower = docType.toLowerCase();
    return lower.includes("corrigendum") || lower.includes("shuddhipatrak");
  };

  const getReleaseCr = (gr: GRRecord) =>
    gr.current_sanctioned_release_crores ?? gr.total_amount_cr ?? 0;

  const getOutlayCr = (gr: GRRecord) => gr.total_scheme_outlay_crores ?? 0;

  const isPortalLandingUrl = (gr: GRRecord) =>
    Boolean(gr.gr_code?.startsWith("DEMO-")) ||
    Boolean(gr.source_url && gr.source_url.endsWith("/Government-Resolutions"));

  return (
    <div className="space-y-6">
      {/* Search & Filter Toolbar */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs flex flex-col md:flex-row gap-3 justify-between items-center">
        <div className="relative w-full md:w-96">
          <Search className="w-4 h-4 absolute left-3 top-3 text-slate-500" />
          <input
            id="gr-search-input"
            type="text"
            aria-label="Search Government Resolutions"
            placeholder="Search GR code, Marathi/English text, scheme, or product..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full pl-9 pr-4 py-2 text-xs bg-slate-50 border border-slate-300 rounded-lg text-slate-900 focus:outline-hidden focus:ring-2 focus:ring-red-500"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2 w-full md:w-auto">
          <div className="flex items-center space-x-1.5 bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-1.5 text-xs">
            <Filter className="w-3.5 h-3.5 text-slate-600" />
            <select
              id="filter-dept-select"
              aria-label="Filter by Department"
              value={deptFilter}
              onChange={(e) => setDeptFilter(e.target.value)}
              className="bg-transparent text-slate-800 font-semibold focus:outline-hidden"
            >
              <option value="ALL">All Departments</option>
              {departmentOptions.map((d) => (
                <option key={d.code} value={d.code}>
                  {d.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center space-x-1.5 bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-1.5 text-xs">
            <Layers className="w-3.5 h-3.5 text-slate-600" />
            <select
              id="filter-event-select"
              aria-label="Filter by Event Type"
              value={eventTypeFilter}
              onChange={(e) => setEventTypeFilter(e.target.value)}
              className="bg-transparent text-slate-800 font-semibold focus:outline-hidden"
            >
              <option value="ALL">All Event Types</option>
              <option value="fund_release">Fund Release / Disbursement</option>
              <option value="sanction">Administrative Sanction</option>
              <option value="capex">Capital Expenditure</option>
              <option value="subsidy">Subsidy Scheme</option>
              <option value="allocation">Budget Allocation</option>
            </select>
          </div>

          <div className="flex bg-slate-100 p-1 rounded-lg border border-slate-200" role="group" aria-label="Subject language">
            <button
              type="button"
              onClick={() => setLangView("EN")}
              className={`px-2.5 py-1 text-xs font-bold rounded-md transition-colors cursor-pointer ${
                langView === "EN"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              English
            </button>
            <button
              type="button"
              onClick={() => setLangView("MR")}
              className={`px-2.5 py-1 text-xs font-bold rounded-md transition-colors cursor-pointer ${
                langView === "MR"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              मराठी
            </button>
          </div>
        </div>
      </div>

      {/* Main Grid: GR List & Detail View */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Column: GR Cards List */}
        <div className="lg:col-span-7 space-y-3">
          <p className="text-xs text-slate-600 font-medium">
            Showing <strong>{filteredGRs.length}</strong> Resolution{filteredGRs.length === 1 ? "" : "s"}
          </p>

          {filteredGRs.length === 0 ? (
            <div className="bg-white rounded-xl border border-dashed border-slate-300 p-10 text-center space-y-2">
              <Building2 className="w-8 h-8 mx-auto text-slate-500" />
              <p className="text-xs font-bold text-slate-800">
                {grs.length === 0
                  ? "No Maharashtra GRs in database yet"
                  : "No Resolutions match your current filter"}
              </p>
              <p className="text-xs text-slate-600 max-w-md mx-auto">
                {grs.length === 0
                  ? "Use 'Sync Latest GRs' in the header to ingest live resolutions or toggle 'Preview Demo Dataset' to inspect showcase records."
                  : "Clear your search query or reset Department / Event filters."}
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {filteredGRs.map((gr) => {
                const isSelected = selectedGR?.id === gr.id;
                const docType = gr.document_type || "Fresh Sanction";
                const corrigendum = isCorrigendum(docType);
                const releaseCr = getReleaseCr(gr);
                const outlayCr = getOutlayCr(gr);
                const puneTags = gr.pune_region_match || [];
                const missingMr = langView === "MR" && !gr.subject_mr;

                return (
                  <div
                    key={gr.id}
                    id={`gr-item-${gr.id}`}
                    role="button"
                    tabIndex={0}
                    aria-pressed={isSelected}
                    onClick={() => {
                      onSelectGR(gr.id);
                      if (window.innerWidth < 1024) {
                        setTimeout(() => {
                          document
                            .getElementById("gr-detail-inspector")
                            ?.scrollIntoView({ behavior: "smooth", block: "start" });
                        }, 40);
                      }
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectGR(gr.id);
                      }
                    }}
                    className={`bg-white rounded-xl p-4 border transition-all cursor-pointer focus:outline-hidden focus:ring-2 focus:ring-red-500 ${
                      isSelected
                        ? "border-red-500 ring-2 ring-red-500/20 shadow-md"
                        : "border-slate-200 hover:border-slate-300 shadow-xs"
                    }`}
                  >
                    <div className="flex justify-between items-start gap-3">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="bg-slate-100 text-slate-800 text-[10px] font-extrabold px-2 py-0.5 rounded border border-slate-200">
                          {gr.department_code}
                        </span>
                        <span className="text-xs font-bold text-slate-700">
                          {gr.gr_number || gr.gr_code}
                        </span>
                        <span
                          title={getTermTooltip(docType)}
                          className={`text-[10px] font-extrabold px-2 py-0.5 rounded border inline-flex items-center space-x-1 ${
                            corrigendum
                              ? "bg-amber-100 text-amber-950 border-amber-300"
                              : "bg-emerald-50 text-emerald-900 border-emerald-200"
                          }`}
                        >
                          {corrigendum && <FileWarning className="w-3 h-3 mr-0.5" />}
                          <span>{docType}</span>
                        </span>
                        {gr.is_new_scheme && (
                          <span className="bg-red-100 text-red-800 text-[10px] font-extrabold px-1.5 py-0.5 rounded">
                            NEW SCHEME
                          </span>
                        )}
                      </div>

                      <div className="text-right shrink-0">
                        <div
                          className="text-[10px] uppercase font-bold text-slate-600"
                          title={TERM_TOOLTIPS["Current Sanctioned Release"]}
                        >
                          Sanctioned Release
                        </div>
                        <div className="text-base font-black text-slate-900">
                          ₹{releaseCr.toFixed(2)} Cr
                        </div>
                        {outlayCr > 0 && (
                          <div
                            className="text-[10px] font-semibold text-slate-600"
                            title={TERM_TOOLTIPS["Total Scheme Outlay"]}
                          >
                            Outlay: ₹{outlayCr.toFixed(1)} Cr
                          </div>
                        )}
                      </div>
                    </div>

                    <h4 className="text-xs font-bold text-slate-900 mt-2 leading-relaxed">
                      {langView === "EN"
                        ? gr.subject_en || gr.subject_mr
                        : gr.subject_mr || gr.subject_en}
                    </h4>
                    {missingMr && (
                      <span className="inline-block mt-1 text-[10px] font-semibold text-slate-600 bg-slate-100 px-1.5 py-0.5 rounded">
                        Marathi title unavailable in source &bull; showing English summary
                      </span>
                    )}

                    {(gr.kotak_gbd_product || puneTags.length > 0) && (
                      <div className="flex flex-wrap items-center gap-1.5 mt-2.5">
                        {gr.kotak_gbd_product && (
                          <span
                            title={getTermTooltip(gr.kotak_gbd_product)}
                            className="bg-sky-50 text-sky-900 border border-sky-200 text-[10px] font-bold px-2 py-0.5 rounded cursor-help"
                          >
                            Kotak Product: {gr.kotak_gbd_product}
                          </span>
                        )}
                        {puneTags.map((tag) => (
                          <span
                            key={tag}
                            className="bg-emerald-50 text-emerald-900 border border-emerald-200 text-[10px] font-bold px-2 py-0.5 rounded inline-flex items-center"
                          >
                            <MapPin className="w-2.5 h-2.5 mr-0.5" />
                            {tag}
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="flex items-center justify-between mt-3 pt-2.5 border-t border-slate-100 text-[11px] text-slate-600">
                      <span>Date: {gr.gr_date}</span>
                      <div className="flex items-center space-x-3">
                        <span>
                          Pune Score:{" "}
                          <strong className="text-emerald-800 font-bold">
                            {gr.pune_relevance_score}/100
                          </strong>
                        </span>
                        <span>
                          Banking Fit:{" "}
                          <strong className="text-slate-900 font-bold">
                            {gr.banking_opportunity_score}/100
                          </strong>
                        </span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Right Column: Deep-Dive Structured Intelligence Inspector */}
        <div id="gr-detail-inspector" className="lg:col-span-5 scroll-mt-16">
          {selectedGR ? (
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs sticky top-20 space-y-4">
              <div className="flex justify-between items-start border-b border-slate-200 pb-3 gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] font-extrabold bg-red-50 text-red-800 px-2 py-0.5 rounded border border-red-200 uppercase">
                      AI Intelligence Deep Dive
                    </span>
                    <span
                      title={getTermTooltip(selectedGR.document_type)}
                      className={`text-[10px] font-extrabold px-2 py-0.5 rounded border ${
                        isCorrigendum(selectedGR.document_type)
                          ? "bg-amber-100 text-amber-950 border-amber-300"
                          : "bg-slate-100 text-slate-800 border-slate-200"
                      }`}
                    >
                      {selectedGR.document_type || "Fresh Sanction"}
                    </span>
                  </div>
                  <h3 className="text-sm font-black text-slate-900 mt-1.5">
                    {selectedGR.gr_number}
                  </h3>
                  {selectedGR.gr_code && selectedGR.gr_code !== selectedGR.gr_number && (
                    <p className="text-[11px] font-mono text-slate-600">
                      Unique GR Code: {selectedGR.gr_code}
                    </p>
                  )}
                  <p className="text-xs text-slate-600">{selectedGR.department_name}</p>
                </div>

                <div className="text-right shrink-0">
                  <span
                    title={
                      selectedGR.verification_confidence === "Verify_PDF"
                        ? TERM_TOOLTIPS["Verify_PDF"]
                        : "Backed by an exact verbatim Marathi/English financial quote from the GR."
                    }
                    className={`inline-flex items-center space-x-1 text-[10px] font-extrabold px-2 py-0.5 rounded border cursor-help ${
                      selectedGR.verification_confidence === "Verify_PDF"
                        ? "bg-amber-100 text-amber-950 border-amber-300"
                        : "bg-emerald-50 text-emerald-900 border-emerald-200"
                    }`}
                  >
                    <ShieldCheck className="w-3 h-3" />
                    <span>
                      {formatVerificationLabel(selectedGR.verification_confidence)} (
                      {Math.round((selectedGR.ai_confidence || 0) * 100)}%)
                    </span>
                  </span>
                </div>
              </div>

              {/* Outlay vs Current Sanctioned Release Split */}
              <div className="grid grid-cols-2 gap-3">
                <div
                  className="bg-emerald-50/60 border border-emerald-200 rounded-lg p-3"
                  title={TERM_TOOLTIPS["Current Sanctioned Release"]}
                >
                  <span className="text-[10px] uppercase font-extrabold text-emerald-900 block">
                    Current Sanctioned Release
                  </span>
                  <span className="text-lg font-black text-emerald-950 mt-0.5 block">
                    ₹{getReleaseCr(selectedGR).toFixed(2)} Cr
                  </span>
                  <span className="text-[10px] text-emerald-800 font-medium">
                    Immediate Bankable Tranche
                  </span>
                </div>
                <div
                  className="bg-slate-50 border border-slate-200 rounded-lg p-3"
                  title={TERM_TOOLTIPS["Total Scheme Outlay"]}
                >
                  <span className="text-[10px] uppercase font-extrabold text-slate-600 block">
                    Total Scheme Outlay
                  </span>
                  <span className="text-lg font-black text-slate-900 mt-0.5 block">
                    ₹{getOutlayCr(selectedGR).toFixed(2)} Cr
                  </span>
                  <span className="text-[10px] text-slate-600 font-medium">
                    Overall Envelope / Provision
                  </span>
                </div>
              </div>

              {/* Kotak GBD Product & Pune Region Tags */}
              {(selectedGR.kotak_gbd_product ||
                (selectedGR.pune_region_match && selectedGR.pune_region_match.length > 0)) && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {selectedGR.kotak_gbd_product && (
                    <span
                      title={getTermTooltip(selectedGR.kotak_gbd_product)}
                      className="bg-sky-50 text-sky-900 border border-sky-200 text-xs font-bold px-2.5 py-1 rounded-md cursor-help"
                    >
                      Pitch: {selectedGR.kotak_gbd_product}
                    </span>
                  )}
                  {(selectedGR.pune_region_match || []).map((entity) => (
                    <span
                      key={entity}
                      className="bg-emerald-100 text-emerald-900 text-[11px] font-bold px-2 py-0.5 rounded-md inline-flex items-center"
                    >
                      <MapPin className="w-3 h-3 mr-1" />
                      {entity}
                    </span>
                  ))}
                </div>
              )}

              {/* Verbatim Financial Proof Quote Box */}
              <div className="bg-slate-900 text-slate-100 rounded-lg p-3.5 space-y-1.5 border border-slate-800">
                <div className="flex items-center justify-between text-[10px] uppercase tracking-wider font-bold text-slate-300">
                  <span className="inline-flex items-center space-x-1 text-emerald-400">
                    <Quote className="w-3.5 h-3.5" />
                    <span>Verbatim Financial Proof</span>
                  </span>
                  <span className="bg-slate-800 text-slate-200 px-2 py-0.5 rounded border border-slate-700">
                    {selectedGR.proof_page_number
                      ? `Page #${selectedGR.proof_page_number}`
                      : "GR Text Proof"}
                  </span>
                </div>
                <p className="text-xs font-mono leading-relaxed text-slate-100">
                  {selectedGR.verbatim_financial_proof
                    ? `“${selectedGR.verbatim_financial_proof}”`
                    : "No verbatim disbursement sentence recorded (administrative approval or manual PDF check)."}
                </p>
              </div>

              {/* 3-Pillar Reasoning */}
              <div className="space-y-2.5">
                <div className="bg-slate-50 border border-slate-200 rounded-lg p-3">
                  <div className="flex items-center space-x-1.5 text-xs font-bold text-slate-900 mb-1">
                    <CheckCircle className="w-4 h-4 text-sky-700" />
                    <span>1. Grounded Fact (Explicit GR Text)</span>
                  </div>
                  <p className="text-xs text-slate-700 leading-relaxed">
                    {selectedGR.reasoning_fact}
                  </p>
                </div>

                <div className="bg-amber-50/50 border border-amber-200 rounded-lg p-3">
                  <div className="flex items-center space-x-1.5 text-xs font-bold text-amber-950 mb-1">
                    <AlertCircle className="w-4 h-4 text-amber-700" />
                    <span>2. Commercial Inference (Fund Flow Impact)</span>
                  </div>
                  <p className="text-xs text-amber-900 leading-relaxed">
                    {selectedGR.reasoning_inference}
                  </p>
                </div>

                <div className="bg-red-50/50 border border-red-200 rounded-lg p-3">
                  <div className="flex items-center space-x-1.5 text-xs font-bold text-red-950 mb-1">
                    <Sparkles className="w-4 h-4 text-red-700" />
                    <span>3. Banking Prediction &amp; Kotak RM Action</span>
                  </div>
                  <p className="text-xs text-red-900 leading-relaxed">
                    {selectedGR.reasoning_prediction}
                  </p>
                </div>
              </div>

              {/* Financial Event Line Items */}
              {selectedGR.financial_events && selectedGR.financial_events.length > 0 && (
                <div>
                  <h4 className="text-xs font-bold text-slate-900 mb-2">
                    Financial Allocations Breakdown
                  </h4>
                  <div className="border border-slate-200 rounded-lg overflow-x-auto">
                    <table className="min-w-full text-xs divide-y divide-slate-200">
                      <thead className="bg-slate-50 text-slate-700">
                        <tr>
                          <th className="px-3 py-2 text-left font-bold">Agency</th>
                          <th className="px-3 py-2 text-left font-bold">Type</th>
                          <th className="px-3 py-2 text-right font-bold">Total</th>
                          <th className="px-3 py-2 text-right font-bold text-emerald-800">Pune</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {selectedGR.financial_events.map((ev, idx) => (
                          <tr key={idx}>
                            <td className="px-3 py-2 font-medium text-slate-900">{ev.agency}</td>
                            <td className="px-3 py-2 text-slate-600 capitalize">{ev.type}</td>
                            <td className="px-3 py-2 text-right font-bold text-slate-900 whitespace-nowrap">
                              ₹{Number(ev.amount_cr || 0).toFixed(1)} Cr
                            </td>
                            <td className="px-3 py-2 text-right font-bold text-emerald-800 whitespace-nowrap">
                              ₹{Number(ev.pune_component_cr || 0).toFixed(1)} Cr
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {selectedGR.source_url && (
                <div className="pt-1">
                  <a
                    href={selectedGR.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="w-full inline-flex justify-center items-center space-x-1.5 px-4 py-2 bg-slate-900 text-white text-xs font-bold rounded-lg hover:bg-slate-800 transition-colors"
                  >
                    <span>
                      {isPortalLandingUrl(selectedGR)
                        ? "Open Maharashtra GR Portal (gr.maharashtra.gov.in)"
                        : "Verify Original Maharashtra Gov Resolution PDF"}
                    </span>
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                </div>
              )}
            </div>
          ) : (
            <div className="bg-white rounded-xl border border-dashed border-slate-300 p-8 text-center text-slate-600">
              <Building2 className="w-8 h-8 mx-auto mb-2 opacity-60" />
              <p className="text-xs font-semibold">
                Select any Government Resolution on the left to inspect full AI-grounded financial intelligence.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

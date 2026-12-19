import React, { useState, useEffect, useRef } from "react";
import { MapPin, Building, RefreshCw, Eye } from "lucide-react";
import { GRRecord, PuneTargetAgency, PuneWatchResponse } from "../types";

interface PuneWatchProps {
  grs: GRRecord[];
  demoMode: boolean;
  onSelectGR: (id: number) => void;
  onEnableDemo?: () => void;
}

const EMPTY_PUNE_DATA: PuneWatchResponse = {
  pune_grs: [],
  target_agencies: [],
  total_pune_cr: 0.0,
};

function inferKotakPitch(agency: PuneTargetAgency): string {
  if (agency.product_target) return agency.product_target;
  if (agency.focus) return agency.focus;

  const key = `${agency.code || ""} ${agency.name || ""}`.toUpperCase();
  if (key.includes("SARTHI")) return "Fellowship DBT Mandate & SNA Nodal Account";
  if (key.includes("MIDC")) return "Industrial Corridor Land Escrow & Plot Allotment PG";
  if (key.includes("PMRDA")) return "Ring Road Land Escrow & Town Planning SPV Account";
  if (key.includes("PMC") || key.includes("PCMC"))
    return "Property Tax Digital CMS, Municipal Bonds & Salary Package";
  if (key.includes("METRO")) return "Transit Capex Escrow & Fare Collection Gateway";
  if (key.includes("SMART")) return "Smart City SPV Vendor Payout CMS";
  if (key.includes("ZP") || key.includes("ZILLA")) return "SNA-SPARSH & DPDC Nodal Accounts";
  return "Institutional CASA Float & Project Escrow Mandate";
}

export const PuneWatch: React.FC<PuneWatchProps> = ({ grs, demoMode, onSelectGR, onEnableDemo }) => {
  const [puneData, setPuneData] = useState<PuneWatchResponse>(EMPTY_PUNE_DATA);
  const [loading, setLoading] = useState<boolean>(true);
  const seqRef = useRef(0);

  useEffect(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    setPuneData(EMPTY_PUNE_DATA);

    const headers: Record<string, string> = demoMode
      ? { "X-Kotak-Data-Mode": "demo" }
      : {};

    fetch("/api/intelligence/pune", { headers })
      .then((res) => (res.ok ? res.json() : EMPTY_PUNE_DATA))
      .then((data) => {
        if (seq !== seqRef.current) return;
        setPuneData({
          pune_grs: Array.isArray(data?.pune_grs) ? data.pune_grs : [],
          target_agencies: Array.isArray(data?.target_agencies) ? data.target_agencies : [],
          total_pune_cr: Number(data?.total_pune_cr ?? 0),
        });
      })
      .catch(() => {
        if (seq !== seqRef.current) return;
        setPuneData(EMPTY_PUNE_DATA);
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [demoMode, grs]);

  const agencies = puneData.target_agencies;
  const puneGRs = puneData.pune_grs;

  return (
    <div className="space-y-6">
      {/* Pune Focus Header */}
      <div className="bg-gradient-to-r from-emerald-800 to-teal-900 text-white rounded-xl p-6 shadow-md">
        <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
          <div>
            <div className="inline-flex items-center space-x-1.5 bg-emerald-700/60 text-emerald-200 text-xs font-bold px-2.5 py-0.5 rounded-full mb-2">
              <MapPin className="w-3.5 h-3.5" />
              <span>Dedicated Regional Command</span>
            </div>
            <h2 className="text-xl font-black">Pune &amp; Western Maharashtra Opportunity Radar</h2>
            <p className="text-xs text-emerald-200 mt-1 max-w-2xl">
              Automated GR surveillance across PMRDA, PMC, PCMC, MahaMetro Pune, SARTHI Pune, ZP Pune, Pune Smart City, and Pune MIDC corridors (Hinjawadi, Chakan, Ranjangaon, Talegaon).
            </p>
          </div>
          <div className="bg-white/10 backdrop-blur-xs rounded-lg p-4 border border-white/20 text-center shrink-0 min-w-[165px]">
            <p className="text-[11px] uppercase tracking-wider text-emerald-200 font-bold">
              Pune Pipeline
            </p>
            <p id="pune-total-pipeline" className="text-2xl font-black text-white mt-0.5">
              ₹{puneData.total_pune_cr.toFixed(1)} Cr
            </p>
          </div>
        </div>
      </div>

      {/* Target Implementing Agencies Directory */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 bg-slate-50 flex justify-between items-center">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              Pune Implementing Agencies &amp; Key Banking Mandates
            </h3>
            <p className="text-xs text-slate-500">
              Tracked Pune Division corporations, authorities, SPVs, and MIDC industrial hubs
            </p>
          </div>
          <span className="text-xs font-bold bg-white text-slate-700 px-2.5 py-1 rounded-md border border-slate-200">
            {agencies.length} Pune Entities
          </span>
        </div>

        {loading ? (
          <div className="p-8 text-center text-xs text-slate-500 flex items-center justify-center space-x-2">
            <RefreshCw className="w-4 h-4 animate-spin text-emerald-600" />
            <span>Loading Pune Regional Agency Pipeline...</span>
          </div>
        ) : agencies.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No Pune implementing agencies returned yet.
          </div>
        ) : (
          <div className="divide-y divide-slate-200">
            {agencies.map((agency, index) => {
              const priority = (
                agency.priority ||
                agency.rating ||
                agency.kotak_opportunity_rating ||
                "HIGH"
              ).toUpperCase();
              const leadCr = Number(
                agency.lead_amount_cr ?? agency.total_fund_flow_cr ?? 0
              );
              const formattedLead = `₹${leadCr.toFixed(1)} Cr`;
              const agencyType =
                agency.type || agency.agency_type || "Government Implementing Agency";
              const contactLabel =
                agency.contact_target ||
                (agency.district
                  ? `Chief Executive / Finance Officer (${agency.district})`
                  : "Chief Accounts & Finance Officer");

              return (
                <div key={agency.code || agency.name || index} className="p-4 hover:bg-slate-50 transition-colors">
                  <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        {agency.code && (
                          <span className="text-[10px] font-mono font-bold bg-slate-100 text-slate-700 px-1.5 py-0.5 rounded border border-slate-200">
                            {agency.code}
                          </span>
                        )}
                        <span className="text-xs font-black text-slate-900">{agency.name}</span>
                        <span
                          className={`text-[10px] font-extrabold px-2 py-0.5 rounded ${
                            priority === "CRITICAL"
                              ? "bg-red-100 text-red-700"
                              : "bg-emerald-100 text-emerald-800"
                          }`}
                        >
                          {priority}
                        </span>
                      </div>
                      <p className="text-xs text-slate-500">{agencyType}</p>
                      <p className="text-xs text-slate-700 font-medium">
                        <strong>Target Decision Maker:</strong> {contactLabel}
                      </p>
                    </div>

                    <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
                      <div className="bg-slate-100 px-3 py-1.5 rounded-lg text-left sm:text-right min-w-[125px]">
                        <span className="text-[10px] font-bold uppercase text-slate-500 block">
                          Tracked Release Flow
                        </span>
                        <span className="text-sm font-black text-slate-900">{formattedLead}</span>
                      </div>
                      <div className="bg-emerald-50 text-emerald-900 border border-emerald-200 px-3 py-1.5 rounded-lg text-xs font-semibold max-w-xs">
                        <span className="text-[10px] uppercase font-bold text-emerald-700 block">
                          Pitch Target
                        </span>
                        {inferKotakPitch(agency)}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Active Pune Resolutions */}
      <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
        <div className="flex justify-between items-center">
          <h3 className="text-sm font-bold text-slate-900 flex items-center space-x-2">
            <Building className="w-4 h-4 text-emerald-700" />
            <span>Active Pune &amp; Western Maharashtra Resolutions</span>
          </h3>
          <span className="text-xs font-semibold text-slate-500">
            {puneGRs.length} Matching GR{puneGRs.length === 1 ? "" : "s"}
          </span>
        </div>

        {puneGRs.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/60 p-8 text-center text-xs text-slate-500 space-y-3">
            <p>
              0 Pune-tagged Government Resolutions in the current view. Run a live sync or preview the showcase Pune dataset (PMRDA, PMC, PCMC, SARTHI &amp; MIDCs).
            </p>
            {!demoMode && onEnableDemo && (
              <div>
                <button
                  type="button"
                  onClick={onEnableDemo}
                  className="inline-flex items-center space-x-1.5 px-3.5 py-2 text-xs font-bold rounded-lg bg-amber-100 text-amber-950 border border-amber-300 hover:bg-amber-200 transition-colors cursor-pointer"
                >
                  <Eye className="w-3.5 h-3.5" />
                  <span>Preview Showcase Pune Mandates</span>
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {puneGRs.map((gr) => {
              const releaseCr =
                gr.current_sanctioned_release_crores ?? gr.total_amount_cr ?? 0;
              return (
                <div
                  key={gr.id}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectGR(gr.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectGR(gr.id);
                    }
                  }}
                  className="bg-slate-50 hover:bg-emerald-50/40 border border-slate-200 hover:border-emerald-300 rounded-xl p-4 transition-all cursor-pointer space-y-2 focus:outline-hidden focus:ring-2 focus:ring-emerald-500"
                >
                  <div className="flex justify-between items-center">
                    <span className="text-[10px] font-extrabold bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded">
                      Pune Relevance: {gr.pune_relevance_score}/100
                    </span>
                    <span className="text-base font-black text-slate-900">
                      ₹{releaseCr.toFixed(2)} Cr
                    </span>
                  </div>
                  <h4 className="text-xs font-bold text-slate-900 leading-snug">
                    {gr.subject_en || gr.subject_mr}
                  </h4>
                  {(gr.pune_region_match || []).length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {(gr.pune_region_match || []).map((tag) => (
                        <span
                          key={tag}
                          className="text-[10px] font-bold bg-white border border-emerald-200 text-emerald-800 px-1.5 py-0.5 rounded"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}
                  <p className="text-[11px] text-slate-500">
                    {gr.gr_number} &bull; {gr.department_name}
                  </p>
                  <div className="pt-1 flex justify-between items-center text-[11px] text-emerald-700 font-semibold">
                    <span>{gr.kotak_gbd_product || "Inspect Mandate Fit"}</span>
                    <span>Inspect Intelligence &rarr;</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};

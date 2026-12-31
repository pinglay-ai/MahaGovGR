import React, { useState } from "react";
import { Users, MapPin, Sparkles, MessageSquare, ExternalLink, Globe, FileCheck2 } from "lucide-react";
import { OfficerRecord } from "../types";
import { TERM_TOOLTIPS } from "../glossary";

interface OfficerMovementsProps {
  officers: OfficerRecord[];
}

export const OfficerMovements: React.FC<OfficerMovementsProps> = ({ officers }) => {
  const [activeScript, setActiveScript] = useState<number | null>(null);

  const getSourceMeta = (sourceType?: string) => {
    const s = (sourceType || "").toLowerCase();
    if (s === "mahaias_gad" || s.includes("mahaias")) {
      return { label: "MahaIAS Official", cls: "bg-indigo-50 text-indigo-800 border-indigo-200", isGlobe: false };
    }
    if (s.includes("search") || s.includes("google") || s.includes("ground")) {
      return { label: "Google Search Grounded", cls: "bg-sky-50 text-sky-800 border-sky-200", isGlobe: true };
    }
    return { label: "GAD GR", cls: "bg-slate-100 text-slate-800 border-slate-200", isGlobe: false };
  };

  const getAvatarInitial = (name: string) => {
    const cleaned = (name || "").replace(/^(Shri\.?|Smt\.?|Dr\.?|Mr\.?|Ms\.?)\s+/i, "").trim();
    return cleaned[0]?.toUpperCase() || "O";
  };

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="bg-white rounded-xl border border-slate-200 p-6 shadow-xs flex justify-between items-center">
        <div>
          <h2 className="text-base font-black text-slate-900 flex items-center space-x-2">
            <Users className="w-5 h-5 text-blue-600" />
            <span>Senior IAS &amp; Class 1 Officer Transfer Radar</span>
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Directly synced from official GAD MahaIAS transfer orders (mahaias.maharashtra.gov.in) and GAD GRs, with optional grounded search backup for rapid signatory transitions.
          </p>
        </div>
        <span className="text-xs font-bold bg-blue-50 text-blue-800 px-3 py-1 rounded-full border border-blue-200">
          {officers.length} Senior Movement{officers.length === 1 ? "" : "s"} Tracked
        </span>
      </div>

      {officers.length === 0 ? (
        <div className="bg-white rounded-xl border border-dashed border-slate-300 p-10 text-center space-y-2">
          <Users className="w-8 h-8 mx-auto text-slate-400" />
          <p className="text-xs font-bold text-slate-800">
            0 IAS / Senior Officer Transfers Recorded in Current View
          </p>
          <p className="text-xs text-slate-500 max-w-md mx-auto">
            Live Production records only verified official MahaIAS notices, GAD transfer GRs, and URL-backed grounded notifications—never mock officers. Toggle Preview Demo Dataset to inspect showcase postings.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4">
          {officers.map((officer) => {
            const sourceMeta = getSourceMeta(officer.source_type);

            return (
              <div
                key={officer.id}
                className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4 hover:border-blue-300 transition-colors"
              >
                <div className="flex flex-col lg:flex-row justify-between items-start lg:items-center gap-3">
                  <div className="flex items-center space-x-3">
                    <div className="w-10 h-10 rounded-full bg-blue-100 text-blue-800 flex items-center justify-center font-bold text-sm shrink-0">
                      {getAvatarInitial(officer.name)}
                    </div>
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-sm font-black text-slate-900">{officer.name}</h3>
                        <span className="text-[10px] font-bold bg-slate-100 text-slate-700 px-2 py-0.5 rounded border border-slate-200">
                          {officer.cadre} {officer.batch_year || ""}
                        </span>
                        <span
                          className={`text-[10px] font-extrabold px-2 py-0.5 rounded border inline-flex items-center space-x-1 ${sourceMeta.cls}`}
                        >
                          {sourceMeta.isGlobe ? (
                            <Globe className="w-3 h-3 mr-0.5" />
                          ) : (
                            <FileCheck2 className="w-3 h-3 mr-0.5" />
                          )}
                          <span>{sourceMeta.label}</span>
                        </span>
                        {officer.is_pune_connection && (
                          <span className="text-[10px] font-extrabold bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded flex items-center">
                            <MapPin className="w-3 h-3 mr-0.5" />
                            Pune Post
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-slate-500 mt-0.5">
                        Transfer Date: {officer.transfer_date} &bull; Assigned RM:{" "}
                        <strong>{officer.assigned_rm || "Kotak GBD Desk"}</strong>
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center space-x-3">
                    {officer.source_url && (
                      <a
                        href={officer.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center space-x-1 text-xs font-bold bg-slate-900 text-white px-3 py-1.5 rounded-lg hover:bg-slate-800 transition-colors"
                      >
                        <span>Verified Source Order</span>
                        <ExternalLink className="w-3.5 h-3.5" />
                      </a>
                    )}
                    <div className="text-right">
                      <span className="text-[10px] uppercase font-bold text-slate-600 block">
                        Priority Score
                      </span>
                      <span className="text-sm font-black text-blue-700">
                        {officer.priority_score}/100
                      </span>
                    </div>
                    <div className="text-right border-l border-slate-200 pl-3">
                      <span className="text-[10px] uppercase font-bold text-slate-600 block">
                        Influence Score
                      </span>
                      <span className="text-sm font-black text-slate-900">
                        {officer.influence_score}/100
                      </span>
                    </div>
                  </div>
                </div>

                {/* Transition Path */}
                <div className="bg-slate-50 rounded-lg p-3 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs border border-slate-200">
                  <div>
                    <span className="text-[10px] uppercase font-bold text-slate-600 block">
                      Previous Charge
                    </span>
                    <span className="text-slate-700 font-medium">
                      {officer.previous_designation || "Prior State Assignment"}
                    </span>
                    {officer.previous_department && (
                      <span className="text-slate-500 block text-[11px]">
                        ({officer.previous_department})
                      </span>
                    )}
                  </div>
                  <div className="border-t md:border-t-0 md:border-l border-slate-200 pt-2 md:pt-0 md:pl-3">
                    <span className="text-[10px] uppercase font-bold text-emerald-700 block">
                      New Charge (Current)
                    </span>
                    <span className="text-slate-900 font-bold">{officer.current_designation}</span>
                    <span className="text-slate-700 block text-[11px]">
                      ({officer.current_department} - {officer.current_location})
                    </span>
                  </div>
                </div>

                {/* Action & Pitch Script */}
                <div className="space-y-2">
                  <div
                    className="bg-blue-50/50 border border-blue-200 rounded-lg p-3 flex items-start space-x-2 text-xs"
                    title={TERM_TOOLTIPS["Signatory Transition"]}
                  >
                    <Sparkles className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
                    <div>
                      <strong className="text-blue-900">
                        Recommended Engagement Strategy (Signatory Transition):
                      </strong>
                      <p className="text-blue-800 mt-0.5">{officer.action_recommended}</p>
                    </div>
                  </div>

                  <div className="flex justify-end">
                    <button
                      id={`pitch-btn-${officer.id}`}
                      onClick={() =>
                        setActiveScript(activeScript === officer.id ? null : officer.id)
                      }
                      className="text-xs font-bold text-slate-700 hover:text-slate-900 flex items-center space-x-1 cursor-pointer"
                    >
                      <MessageSquare className="w-3.5 h-3.5" />
                      <span>
                        {activeScript === officer.id
                          ? "Hide RM Pitch Script"
                          : "View Kotak RM Outreach Script"}
                      </span>
                    </button>
                  </div>

                  {activeScript === officer.id && (
                    <div className="bg-slate-900 text-white rounded-lg p-4 text-xs space-y-2 font-mono">
                      <p className="text-emerald-400 font-bold">
                        // Kotak RM Signatory Transition Script for {officer.name}:
                      </p>
                      <p className="text-slate-300">
                        &ldquo;Respected Sir/Ma&apos;am, heartiest congratulations on assuming charge as{" "}
                        {officer.current_designation}, {officer.current_department}. Kotak Mahindra
                        Bank&apos;s Government Business Division offers seamless DDO signatory transition,
                        SNA-SPARSH nodal dashboards, and real-time beneficiary disbursement systems
                        tailored for your department.&rdquo;
                      </p>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

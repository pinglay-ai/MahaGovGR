import React from "react";
import { ShieldAlert, Sparkles, History, Layers } from "lucide-react";
import { SchemeRecord } from "../types";
import { TERM_TOOLTIPS } from "../glossary";

interface SchemeTrackerProps {
  schemes: SchemeRecord[];
}

export const SchemeTracker: React.FC<SchemeTrackerProps> = ({ schemes }) => {
  return (
    <div className="space-y-6">
      <div className="bg-white rounded-xl border border-slate-200 p-6 shadow-xs flex justify-between items-center">
        <div>
          <h2 className="text-base font-black text-slate-900 flex items-center space-x-2">
            <ShieldAlert className="w-5 h-5 text-red-600" />
            <span>Maharashtra Government Scheme &amp; Policy Tracker</span>
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Tracking total scheme outlays vs. sanctioned YTD tranche releases for SNA-SPARSH and Single Nodal Account mandates.
          </p>
        </div>
        <span className="text-xs font-bold bg-slate-100 text-slate-800 px-3 py-1 rounded-full border border-slate-200">
          {schemes.length} Monitored Scheme{schemes.length === 1 ? "" : "s"}
        </span>
      </div>

      {schemes.length === 0 ? (
        <div className="bg-white rounded-xl border border-dashed border-slate-300 p-10 text-center space-y-2">
          <Layers className="w-8 h-8 mx-auto text-slate-400" />
          <p className="text-xs font-bold text-slate-800">
            0 Active Schemes Recorded in Current View
          </p>
          <p className="text-xs text-slate-500 max-w-md mx-auto">
            Schemes and multi-tranche release milestones populate automatically when scheme GRs are ingested in Live Production (or toggle Preview Demo Dataset to inspect sample scheme lifecycles).
          </p>
        </div>
      ) : (
        <div className="space-y-6">
          {schemes.map((scheme) => {
            const outlay = Number(scheme.total_allocation_cr || 0);
            const released = Number(scheme.released_cr || 0);
            const pct = outlay > 0 ? Math.min(100, Math.round((released / outlay) * 100)) : 0;

            return (
              <div
                key={scheme.id}
                className="bg-white rounded-xl border border-slate-200 p-6 shadow-xs space-y-5"
              >
                {/* Top Bar */}
                <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-3 border-b border-slate-100 pb-4">
                  <div>
                    <div className="flex items-center space-x-2">
                      {scheme.is_new ? (
                        <span className="bg-red-700 text-white text-[10px] font-extrabold px-2 py-0.5 rounded-full flex items-center space-x-1">
                          <Sparkles className="w-3 h-3 mr-1" />
                          <span>NEW SCHEME LAUNCH</span>
                        </span>
                      ) : (
                        <span className="bg-slate-100 text-slate-700 text-[10px] font-extrabold px-2 py-0.5 rounded-full">
                          ACTIVE SCHEME ({scheme.status || "Active"})
                        </span>
                      )}
                      <span className="text-xs text-slate-600 font-medium">
                        Dept: {scheme.department}
                      </span>
                    </div>
                    <h3 className="text-base font-black text-slate-900 mt-1">{scheme.name}</h3>
                  </div>

                  <div className="flex items-center space-x-4">
                    <div className="text-right" title={TERM_TOOLTIPS["Total Scheme Outlay"]}>
                      <span className="text-[10px] uppercase font-bold text-slate-600 block">
                        Total Scheme Outlay
                      </span>
                      <span className="text-lg font-black text-slate-900">
                        ₹{outlay.toFixed(1)} Cr
                      </span>
                    </div>
                    <div className="text-right border-l border-slate-200 pl-4" title={TERM_TOOLTIPS["Current Sanctioned Release"]}>
                      <span className="text-[10px] uppercase font-bold text-emerald-800 block">
                        Released YTD
                      </span>
                      <span className="text-lg font-black text-emerald-800">
                        ₹{released.toFixed(1)} Cr
                      </span>
                    </div>
                  </div>
                </div>

                {/* Outlay vs Released Progress */}
                {outlay > 0 && (
                  <div className="space-y-1">
                    <div className="flex justify-between text-[11px] font-semibold text-slate-600">
                      <span>Disbursement Utilization (Released YTD vs. Total Outlay)</span>
                      <span className="text-emerald-700 font-bold">{pct}% Released</span>
                    </div>
                    <div className="h-2 w-full bg-slate-100 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-emerald-600 rounded-full transition-all"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Scheme Details Grid */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
                  <div className="bg-slate-50 p-3 rounded-lg border border-slate-200">
                    <span className="text-slate-500 font-medium block">Coverage Scope</span>
                    <span className="font-bold text-slate-900 mt-0.5 block">
                      {scheme.coverage || "Statewide"}
                    </span>
                  </div>
                  <div className="bg-slate-50 p-3 rounded-lg border border-slate-200">
                    <span className="text-slate-500 font-medium block">Launch / Reference Date</span>
                    <span className="font-bold text-slate-900 mt-0.5 block">
                      {scheme.launch_date || "Tracked"}
                    </span>
                  </div>
                  <div
                    className="bg-slate-50 p-3 rounded-lg border border-slate-200"
                    title={TERM_TOOLTIPS["SNA-SPARSH"]}
                  >
                    <span className="text-slate-600 font-medium block">Kotak Banking Solution</span>
                    <span className="font-bold text-red-700 mt-0.5 block">
                      SNA-SPARSH / Single Nodal Account + MahaDBT API
                    </span>
                  </div>
                </div>

                {/* Tranche Allocation History */}
                {scheme.history && scheme.history.length > 0 && (
                  <div>
                    <h4 className="text-xs font-bold text-slate-900 mb-2 flex items-center space-x-1.5">
                      <History className="w-3.5 h-3.5 text-slate-600" />
                      <span>Tranche Allocation Milestones</span>
                    </h4>
                    <div className="border border-slate-200 rounded-lg overflow-x-auto">
                      <table className="min-w-full text-xs divide-y divide-slate-200">
                        <thead className="bg-slate-50 text-slate-700">
                          <tr>
                            <th className="px-4 py-2 text-left font-bold">Financial Year</th>
                            <th className="px-4 py-2 text-left font-bold">Milestone / Tranche</th>
                            <th className="px-4 py-2 text-left font-bold">Districts Covered</th>
                            <th className="px-4 py-2 text-right font-bold">Outlay</th>
                            <th className="px-4 py-2 text-right font-bold text-emerald-700">
                              Released
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {scheme.history.map((hist, idx) => (
                            <tr key={idx}>
                              <td className="px-4 py-2 font-bold text-slate-900">{hist.fy}</td>
                              <td className="px-4 py-2 text-slate-700">{hist.type}</td>
                              <td className="px-4 py-2 text-slate-500">{hist.districts}</td>
                              <td className="px-4 py-2 text-right font-bold text-slate-900">
                                ₹{Number(hist.allocated_cr || 0).toFixed(1)} Cr
                              </td>
                              <td className="px-4 py-2 text-right font-bold text-emerald-700">
                                ₹{Number(hist.released_cr || 0).toFixed(1)} Cr
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

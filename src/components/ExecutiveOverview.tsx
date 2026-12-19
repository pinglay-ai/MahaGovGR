import React, { useState } from "react";
import {
  AlertTriangle,
  TrendingUp,
  MapPin,
  FileCheck,
  CheckCircle2,
  UserCheck,
  ArrowUpRight,
  Zap,
  Building,
  RefreshCw,
  Eye,
  AlertCircle,
} from "lucide-react";
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid } from "recharts";
import { AlertRecord, SummaryMetrics } from "../types";
import { getTermTooltip, TERM_TOOLTIPS } from "../glossary";

interface ExecutiveOverviewProps {
  metrics: SummaryMetrics;
  alerts: AlertRecord[];
  demoMode: boolean;
  onRequirePin?: (actionLabel: string, retryCallback?: () => void) => void;
  onSelectGR: (grId: number) => void;
  onSyncNow: () => void;
  onEnableDemo: () => void;
  onAlertUpdated: (alertId: number, updates: Partial<AlertRecord>) => void;
}

const DEFAULT_RMS = [
  "Rahul Deshmukh (Zonal Head Pune)",
  "Pooja Kulkarni (Senior RM PMRDA)",
  "Amitabh Sen (Head GBD Mumbai)",
  "Suresh Patil (Senior RM PWD)",
  "Vikram Gokhale (VP Institutional Pune)",
];

const ALERT_STATUSES = ["New", "Assigned", "In Progress", "Closed"];

export const ExecutiveOverview: React.FC<ExecutiveOverviewProps> = ({
  metrics,
  alerts,
  demoMode,
  onRequirePin,
  onSelectGR,
  onSyncNow,
  onEnableDemo,
  onAlertUpdated,
}) => {
  const [savingAlertId, setSavingAlertId] = useState<number | null>(null);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [showClosed, setShowClosed] = useState<boolean>(false);

  const performAlertPatch = async (alertId: number, patch: { assigned_to_rm?: string; status?: string }) => {
    setSavingAlertId(alertId);
    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(demoMode ? { "X-Kotak-Data-Mode": "demo" } : {}),
      };
      const res = await fetch(`/api/intelligence/alerts/${alertId}`, {
        method: "PATCH",
        headers,
        credentials: "include",
        body: JSON.stringify(patch),
      });

      if (res.status === 401 && onRequirePin) {
        onRequirePin("Live Alert RM / Status Update", () => performAlertPatch(alertId, patch));
        return;
      }
      if (!res.ok) {
        throw new Error("Failed to persist alert update");
      }
      const updated = await res.json().catch(() => null);
      const savedRm = updated?.assigned_to_rm ?? patch.assigned_to_rm;
      const savedStatus = updated?.status ?? patch.status;
      onAlertUpdated(alertId, {
        ...(savedRm ? { assigned_to_rm: savedRm } : {}),
        ...(savedStatus ? { status: savedStatus } : {}),
      });
      setToastMsg(
        patch.status
          ? `Updated lead #${alertId} status to ${savedStatus}`
          : `Assigned lead #${alertId} to ${savedRm}`
      );
    } catch {
      setToastMsg("Could not save lead update. Please retry.");
    } finally {
      setSavingAlertId(null);
      setTimeout(() => setToastMsg(null), 3000);
    }
  };

  const deptData = metrics.department_breakdown || [];
  const activeDeptCount = deptData.filter((d) => d.amount > 0).length || deptData.length;
  const lastRun = metrics.last_run;
  const isLastRunFailed =
    lastRun && (lastRun.status?.toLowerCase() === "failed" || Boolean(lastRun.error_detail));

  const closedCount = alerts.filter((a) => a.status === "Closed").length;
  const visibleAlerts = showClosed ? alerts : alerts.filter((a) => a.status !== "Closed");

  const levelBadgeProps = (level: AlertRecord["level"]) => {
    if (level === "RED") {
      return { label: "RED ALERT", cls: "bg-red-700 text-white" };
    }
    if (level === "ORANGE") {
      return { label: "HIGH PRIORITY", cls: "bg-amber-100 text-amber-950 border border-amber-300" };
    }
    if (level === "YELLOW") {
      return { label: "MONITORING", cls: "bg-yellow-100 text-yellow-950 border border-yellow-300" };
    }
    return { label: "INFORMATIONAL", cls: "bg-emerald-100 text-emerald-900 border border-emerald-300" };
  };

  return (
    <div className="space-y-6">
      {toastMsg && (
        <div
          id="rm-assign-toast"
          role="status"
          className="fixed bottom-6 right-6 bg-slate-900 text-white text-xs font-semibold px-4 py-3 rounded-lg shadow-xl border border-slate-700 flex items-center space-x-2 z-50"
        >
          <CheckCircle2 className="w-4 h-4 text-emerald-400" />
          <span>{toastMsg}</span>
        </div>
      )}

      {isLastRunFailed && lastRun && (
        <div
          id="last-run-error-banner"
          className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start space-x-3 text-xs text-red-900"
        >
          <AlertCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
          <div className="flex-1">
            <p className="font-bold">
              Last Ingestion Run Reported Status: {lastRun.status}
              {lastRun.run_date ? ` (${lastRun.run_date})` : ""}
            </p>
            {lastRun.error_detail && (
              <p className="text-red-700 mt-0.5">{lastRun.error_detail}</p>
            )}
          </div>
        </div>
      )}

      {/* KPI Cards Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        <div className="bg-white rounded-xl p-4 border border-red-200 shadow-xs relative overflow-hidden">
          <div className="flex justify-between items-start">
            <div>
              <p className="text-[11px] uppercase tracking-wider font-bold text-red-700">RED Alerts (Act Today)</p>
              <h3 className="text-2xl font-black text-slate-900 mt-1">{metrics.red_alerts_count}</h3>
            </div>
            <div className="p-2 bg-red-50 text-red-700 rounded-lg">
              <AlertTriangle className="w-5 h-5" />
            </div>
          </div>
          <p className="text-[11px] text-red-700 font-semibold mt-2 flex items-center">
            <span
              className={`inline-block w-2 h-2 rounded-full bg-red-600 mr-1.5 ${
                metrics.red_alerts_count > 0 ? "animate-ping" : ""
              }`}
            />
            {metrics.red_alerts_count > 0 ? "Immediate Action Required" : "0 Critical Sanctions Pending"}
          </p>
        </div>

        <div
          className="bg-white rounded-xl p-4 border border-slate-200 shadow-xs"
          title={TERM_TOOLTIPS["Current Sanctioned Release"]}
        >
          <div className="flex justify-between items-start">
            <div>
              <p className="text-[11px] uppercase tracking-wider font-bold text-slate-600 underline decoration-dotted underline-offset-2">
                Sanctioned Releases
              </p>
              <h3 className="text-2xl font-black text-slate-900 mt-1">₹{metrics.total_funds_cr.toFixed(1)} Cr</h3>
            </div>
            <div className="p-2 bg-sky-50 text-sky-700 rounded-lg">
              <TrendingUp className="w-5 h-5" />
            </div>
          </div>
          <p className="text-[11px] text-slate-600 mt-2" title={TERM_TOOLTIPS["Total Scheme Outlay"]}>
            {metrics.total_outlay_cr && metrics.total_outlay_cr > 0
              ? `Envelope Outlay: ₹${metrics.total_outlay_cr.toFixed(1)} Cr`
              : `Across ${activeDeptCount} Active Department${activeDeptCount === 1 ? "" : "s"}`}
          </p>
        </div>

        <div className="bg-white rounded-xl p-4 border border-emerald-200 shadow-xs bg-emerald-50/20">
          <div className="flex justify-between items-start">
            <div>
              <p className="text-[11px] uppercase tracking-wider font-bold text-emerald-800">Pune Regional Pipeline</p>
              <h3 className="text-2xl font-black text-emerald-950 mt-1">₹{metrics.pune_pipeline_cr.toFixed(1)} Cr</h3>
            </div>
            <div className="p-2 bg-emerald-100 text-emerald-800 rounded-lg">
              <MapPin className="w-5 h-5" />
            </div>
          </div>
          <p className="text-[11px] text-emerald-800 font-semibold mt-2">PMRDA, PMC, PCMC, SARTHI &amp; MIDCs</p>
        </div>

        <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-xs">
          <div className="flex justify-between items-start">
            <div>
              <p className="text-[11px] uppercase tracking-wider font-bold text-slate-600">GRs Ingested</p>
              <h3 className="text-2xl font-black text-slate-900 mt-1">{metrics.total_grs_count}</h3>
            </div>
            <div className="p-2 bg-indigo-50 text-indigo-700 rounded-lg">
              <FileCheck className="w-5 h-5" />
            </div>
          </div>
          <p className="text-[11px] text-slate-600 mt-2">
            {metrics.total_grs_count > 0
              ? `AI Extraction Confidence: ${Math.round(metrics.avg_confidence_pct ?? 0)}%`
              : lastRun?.status
              ? `Last Run: ${lastRun.status}`
              : "Awaiting live GR sync"}
          </p>
        </div>

        <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-xs">
          <div className="flex justify-between items-start">
            <div>
              <p className="text-[11px] uppercase tracking-wider font-bold text-slate-600">IAS Transfers Tracked</p>
              <h3 className="text-2xl font-black text-slate-900 mt-1">{metrics.officers_tracked_count}</h3>
            </div>
            <div className="p-2 bg-amber-50 text-amber-700 rounded-lg">
              <UserCheck className="w-5 h-5" />
            </div>
          </div>
          <p className="text-[11px] text-amber-800 font-semibold mt-2">GAD Orders &amp; Search Grounded</p>
        </div>
      </div>

      {/* Priority Action Radar */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 bg-slate-50/70 flex flex-wrap justify-between items-center gap-3">
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Priority Action Radar (Kotak RM Outreach Pipeline)
            </h2>
            <p className="text-xs text-slate-600 mt-0.5">
              High-value fund motions &amp; scheme sanctions requiring engagement within 24–48 hours.
            </p>
          </div>
          <div className="flex items-center space-x-2">
            {closedCount > 0 && (
              <button
                type="button"
                onClick={() => setShowClosed((v) => !v)}
                className="text-xs font-semibold text-slate-700 hover:text-slate-950 bg-white px-2.5 py-1 rounded-md border border-slate-200 cursor-pointer"
              >
                {showClosed ? "Hide Closed" : `Show Closed (${closedCount})`}
              </button>
            )}
            <span className="text-xs font-semibold text-slate-700 bg-white px-2.5 py-1 rounded-md border border-slate-200">
              {visibleAlerts.length} Active Lead{visibleAlerts.length === 1 ? "" : "s"}
            </span>
          </div>
        </div>

        {visibleAlerts.length === 0 ? (
          <div className="p-8 text-center space-y-3">
            <p className="text-sm font-bold text-slate-800">
              {alerts.length > 0
                ? "All current leads are marked Closed"
                : "No Government Resolutions ingested in Live Production yet"}
            </p>
            <p className="text-xs text-slate-600 max-w-lg mx-auto">
              {alerts.length > 0
                ? "Click 'Show Closed' above to review completed mandates or sync fresh Maharashtra GRs."
                : "Live Production starts strictly clean with zero synthetic rows. Trigger a live Maharashtra GR sync or switch on the isolated Demo Dataset for presentation walkthroughs."}
            </p>
            <div className="flex flex-wrap justify-center gap-3 pt-1">
              <button
                type="button"
                onClick={onSyncNow}
                className="inline-flex items-center space-x-1.5 px-4 py-2 text-xs font-bold rounded-lg bg-[#C7222A] text-white hover:bg-[#A6181F] transition-colors cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                <span>Sync Latest Live GRs</span>
              </button>
              {!demoMode && (
                <button
                  type="button"
                  onClick={onEnableDemo}
                  className="inline-flex items-center space-x-1.5 px-4 py-2 text-xs font-bold rounded-lg bg-amber-100 text-amber-950 border border-amber-300 hover:bg-amber-200 transition-colors cursor-pointer"
                >
                  <Eye className="w-3.5 h-3.5" />
                  <span>Preview Demo Dataset</span>
                </button>
              )}
            </div>
          </div>
        ) : (
          <div className="divide-y divide-slate-200">
            {visibleAlerts.map((alert) => {
              const isRed = alert.level === "RED";
              const badge = levelBadgeProps(alert.level);
              const currentRm = alert.assigned_to_rm || DEFAULT_RMS[0];
              const currentStatus = ALERT_STATUSES.includes(alert.status) ? alert.status : "New";
              const rmOptions = DEFAULT_RMS.includes(currentRm)
                ? DEFAULT_RMS
                : [currentRm, ...DEFAULT_RMS];

              return (
                <div
                  key={alert.id}
                  id={`alert-card-${alert.id}`}
                  className={`p-5 transition-colors ${
                    isRed ? "bg-red-50/25 hover:bg-red-50/40" : "hover:bg-slate-50/70"
                  }`}
                >
                  <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                    <div className="flex items-start space-x-3.5 lg:w-3/4">
                      <div className="shrink-0 text-center min-w-[92px]">
                        <span
                          className={`inline-block text-[10px] uppercase font-extrabold px-2 py-0.5 rounded-sm ${badge.cls}`}
                        >
                          {badge.label}
                        </span>
                        <div className="text-xl font-black text-slate-900 mt-1">
                          ₹{alert.amount_cr.toFixed(1)} Cr
                        </div>
                      </div>

                      <div className="space-y-1.5 flex-1">
                        <h3 className="text-sm font-bold text-slate-900 leading-snug">
                          {alert.title}
                        </h3>
                        <p className="text-xs text-slate-600 leading-relaxed">{alert.summary}</p>

                        <div className="bg-white border border-slate-200 rounded-lg p-2.5 mt-2 space-y-1.5">
                          <div className="flex items-center text-xs text-red-700 font-semibold">
                            <Zap className="w-3.5 h-3.5 mr-1.5 shrink-0 text-red-600" />
                            <span>Action Required: {alert.action_required}</span>
                          </div>
                          <div className="flex items-center text-xs text-slate-700 font-medium">
                            <span className="font-bold text-slate-900 mr-1.5">
                              Target Kotak Product:
                            </span>
                            <span
                              title={getTermTooltip(alert.recommended_banking_product)}
                              className="bg-sky-50 text-sky-900 px-2 py-0.5 rounded font-semibold border border-sky-200 text-[11px] cursor-help"
                            >
                              {alert.recommended_banking_product}
                            </span>
                          </div>
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-col sm:flex-row lg:flex-col items-stretch sm:items-end gap-2 shrink-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          id={`select-rm-${alert.id}`}
                          aria-label={`Assign Relationship Manager for alert ${alert.id}`}
                          value={currentRm}
                          disabled={savingAlertId === alert.id}
                          onChange={(e) =>
                            performAlertPatch(alert.id, { assigned_to_rm: e.target.value })
                          }
                          className="text-xs font-semibold bg-white border border-slate-300 rounded-md px-2.5 py-1.5 text-slate-800 focus:outline-hidden focus:ring-2 focus:ring-red-500 disabled:opacity-60"
                        >
                          {rmOptions.map((rm) => (
                            <option key={rm} value={rm}>
                              {rm}
                            </option>
                          ))}
                        </select>

                        <select
                          id={`select-status-${alert.id}`}
                          aria-label={`Workflow status for alert ${alert.id}`}
                          value={currentStatus}
                          disabled={savingAlertId === alert.id}
                          onChange={(e) =>
                            performAlertPatch(alert.id, { status: e.target.value })
                          }
                          className="text-xs font-semibold bg-slate-50 border border-slate-300 rounded-md px-2 py-1.5 text-slate-800 focus:outline-hidden focus:ring-2 focus:ring-red-500 disabled:opacity-60"
                        >
                          {ALERT_STATUSES.map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>

                        <button
                          id={`view-gr-btn-${alert.id}`}
                          type="button"
                          onClick={() => onSelectGR(alert.gr_id)}
                          className="inline-flex items-center space-x-1 px-3 py-1.5 bg-slate-900 text-white rounded-md text-xs font-semibold hover:bg-slate-800 transition-colors cursor-pointer"
                        >
                          <span>Inspect GR</span>
                          <ArrowUpRight className="w-3.5 h-3.5" />
                        </button>
                      </div>
                      <span className="text-[11px] text-slate-600 font-medium text-right">
                        Banking Fit:{" "}
                        <strong className="text-slate-900">
                          {alert.banking_opportunity_score}/100
                        </strong>{" "}
                        &bull; Pune Score:{" "}
                        <strong className="text-emerald-800">{alert.pune_score}/100</strong>
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Department Allocation Breakdown & Banking Product Mapping */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-5 shadow-xs">
          <div className="flex justify-between items-center mb-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                Department Fund Release Volume (₹ Cr)
              </h3>
              <p className="text-xs text-slate-600">
                Sanctioned release volume vs. Pune regional component
              </p>
            </div>
            <div className="flex items-center space-x-3 text-xs font-medium text-slate-700">
              <span className="flex items-center">
                <span className="w-2.5 h-2.5 bg-slate-800 rounded-xs mr-1" /> Total
              </span>
              <span className="flex items-center">
                <span className="w-2.5 h-2.5 bg-emerald-600 rounded-xs mr-1" /> Pune Region
              </span>
            </div>
          </div>

          {deptData.length > 0 ? (
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={deptData} margin={{ top: 10, right: 10, left: -20, bottom: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E2E8F0" />
                  <XAxis dataKey="code" tick={{ fontSize: 11, fill: "#334155" }} interval={0} />
                  <YAxis tick={{ fontSize: 11, fill: "#334155" }} />
                  <Tooltip
                    formatter={(val: any) => [`₹${Number(val).toFixed(1)} Cr`, ""]}
                    labelFormatter={(_, payload) => payload?.[0]?.payload?.name || ""}
                    contentStyle={{
                      backgroundColor: "#0F172A",
                      color: "#FFF",
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  />
                  <Bar dataKey="amount" fill="#1E293B" radius={[4, 4, 0, 0]} name="Total Sanction" />
                  <Bar dataKey="pune" fill="#059669" radius={[4, 4, 0, 0]} name="Pune Component" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-64 w-full rounded-lg border border-dashed border-slate-200 bg-slate-50/60 flex flex-col items-center justify-center p-6 text-center space-y-2.5">
              <p className="text-xs font-bold text-slate-700">
                0 Department Sanctions Recorded in Current View
              </p>
              <p className="text-[11px] text-slate-600 max-w-sm">
                Department release bars are computed dynamically from real database GRs—never hardcoded.
              </p>
              <div className="flex items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={onSyncNow}
                  className="px-3 py-1.5 text-xs font-bold rounded-md bg-slate-900 text-white hover:bg-slate-800 cursor-pointer"
                >
                  Sync Latest Live GRs
                </button>
                {!demoMode && (
                  <button
                    type="button"
                    onClick={onEnableDemo}
                    className="px-3 py-1.5 text-xs font-bold rounded-md bg-amber-100 text-amber-950 border border-amber-300 hover:bg-amber-200 cursor-pointer"
                  >
                    Preview Demo Dataset
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <h3 className="text-sm font-bold text-slate-900 flex items-center">
            <Building className="w-4 h-4 mr-2 text-red-600" />
            <span>Kotak GBD Product Arsenal</span>
          </h3>

          <div className="space-y-3 text-xs">
            <div className="p-3 bg-slate-50 rounded-lg border border-slate-200">
              <p className="font-bold text-slate-900">1. SNA-SPARSH &amp; Single Nodal Accounts</p>
              <p className="text-slate-600 mt-0.5">
                Just-in-time RBI e-Kuber &amp; PFMS drawing limit controls for Centrally Sponsored &amp; State schemes.
              </p>
            </div>
            <div className="p-3 bg-slate-50 rounded-lg border border-slate-200">
              <p className="font-bold text-slate-900">2. Project Escrow &amp; SPV Accounts</p>
              <p className="text-slate-600 mt-0.5">
                PMRDA Ring Road land acquisition, MahaMetro Pune &amp; MIDC industrial corridor disbursements.
              </p>
            </div>
            <div className="p-3 bg-slate-50 rounded-lg border border-slate-200">
              <p className="font-bold text-slate-900">3. MahaDBT, CASA Float &amp; Signatory Transition</p>
              <p className="text-slate-600 mt-0.5">
                High-speed beneficiary subsidy APIs and rapid DDO mandate onboarding on IAS transfers.
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

import React, { useState, useEffect, useRef } from "react";
import { AlertTriangle, CheckCircle2, Info, ArrowRight, X, Database, Lock, RefreshCw } from "lucide-react";
import { Header } from "./components/Header";
import { ExecutiveOverview } from "./components/ExecutiveOverview";
import { FundFlowExplorer } from "./components/FundFlowExplorer";
import { PuneWatch } from "./components/PuneWatch";
import { SchemeTracker } from "./components/SchemeTracker";
import { OfficerMovements } from "./components/OfficerMovements";
import { LiveAIAnalyzer } from "./components/LiveAIAnalyzer";
import { DailyEmailPreview } from "./components/DailyEmailPreview";
import { SummaryMetrics, AlertRecord, GRRecord, SchemeRecord, OfficerRecord } from "./types";

const DEMO_STORAGE_KEY = "kotak_gbd_demo_mode";

const EMPTY_METRICS: SummaryMetrics = {
  mode: "production",
  storage_backend: "connecting",
  total_grs_count: 0,
  total_funds_cr: 0.0,
  total_outlay_cr: 0.0,
  pune_pipeline_cr: 0.0,
  red_alerts_count: 0,
  orange_alerts_count: 0,
  officers_tracked_count: 0,
  schemes_count: 0,
  avg_confidence_pct: 0,
  last_updated: "",
  last_run: null,
  department_breakdown: [],
};

interface SyncNotice {
  tone: "success" | "info" | "warning" | "error";
  message: string;
}

export function App() {
  const [activeTab, setActiveTab] = useState("overview");
  const [demoMode, setDemoMode] = useState<boolean>(() => {
    try {
      return sessionStorage.getItem(DEMO_STORAGE_KEY) === "true";
    } catch {
      return false;
    }
  });
  const [metrics, setMetrics] = useState<SummaryMetrics>(EMPTY_METRICS);
  const [alerts, setAlerts] = useState<AlertRecord[]>([]);
  const [grs, setGrs] = useState<GRRecord[]>([]);
  const [schemes, setSchemes] = useState<SchemeRecord[]>([]);
  const [officers, setOfficers] = useState<OfficerRecord[]>([]);
  const [selectedGrId, setSelectedGrId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [syncNotice, setSyncNotice] = useState<SyncNotice | null>(null);
  const [pinRequired, setPinRequired] = useState<boolean>(false);
  const [actionUnlocked, setActionUnlocked] = useState<boolean>(false);
  const [pinModalOpen, setPinModalOpen] = useState<boolean>(false);
  const [pinActionLabel, setPinActionLabel] = useState<string>("Team Actions");
  const [pinInput, setPinInput] = useState<string>("");
  const [pinError, setPinError] = useState<string | null>(null);
  const [pinSubmitting, setPinSubmitting] = useState<boolean>(false);
  const pendingActionRef = useRef<(() => void) | null>(null);
  const modalCardRef = useRef<HTMLDivElement | null>(null);
  const fetchSeqRef = useRef(0);

  const getModeHeaders = (isDemo: boolean): Record<string, string> =>
    isDemo ? { "X-Kotak-Data-Mode": "demo" } : {};

  const closePinModal = () => {
    setPinModalOpen(false);
    pendingActionRef.current = null;
  };

  useEffect(() => {
    if (!pinModalOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closePinModal();
        return;
      }
      if (e.key === "Tab" && modalCardRef.current) {
        const focusables = modalCardRef.current.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pinModalOpen]);

  const requestActionPin = (actionLabel: string, retryCallback?: () => void) => {
    setActionUnlocked(false);
    setPinActionLabel(actionLabel);
    pendingActionRef.current = retryCallback || null;
    setPinInput("");
    setPinError(null);
    setPinModalOpen(true);
  };

  const handleUnlockSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pinInput.trim()) {
      setPinError("Please enter the Kotak GBD Team Passcode.");
      return;
    }
    setPinSubmitting(true);
    setPinError(null);
    try {
      const res = await fetch("/api/auth/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ passcode: pinInput.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setPinError(data?.detail || "Incorrect Kotak GBD Team Passcode.");
        return;
      }
      setActionUnlocked(true);
      setPinRequired(Boolean(data?.pin_required ?? true));
      setPinModalOpen(false);
      setPinInput("");
      const nextFn = pendingActionRef.current;
      pendingActionRef.current = null;
      if (nextFn) {
        setTimeout(() => nextFn(), 20);
      }
    } catch (err: any) {
      setPinError(err?.message || "Could not verify passcode with server.");
    } finally {
      setPinSubmitting(false);
    }
  };

  const handleLockActions = async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
    } catch {
      // ignore network error on logout
    }
    setActionUnlocked(false);
  };

  const fetchAllData = async (isDemo: boolean = demoMode, showSkeleton: boolean = false) => {
    const seq = ++fetchSeqRef.current;
    const headers = getModeHeaders(isDemo);
    if (showSkeleton) {
      setIsLoading(true);
    }
    setLoadError(null);

    try {
      const [authRes, sumRes, alertRes, grRes, schemeRes, officerRes] = await Promise.all([
        fetch("/api/auth/session", { credentials: "include" }),
        fetch("/api/intelligence/summary", { headers, credentials: "include" }),
        fetch("/api/intelligence/alerts", { headers }),
        fetch("/api/intelligence/grs", { headers }),
        fetch("/api/intelligence/schemes", { headers }),
        fetch("/api/intelligence/officers", { headers }),
      ]);

      if (seq !== fetchSeqRef.current) return;

      if (!sumRes.ok) {
        throw new Error(`Dashboard summary returned HTTP ${sumRes.status}.`);
      }

      if (authRes.ok) {
        const authJson = await authRes.json();
        setPinRequired(Boolean(authJson.pin_required));
        setActionUnlocked(Boolean(authJson.unlocked));
      }
      const sumJson = await sumRes.json();
      setMetrics({ ...EMPTY_METRICS, ...sumJson });
      if (alertRes.ok) setAlerts(await alertRes.json());
      if (grRes.ok) setGrs(await grRes.json());
      if (schemeRes.ok) setSchemes(await schemeRes.json());
      if (officerRes.ok) setOfficers(await officerRes.json());
    } catch (err: any) {
      if (seq === fetchSeqRef.current) {
        setLoadError(err?.message || "Unable to load intelligence data from server.");
      }
    } finally {
      if (seq === fetchSeqRef.current) {
        setIsLoading(false);
      }
    }
  };

  useEffect(() => {
    fetchAllData(demoMode, true);
  }, [demoMode]);

  const handleToggleDemoMode = (nextDemo: boolean) => {
    setDemoMode(nextDemo);
    setSelectedGrId(null);
    setSyncNotice(null);
    setIsLoading(true);
    setMetrics({
      ...EMPTY_METRICS,
      mode: nextDemo ? "demo" : "production",
      storage_backend: nextDemo ? "demo_sandbox" : "connecting",
    });
    setAlerts([]);
    setGrs([]);
    setSchemes([]);
    setOfficers([]);
    try {
      if (nextDemo) {
        sessionStorage.setItem(DEMO_STORAGE_KEY, "true");
      } else {
        sessionStorage.removeItem(DEMO_STORAGE_KEY);
      }
    } catch {
      // Ignore storage access errors in restricted contexts
    }
  };

  const executeSyncPipeline = async () => {
    setIsRefreshing(true);
    setSyncNotice(null);
    try {
      const res = await fetch("/api/sync-now", {
        method: "POST",
        headers: getModeHeaders(demoMode),
        credentials: "include",
      });
      if (res.status === 401) {
        requestActionPin("Live Maharashtra GR Ingestion Sync", () => executeSyncPipeline());
        return;
      }
      const data = await res.json().catch(() => ({}));

      if (data.status === "DemoMode") {
        setSyncNotice({
          tone: "warning",
          message:
            data.message ||
            "Preview Demo Dataset is active. Switch back to Live Production to trigger real Maharashtra GR ingestion.",
        });
      } else if (data.status === "Dispatched") {
        setSyncNotice({
          tone: "info",
          message:
            data.message ||
            "GitHub Actions cloud ingestion worker (daily_run.yml) dispatched. Live Turso records will refresh automatically once processing completes.",
        });
        await fetchAllData(demoMode);
      } else if (!res.ok || data.status === "Failed") {
        setSyncNotice({
          tone: "error",
          message:
            data.error_detail ||
            data.message ||
            data.detail ||
            "Live ingestion encountered a connectivity error with Maharashtra GR sources.",
        });
        await fetchAllData(demoMode);
      } else if (data.status === "Running") {
        setSyncNotice({
          tone: "info",
          message: data.message || "A live ingestion sync is already running in the background.",
        });
      } else {
        const count = data.grs_processed ?? data.new_grs ?? 0;
        const tierLabel = data.ingestion_tier ? ` via ${data.ingestion_tier}` : "";
        setSyncNotice({
          tone: "success",
          message:
            data.message ||
            `Live sync completed${tierLabel}: ${count} Government Resolution(s) processed.`,
        });
        await fetchAllData(demoMode);
      }
    } catch (err: any) {
      setSyncNotice({
        tone: "error",
        message: err?.message || "Unable to reach /api/sync-now.",
      });
    } finally {
      setIsRefreshing(false);
    }
  };

  const handleSelectTab = (nextTab: string) => {
    setActiveTab(nextTab);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const handleInspectGR = (grId: number) => {
    setSelectedGrId(grId);
    setActiveTab("fund_flow");
    setTimeout(() => {
      if (window.innerWidth < 1024) {
        document.getElementById("gr-detail-inspector")?.scrollIntoView({ behavior: "smooth", block: "start" });
      } else {
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    }, 60);
  };

  const handleAlertUpdated = (alertId: number, updates: Partial<AlertRecord>) => {
    setAlerts((prev) => prev.map((a) => (a.id === alertId ? { ...a, ...updates } : a)));
  };

  const storageBadgeLabel =
    demoMode || metrics.storage_backend === "demo_sandbox"
      ? "Demo Sandbox"
      : metrics.storage_backend === "turso_cloud"
      ? "Turso Cloud"
      : metrics.storage_backend === "connecting"
      ? "Connecting..."
      : "Local SQLite WAL";

  const activeModelLabel = metrics.gemini_model || "gemini-3.8-flash";

  return (
    <div className="min-h-screen bg-slate-100/70 text-slate-900 flex flex-col font-sans">
      <Header
        activeTab={activeTab}
        setActiveTab={handleSelectTab}
        redAlertCount={metrics.red_alerts_count}
        onRefresh={executeSyncPipeline}
        isRefreshing={isRefreshing}
        demoMode={demoMode}
        onToggleDemoMode={handleToggleDemoMode}
        pinRequired={pinRequired}
        actionUnlocked={actionUnlocked}
        onLock={handleLockActions}
      />

      {/* Team Action PIN Modal */}
      {pinModalOpen && (
        <div
          id="action-pin-modal"
          role="dialog"
          aria-modal="true"
          aria-labelledby="pin-modal-title"
          className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-xs flex items-center justify-center p-4"
        >
          <div
            ref={modalCardRef}
            className="bg-white rounded-2xl border border-slate-200 shadow-2xl max-w-md w-full overflow-hidden"
          >
            <div className="bg-[#C7222A] text-white px-5 py-4 flex items-center justify-between">
              <div className="flex items-center space-x-2">
                <Lock className="w-4 h-4" />
                <h3 id="pin-modal-title" className="text-sm font-extrabold tracking-tight">
                  Kotak GBD Team Passcode Required
                </h3>
              </div>
              <button
                type="button"
                onClick={closePinModal}
                className="text-white/90 hover:text-white cursor-pointer"
                aria-label="Close passcode prompt"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleUnlockSubmit} className="p-5 space-y-4">
              <p className="text-xs text-slate-600 leading-relaxed">
                All dashboard tabs, Demo Dataset toggle, and Live AI Analyzer are open for evaluation. Enter your{" "}
                <strong>Team Passcode</strong> to authorize{" "}
                <span className="font-bold text-slate-900">{pinActionLabel}</span>.
              </p>
              <div>
                <label
                  htmlFor="kotak-pin-input"
                  className="text-xs font-bold text-slate-700 block mb-1"
                >
                  Team Access Passcode
                </label>
                <input
                  id="kotak-pin-input"
                  type="password"
                  autoFocus
                  value={pinInput}
                  onChange={(e) => setPinInput(e.target.value)}
                  placeholder="Enter TEAM_ACCESS_PASSCODE..."
                  className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg px-3 py-2.5 text-slate-900 font-semibold focus:outline-hidden focus:ring-2 focus:ring-red-500"
                />
              </div>
              {pinError && (
                <div
                  id="kotak-pin-error"
                  role="alert"
                  className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-xs font-semibold text-red-700"
                >
                  {pinError}
                </div>
              )}
              <div className="flex items-center justify-end space-x-2 pt-1">
                <button
                  type="button"
                  onClick={closePinModal}
                  className="px-3.5 py-2 rounded-lg text-xs font-bold text-slate-700 hover:bg-slate-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  id="kotak-pin-submit-btn"
                  type="submit"
                  disabled={pinSubmitting}
                  className="px-4 py-2 rounded-lg text-xs font-bold bg-[#C7222A] hover:bg-[#A6181F] text-white disabled:opacity-50 cursor-pointer"
                >
                  {pinSubmitting ? "Verifying..." : "Unlock & Continue"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Full-Width Quarantine Banner when Preview Demo Dataset is Active */}
      {demoMode && (
        <div
          id="demo-quarantine-banner"
          className="bg-amber-400 text-slate-950 border-b border-amber-500 shadow-xs"
        >
          <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-2.5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 text-xs">
            <div className="flex items-center space-x-2 font-bold">
              <AlertTriangle className="w-4 h-4 shrink-0 text-slate-950" />
              <span>
                PREVIEW DEMO DATASET ACTIVE — Showing isolated showcase records for presentation. Live Turso production database &amp; morning briefings remain 100% untouched.
              </span>
            </div>
            <button
              id="exit-demo-mode-btn"
              type="button"
              onClick={() => handleToggleDemoMode(false)}
              className="inline-flex items-center space-x-1 px-3 py-1 rounded-md bg-slate-950 text-white font-bold hover:bg-slate-800 transition-colors shrink-0 cursor-pointer"
            >
              <span>Return to Live Production</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Network Load Error Banner */}
      {loadError && (
        <div className="max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 pt-4">
          <div
            id="load-error-banner"
            role="alert"
            className="rounded-lg px-4 py-3 border bg-red-50 border-red-200 text-red-900 text-xs font-semibold flex items-center justify-between gap-3"
          >
            <div className="flex items-center space-x-2">
              <AlertTriangle className="w-4 h-4 text-red-600 shrink-0" />
              <span>{loadError}</span>
            </div>
            <button
              type="button"
              onClick={() => fetchAllData(demoMode, true)}
              className="inline-flex items-center space-x-1 px-3 py-1 rounded bg-red-700 text-white font-bold hover:bg-red-800 cursor-pointer shrink-0"
            >
              <RefreshCw className="w-3 h-3" />
              <span>Retry</span>
            </button>
          </div>
        </div>
      )}

      {/* Sync / Pipeline Status Banner */}
      {syncNotice && (
        <div className="max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 pt-4">
          <div
            id="sync-status-banner"
            className={`rounded-lg px-4 py-3 border text-xs font-semibold flex items-center justify-between gap-3 ${
              syncNotice.tone === "success"
                ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                : syncNotice.tone === "warning"
                ? "bg-amber-50 border-amber-200 text-amber-900"
                : syncNotice.tone === "error"
                ? "bg-red-50 border-red-200 text-red-900"
                : "bg-sky-50 border-sky-200 text-sky-900"
            }`}
          >
            <div className="flex items-center space-x-2">
              {syncNotice.tone === "success" ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              ) : syncNotice.tone === "info" ? (
                <Info className="w-4 h-4 text-sky-600 shrink-0" />
              ) : (
                <AlertTriangle className="w-4 h-4 shrink-0" />
              )}
              <span>{syncNotice.message}</span>
            </div>
            <button
              type="button"
              onClick={() => setSyncNotice(null)}
              className="text-slate-600 hover:text-slate-900 cursor-pointer"
              aria-label="Dismiss notice"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      <main className="max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6 flex-1">
        {isLoading && (activeTab === "overview" || activeTab === "fund_flow" || activeTab === "schemes" || activeTab === "officers") ? (
          <div id="dashboard-loading-skeleton" className="space-y-6 animate-pulse" aria-busy="true">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
              {[1, 2, 3, 4, 5].map((n) => (
                <div key={n} className="bg-white rounded-xl p-5 border border-slate-200 h-28 space-y-3">
                  <div className="h-3 bg-slate-200 rounded w-2/3" />
                  <div className="h-7 bg-slate-200 rounded w-1/2" />
                  <div className="h-2.5 bg-slate-100 rounded w-3/4" />
                </div>
              ))}
            </div>
            <div className="bg-white rounded-xl border border-slate-200 p-6 space-y-4">
              <div className="h-4 bg-slate-200 rounded w-64" />
              {[1, 2, 3].map((n) => (
                <div key={n} className="h-20 bg-slate-100 rounded-lg" />
              ))}
            </div>
          </div>
        ) : (
          <>
            {activeTab === "overview" && (
              <ExecutiveOverview
                metrics={metrics}
                alerts={alerts}
                demoMode={demoMode}
                onRequirePin={requestActionPin}
                onSelectGR={handleInspectGR}
                onSyncNow={executeSyncPipeline}
                onEnableDemo={() => handleToggleDemoMode(true)}
                onAlertUpdated={handleAlertUpdated}
              />
            )}

            {activeTab === "fund_flow" && (
              <FundFlowExplorer
                grs={grs}
                selectedGrId={selectedGrId}
                onSelectGR={setSelectedGrId}
              />
            )}

            {activeTab === "pune_watch" && (
              <PuneWatch
                grs={grs}
                demoMode={demoMode}
                onSelectGR={handleInspectGR}
                onEnableDemo={() => handleToggleDemoMode(true)}
              />
            )}

            {activeTab === "schemes" && <SchemeTracker schemes={schemes} />}

            {activeTab === "officers" && <OfficerMovements officers={officers} />}

            {activeTab === "ai_analyzer" && (
              <LiveAIAnalyzer
                demoMode={demoMode}
                geminiModel={activeModelLabel}
                onRequirePin={requestActionPin}
              />
            )}

            {activeTab === "email" && (
              <DailyEmailPreview
                demoMode={demoMode}
                pinRequired={pinRequired}
                actionUnlocked={actionUnlocked}
                onRequirePin={requestActionPin}
              />
            )}
          </>
        )}
      </main>

      <footer className="bg-white border-t border-slate-200 py-4 mt-auto">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 space-y-2">
          <div className="flex flex-col sm:flex-row justify-between items-center text-xs text-slate-600 gap-2">
            <div>
              <strong>Kotak Mahindra Bank &bull; Government Business Division</strong> (Maharashtra &amp; Pune Regional Watch)
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span>
                Sources:{" "}
                <code className="bg-slate-100 px-1 py-0.5 rounded text-slate-800 font-bold">
                  gr.maharashtra.gov.in
                </code>{" "}
                +{" "}
                <code className="bg-slate-100 px-1 py-0.5 rounded text-slate-800 font-bold">
                  orgpedia/mahGRs
                </code>
              </span>
              <span>&bull;</span>
              <span className="font-semibold text-slate-800">
                AI: Google {activeModelLabel} Multimodal PDF
              </span>
              <span>&bull;</span>
              <span
                id="footer-storage-badge"
                className={`inline-flex items-center space-x-1 px-2 py-0.5 rounded-full font-bold border ${
                  storageBadgeLabel === "Demo Sandbox"
                    ? "bg-amber-50 text-amber-900 border-amber-300"
                    : storageBadgeLabel === "Turso Cloud"
                    ? "bg-emerald-50 text-emerald-900 border-emerald-300"
                    : "bg-slate-100 text-slate-800 border-slate-300"
                }`}
              >
                <Database className="w-3 h-3" />
                <span>{storageBadgeLabel}</span>
              </span>
            </div>
          </div>
          <p id="prototype-disclaimer" className="text-[11px] text-slate-600 text-center sm:text-left">
            Independent hackathon prototype built on 100% public Government of Maharashtra resolutions; institutional banking labels illustrate a GBD workflow and are not affiliated with or endorsed by Kotak Mahindra Bank Ltd.
          </p>
        </div>
      </footer>
    </div>
  );
}

export default App;

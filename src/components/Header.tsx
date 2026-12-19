import React from "react";
import { Building2, RefreshCw, Sparkles, MapPin, FileText, Users, Mail, ShieldAlert } from "lucide-react";

interface HeaderProps {
  activeTab: string;
  setActiveTab: (tab: string) => void;
  redAlertCount: number;
  onRefresh: () => void;
  isRefreshing: boolean;
  demoMode: boolean;
  onToggleDemoMode: (nextValue: boolean) => void;
}

export const Header: React.FC<HeaderProps> = ({
  activeTab,
  setActiveTab,
  redAlertCount,
  onRefresh,
  isRefreshing,
  demoMode,
  onToggleDemoMode,
}) => {
  const navItems = [
    { id: "overview", label: "Executive Overview", icon: Building2, badge: redAlertCount > 0 ? `${redAlertCount} RED` : null },
    { id: "fund_flow", label: "Fund Flow & GRs", icon: FileText },
    { id: "pune_watch", label: "Pune Regional Watch", icon: MapPin },
    { id: "schemes", label: "Scheme Tracker", icon: ShieldAlert },
    { id: "officers", label: "IAS Transfers", icon: Users },
    { id: "ai_analyzer", label: "Live AI Workbench", icon: Sparkles },
    { id: "email", label: "Daily Email Briefing", icon: Mail },
  ];

  return (
    <header className="bg-white border-b border-slate-200 sticky top-0 z-50 shadow-xs">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* Top Brand Bar */}
        <div className="flex flex-wrap justify-between items-center py-3 gap-3">
          <div className="flex items-center space-x-3">
            <div className="bg-[#C7222A] text-white p-2 rounded-lg font-black text-lg tracking-tight flex items-center shadow-xs">
              <span className="text-white font-bold">KOTAK</span>
              <span className="text-xs ml-1 bg-white/20 px-1.5 py-0.5 rounded font-normal">GBD</span>
            </div>
            <div>
              <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                <h1 className="text-base sm:text-lg font-extrabold text-slate-900 leading-tight">
                  Maharashtra Government Business Intelligence Monitor
                </h1>
                <span
                  id="data-mode-pill"
                  className={`inline-flex items-center space-x-1 text-[10px] font-extrabold px-2 py-0.5 rounded-full border uppercase tracking-wide ${
                    demoMode
                      ? "bg-amber-100 text-amber-900 border-amber-300"
                      : "bg-emerald-100 text-emerald-900 border-emerald-300"
                  }`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      demoMode ? "bg-amber-500" : "bg-emerald-500 animate-pulse"
                    }`}
                  />
                  <span>{demoMode ? "DEMO" : "LIVE"}</span>
                </span>
              </div>
              <p className="text-xs text-slate-500 font-medium">
                Government Business Division &bull; Regional Watch: Pune &amp; Western Maharashtra
              </p>
            </div>
          </div>

          <div className="flex items-center flex-wrap gap-2.5">
            {/* Preview Demo Dataset Switch */}
            <div className="flex items-center space-x-2 bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1.5">
              <span className="text-xs font-semibold text-slate-700 select-none">
                Preview Demo Dataset
              </span>
              <button
                id="demo-mode-toggle"
                type="button"
                role="switch"
                aria-checked={demoMode}
                aria-label="Preview Demo Dataset"
                onClick={() => onToggleDemoMode(!demoMode)}
                className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
                  demoMode ? "bg-amber-500" : "bg-slate-300 hover:bg-slate-400"
                }`}
              >
                <span
                  className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow-xs transition-transform ${
                    demoMode ? "translate-x-4.5" : "translate-x-1"
                  }`}
                />
              </button>
            </div>

            <button
              id="header-refresh-btn"
              onClick={onRefresh}
              disabled={isRefreshing}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold rounded-md bg-[#C7222A] text-white hover:bg-[#A6181F] transition-colors disabled:opacity-50 shadow-xs cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? "animate-spin" : ""}`} />
              <span>{isRefreshing ? "Syncing Live GRs..." : "Sync Latest GRs"}</span>
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <nav className="flex space-x-1 overflow-x-auto py-2 no-scrollbar border-t border-slate-100">
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                id={`nav-tab-${item.id}`}
                onClick={() => setActiveTab(item.id)}
                className={`flex items-center space-x-2 px-3.5 py-2 text-xs font-semibold rounded-lg whitespace-nowrap transition-all cursor-pointer ${
                  isActive
                    ? "bg-slate-900 text-white shadow-xs"
                    : "text-slate-600 hover:text-slate-900 hover:bg-slate-100"
                }`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.label}</span>
                {item.badge && (
                  <span className="bg-red-500 text-white text-[10px] px-1.5 py-0.2 rounded-full font-bold animate-pulse">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>
    </header>
  );
};

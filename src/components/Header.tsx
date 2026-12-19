import React, { useEffect, useRef, useState } from "react";
import {
  Building2,
  RefreshCw,
  Sparkles,
  MapPin,
  FileText,
  Users,
  Mail,
  ShieldAlert,
  ChevronLeft,
  ChevronRight,
  LockOpen,
} from "lucide-react";

interface HeaderProps {
  activeTab: string;
  setActiveTab: (tab: string) => void;
  redAlertCount: number;
  onRefresh: () => void;
  isRefreshing: boolean;
  demoMode: boolean;
  onToggleDemoMode: (nextValue: boolean) => void;
  pinRequired?: boolean;
  actionUnlocked?: boolean;
  onLock?: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  activeTab,
  setActiveTab,
  redAlertCount,
  onRefresh,
  isRefreshing,
  demoMode,
  onToggleDemoMode,
  pinRequired = false,
  actionUnlocked = false,
  onLock,
}) => {
  const navRef = useRef<HTMLElement | null>(null);
  const [canScrollLeft, setCanScrollLeft] = useState(false);
  const [canScrollRight, setCanScrollRight] = useState(false);

  const navItems = [
    {
      id: "overview",
      label: "Executive Overview",
      icon: Building2,
      badge: redAlertCount > 0 ? `${redAlertCount} RED` : null,
    },
    { id: "fund_flow", label: "Fund Flow & GRs", icon: FileText },
    { id: "pune_watch", label: "Pune Regional Watch", icon: MapPin },
    { id: "schemes", label: "Scheme Tracker", icon: ShieldAlert },
    { id: "officers", label: "IAS Transfers", icon: Users },
    { id: "ai_analyzer", label: "Live AI Workbench", icon: Sparkles },
    { id: "email", label: "Daily Email Briefing", icon: Mail },
  ];

  const updateScrollState = () => {
    const el = navRef.current;
    if (!el) return;
    setCanScrollLeft(el.scrollLeft > 6);
    setCanScrollRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 6);
  };

  useEffect(() => {
    updateScrollState();
    const el = navRef.current;
    if (!el) return;
    el.addEventListener("scroll", updateScrollState, { passive: true });
    window.addEventListener("resize", updateScrollState);
    return () => {
      el.removeEventListener("scroll", updateScrollState);
      window.removeEventListener("resize", updateScrollState);
    };
  }, []);

  useEffect(() => {
    const activeBtn = document.getElementById(`nav-tab-${activeTab}`);
    activeBtn?.scrollIntoView({ behavior: "smooth", inline: "nearest", block: "nearest" });
    const t = setTimeout(updateScrollState, 180);
    return () => clearTimeout(t);
  }, [activeTab]);

  const scrollTabsBy = (delta: number) => {
    navRef.current?.scrollBy({ left: delta, behavior: "smooth" });
  };

  return (
    <>
      <header className="bg-white border-b border-slate-100 md:sticky md:top-0 md:z-50 md:border-slate-200 md:shadow-xs">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex flex-wrap justify-between items-center py-2.5 sm:py-3 gap-2.5">
            <div className="flex items-center space-x-3">
              <div className="bg-[#C7222A] text-white px-2.5 py-1.5 rounded-lg font-black text-base sm:text-lg tracking-tight flex items-center shadow-xs">
                <span className="text-white font-bold">KOTAK</span>
                <span className="text-xs ml-1 bg-white/20 px-1.5 py-0.5 rounded font-normal">GBD</span>
              </div>
              <div>
                <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                  <h1 className="text-sm sm:text-lg font-extrabold text-slate-900 leading-tight">
                    Maharashtra Government Business Intelligence Monitor
                  </h1>
                  <span
                    id="data-mode-pill"
                    className={`inline-flex items-center space-x-1 text-[10px] font-extrabold px-2 py-0.5 rounded-full border uppercase tracking-wide ${
                      demoMode
                        ? "bg-amber-100 text-amber-950 border-amber-300"
                        : "bg-emerald-100 text-emerald-900 border-emerald-300"
                    }`}
                  >
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        demoMode ? "bg-amber-600" : "bg-emerald-600 animate-pulse"
                      }`}
                    />
                    <span>{demoMode ? "DEMO" : "LIVE"}</span>
                  </span>
                </div>
                <p className="text-xs text-slate-600 font-medium hidden sm:block">
                  Government Business Division &bull; Regional Watch: Pune &amp; Western Maharashtra
                </p>
              </div>
            </div>

            <div className="flex items-center flex-wrap gap-2">
              {pinRequired && actionUnlocked && onLock && (
                <button
                  id="header-lock-session-btn"
                  type="button"
                  onClick={onLock}
                  title="Clear Team Passcode session cookie"
                  className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs font-bold rounded-lg bg-emerald-50 text-emerald-900 border border-emerald-300 hover:bg-emerald-100 transition-colors cursor-pointer"
                >
                  <LockOpen className="w-3.5 h-3.5 text-emerald-700" />
                  <span>Unlocked &bull; Lock</span>
                </button>
              )}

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
                    demoMode ? "bg-amber-600" : "bg-slate-400 hover:bg-slate-500"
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
                type="button"
                onClick={onRefresh}
                disabled={isRefreshing}
                className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold rounded-md bg-[#C7222A] text-white hover:bg-[#A6181F] transition-colors disabled:opacity-50 shadow-xs cursor-pointer"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? "animate-spin" : ""}`} />
                <span>{isRefreshing ? "Syncing Live GRs..." : "Sync Latest GRs"}</span>
              </button>
            </div>
          </div>

          {/* Desktop Navigation Tabs (inside sticky header on md+) */}
          <div className="hidden md:flex items-center relative border-t border-slate-100">
            {canScrollLeft && (
              <button
                type="button"
                onClick={() => scrollTabsBy(-220)}
                aria-label="Scroll navigation tabs left"
                className="absolute left-0 z-10 h-8 w-7 flex items-center justify-center bg-gradient-to-r from-white via-white to-transparent text-slate-700 hover:text-slate-950 cursor-pointer"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
            )}
            <nav
              ref={navRef}
              aria-label="Dashboard sections"
              className="flex space-x-1 overflow-x-auto py-2 no-scrollbar w-full"
            >
              {navItems.map((item) => {
                const Icon = item.icon;
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    id={`nav-tab-${item.id}`}
                    type="button"
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => setActiveTab(item.id)}
                    className={`flex items-center space-x-2 px-3.5 py-2 text-xs font-semibold rounded-lg whitespace-nowrap transition-all cursor-pointer ${
                      isActive
                        ? "bg-slate-900 text-white shadow-xs"
                        : "text-slate-700 hover:text-slate-950 hover:bg-slate-100"
                    }`}
                  >
                    <Icon className="w-4 h-4" />
                    <span>{item.label}</span>
                    {item.badge && (
                      <span className="bg-red-700 text-white text-[10px] px-1.5 py-0.5 rounded-full font-bold">
                        {item.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </nav>
            {canScrollRight && (
              <button
                type="button"
                onClick={() => scrollTabsBy(220)}
                aria-label="Scroll navigation tabs right"
                className="absolute right-0 z-10 h-8 w-7 flex items-center justify-center bg-gradient-to-l from-white via-white to-transparent text-slate-700 hover:text-slate-950 cursor-pointer"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
            )}
          </div>
        </div>
      </header>

      {/* Compact Sticky Tab Bar on Mobile (<md) — saves ~40% vertical viewport height */}
      <div className="md:hidden sticky top-0 z-40 bg-white/95 backdrop-blur-xs border-b border-slate-200 shadow-xs">
        <div className="px-3 flex items-center">
          <nav
            aria-label="Mobile dashboard sections"
            className="flex space-x-1 overflow-x-auto py-2 no-scrollbar w-full"
          >
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={isActive ? "page" : undefined}
                  onClick={() => setActiveTab(item.id)}
                  className={`flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap transition-all cursor-pointer ${
                    isActive
                      ? "bg-slate-900 text-white shadow-xs"
                      : "text-slate-700 hover:text-slate-950 hover:bg-slate-100"
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{item.label}</span>
                  {item.badge && (
                    <span className="bg-red-700 text-white text-[10px] px-1.5 py-0.5 rounded-full font-bold">
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>
      </div>
    </>
  );
};

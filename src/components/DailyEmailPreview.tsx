import React, { useState, useEffect, useRef } from "react";
import { Mail, Copy, CheckCircle2, Send, Clock, UserCheck, AlertTriangle, RefreshCw } from "lucide-react";

interface DailyEmailPreviewProps {
  demoMode: boolean;
  pinRequired?: boolean;
  actionUnlocked?: boolean;
  onRequirePin?: (actionLabel: string, retryCallback?: () => void) => void;
}

interface DispatchOutcome {
  sent: boolean;
  transport: string;
  message: string;
  isError?: boolean;
}

export const DailyEmailPreview: React.FC<DailyEmailPreviewProps> = ({
  demoMode,
  pinRequired = false,
  actionUnlocked = true,
  onRequirePin,
}) => {
  const [emailData, setEmailData] = useState<{
    subject: string;
    html: string;
    recipient?: string;
    schedule?: string;
  } | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [dispatching, setDispatching] = useState<boolean>(false);
  const [copiedSubject, setCopiedSubject] = useState(false);
  const [copiedHtml, setCopiedHtml] = useState(false);
  const [dispatchOutcome, setDispatchOutcome] = useState<DispatchOutcome | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    setEmailData(null);
    setDispatchOutcome(null);

    const headers: Record<string, string> = demoMode
      ? { "X-Kotak-Data-Mode": "demo" }
      : {};

    fetch("/api/intelligence/email-preview", { headers })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (seq !== seqRef.current) return;
        setEmailData(data);
      })
      .catch((err) => {
        console.error("Failed to load email preview:", err);
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [demoMode]);

  const handleCopySubject = () => {
    if (emailData?.subject) {
      navigator.clipboard.writeText(emailData.subject);
      setCopiedSubject(true);
      setTimeout(() => setCopiedSubject(false), 2000);
    }
  };

  const handleCopyHtml = () => {
    if (emailData?.html) {
      navigator.clipboard.writeText(emailData.html);
      setCopiedHtml(true);
      setTimeout(() => setCopiedHtml(false), 2000);
    }
  };

  const performDispatch = async () => {
    setDispatching(true);
    setDispatchOutcome(null);
    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(demoMode ? { "X-Kotak-Data-Mode": "demo" } : {}),
      };
      const res = await fetch("/api/send-email", {
        method: "POST",
        headers,
        credentials: "include",
        body: JSON.stringify({}),
      });
      if (res.status === 401 && onRequirePin) {
        onRequirePin("Live Briefing Email Dispatch", () => performDispatch());
        return;
      }
      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        setDispatchOutcome({
          sent: false,
          transport: data.transport || "blocked",
          message:
            data.detail ||
            data.message ||
            "Email dispatch blocked (disable Preview Demo Dataset to send live briefings).",
          isError: true,
        });
        return;
      }

      setDispatchOutcome({
        sent: Boolean(data.sent),
        transport: data.transport || "unknown",
        message:
          data.message ||
          (data.sent
            ? "Briefing dispatched via configured email transport."
            : "Saved preview locally (configure RESEND_API_KEY or SMTP_HOST to send live emails)."),
      });
    } catch (err: any) {
      setDispatchOutcome({
        sent: false,
        transport: "network_error",
        message: err?.message || "Failed to contact /api/send-email.",
        isError: true,
      });
    } finally {
      setDispatching(false);
    }
  };

  const handleDispatch = () => {
    if (pinRequired && !actionUnlocked && onRequirePin) {
      onRequirePin("Live Briefing Email Dispatch", () => performDispatch());
      return;
    }
    performDispatch();
  };

  const recipientLabel = emailData?.recipient || "Configured ALERT_RECIPIENT_EMAILS";
  const scheduleLabel = emailData?.schedule || "Daily Automated Run: 08:00 AM IST (02:30 UTC)";

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-xl border border-slate-200 p-6 shadow-xs flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <h2 className="text-base font-black text-slate-900 flex items-center space-x-2">
            <Mail className="w-5 h-5 text-red-600" />
            <span>Daily Intelligence Email Briefing (Kotak GBD Format)</span>
          </h2>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1.5 text-xs text-slate-600">
            <span className="flex items-center space-x-1 font-semibold text-amber-800 bg-amber-50 px-2 py-0.5 rounded border border-amber-200">
              <Clock className="w-3.5 h-3.5 text-amber-600" />
              <span>{scheduleLabel}</span>
            </span>
            <span className="flex items-center space-x-1 font-semibold text-slate-700 bg-slate-100 px-2 py-0.5 rounded border border-slate-200">
              <UserCheck className="w-3.5 h-3.5 text-slate-600" />
              <span>Recipient: {recipientLabel}</span>
            </span>
          </div>
        </div>

        <div className="flex items-center space-x-2">
          <button
            id="dispatch-briefing-btn"
            onClick={handleDispatch}
            disabled={dispatching}
            className="inline-flex items-center space-x-1.5 px-3.5 py-2 bg-[#C7222A] text-white rounded-lg text-xs font-bold hover:bg-[#A6181F] transition-colors disabled:opacity-50 shadow-xs cursor-pointer"
          >
            <Send className={`w-3.5 h-3.5 ${dispatching ? "animate-pulse" : ""}`} />
            <span>{dispatching ? "Dispatching..." : "Send Test Briefing"}</span>
          </button>
        </div>
      </div>

      {dispatchOutcome && (
        <div
          id="email-dispatch-result"
          className={`p-3.5 rounded-lg border text-xs font-semibold flex items-start space-x-2.5 ${
            dispatchOutcome.sent
              ? "bg-emerald-50 text-emerald-900 border-emerald-200"
              : dispatchOutcome.isError
              ? "bg-red-50 text-red-900 border-red-200"
              : "bg-amber-50 text-amber-900 border-amber-200"
          }`}
        >
          {dispatchOutcome.sent ? (
            <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
          ) : (
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          )}
          <div className="space-y-0.5">
            <div>
              <strong>Status:</strong> {dispatchOutcome.sent ? "Delivered" : "Not Sent Live"} &bull;{" "}
              <strong>Transport:</strong>{" "}
              <code className="px-1 py-0.5 rounded bg-white/70 font-mono">
                {dispatchOutcome.transport}
              </code>
            </div>
            <div>{dispatchOutcome.message}</div>
          </div>
        </div>
      )}

      {loading ? (
        <div className="bg-white rounded-xl border border-slate-200 p-10 text-center text-xs text-slate-500 flex items-center justify-center space-x-2">
          <RefreshCw className="w-4 h-4 animate-spin text-red-600" />
          <span>Rendering {demoMode ? "Demo Showcase" : "Live Production"} Email Briefing...</span>
        </div>
      ) : emailData ? (
        <div className="space-y-4">
          {/* Subject Line Bar */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs flex items-center justify-between gap-3">
            <div className="flex items-center space-x-2 overflow-hidden">
              <span className="text-[10px] font-extrabold uppercase bg-slate-100 text-slate-700 px-2 py-0.5 rounded border border-slate-200 shrink-0">
                Email Subject
              </span>
              <span className="text-xs font-mono font-bold text-slate-900 truncate">
                {emailData.subject}
              </span>
            </div>
            <button
              id="copy-subject-btn"
              onClick={handleCopySubject}
              className="inline-flex items-center space-x-1 text-xs font-bold text-slate-700 hover:text-slate-900 bg-slate-50 hover:bg-slate-100 border border-slate-200 px-2.5 py-1.5 rounded-md cursor-pointer shrink-0"
            >
              {copiedSubject ? (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
              ) : (
                <Copy className="w-3.5 h-3.5" />
              )}
              <span>{copiedSubject ? "Copied" : "Copy Subject"}</span>
            </button>
          </div>

          {/* HTML Preview Frame */}
          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-4 py-3 bg-slate-50 border-b border-slate-200 flex justify-between items-center">
              <span className="text-xs font-bold text-slate-700">
                Rendered HTML Output Preview ({demoMode ? "Demo Dataset" : "Live Production"})
              </span>
              <button
                id="copy-html-btn"
                onClick={handleCopyHtml}
                className="text-xs font-bold text-slate-600 hover:text-slate-900 flex items-center space-x-1 cursor-pointer"
              >
                {copiedHtml ? (
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
                <span>{copiedHtml ? "HTML Copied!" : "Copy Raw HTML"}</span>
              </button>
            </div>
            <div className="p-4 bg-slate-100">
              <iframe
                title="Email Briefing Preview"
                sandbox="allow-popups allow-popups-to-escape-sandbox"
                srcDoc={emailData.html}
                className="w-full h-[650px] bg-white rounded-lg border border-slate-300 shadow-xs"
              />
            </div>
          </div>
        </div>
      ) : (
        <div className="bg-white rounded-xl border border-dashed border-slate-300 p-10 text-center text-xs text-slate-500">
          Unable to load email briefing preview.
        </div>
      )}
    </div>
  );
};

import React, { useState } from "react";
import {
  Sparkles,
  Code2,
  Play,
  AlertCircle,
  FileText,
  Upload,
  Link2,
  Quote,
  ShieldCheck,
  MapPin,
  FileWarning,
  Cpu,
} from "lucide-react";
import { formatVerificationLabel, getTermTooltip, TERM_TOOLTIPS } from "../glossary";

interface LiveAIAnalyzerProps {
  demoMode?: boolean;
  geminiModel?: string;
  onRequirePin?: (actionLabel: string, retryCallback?: () => void) => void;
}

type InputMode = "text" | "pdf" | "url";

const IS_VERCEL_CLOUD =
  typeof window !== "undefined" && window.location.hostname.endsWith(".vercel.app");
const MAX_PDF_MB = IS_VERCEL_CLOUD ? 4.4 : 20;
const MAX_PDF_BYTES = Math.floor(MAX_PDF_MB * 1024 * 1024);

const SAMPLE_GOV_URLS = [
  {
    label: "Sample 1: UIDF ₹35.88 Cr Cash Tranche Release (.gov.in)",
    url: "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/202612181532349325.pdf",
    grNumber: "",
    department: "Urban Development Department",
  },
  {
    label: "Sample 2: PMC ₹20 Cr Clause-14 Deferred Approval (.gov.in)",
    url: "https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/English/202611181744474225.pdf",
    grNumber: "",
    department: "Urban Development Department",
  },
];

export const LiveAIAnalyzer: React.FC<LiveAIAnalyzerProps> = ({
  demoMode = false,
  geminiModel = "gemini-3.8-flash",
  onRequirePin,
}) => {
  const [inputMode, setInputMode] = useState<InputMode>("text");
  const [grText, setGrText] = useState(
    `शासन निर्णय क्रमांक : संकीर्ण-२०२६/प्र.क्र.४२/नावि-१२
नगर विकास विभाग, मंत्रालय, मुंबई
दिनांक : २८ ऑगस्ट २०२६

विषय : पुणे महानगर प्रदेश विकास प्राधिकरण (PMRDA) अंतर्गत रिंग रोड टप्पा-१ भूसंपादन व मेट्रो मार्गिकेसाठी ₹१२००.०० कोटी एकूण प्रकल्प मंजुरीपैकी ₹३५०.०० कोटी पहिला हप्ता वितरित करण्याबाबत.

शासन निर्णय :
१. सदर प्रकल्पासाठी एकूण ₹१२००.०० कोटी तरतुदीपैकी सद्यस्थितीत ₹३५०.०० कोटी (रुपये तीनशे पन्नास कोटी मात्र) निधी तत्काळ पीएमआरडीएच्या विशेष प्रकल्पीय बँक खात्यात (Escrow Account) वर्ग करण्यास प्रशासकीय व वित्तीय मंजुरी देण्यात येत आहे.`
  );
  const [pdfUrl, setPdfUrl] = useState("");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [textGrNumber, setTextGrNumber] = useState("GR-UDD-2026-PMRDA-SPEC-350");
  const [textDepartment, setTextDepartment] = useState("Urban Development Department");
  const [customGrNumber, setCustomGrNumber] = useState("");
  const [customDepartment, setCustomDepartment] = useState("");
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  const activeGrNumber = inputMode === "text" ? textGrNumber : customGrNumber;
  const activeDepartment = inputMode === "text" ? textDepartment : customDepartment;

  const handleGrNumberChange = (val: string) => {
    if (inputMode === "text") setTextGrNumber(val);
    else setCustomGrNumber(val);
  };

  const handleDepartmentChange = (val: string) => {
    if (inputMode === "text") setTextDepartment(val);
    else setCustomDepartment(val);
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setError(null);
    const file = e.target.files?.[0] || null;
    if (!file) {
      setPdfFile(null);
      return;
    }
    if (file.size > MAX_PDF_BYTES) {
      setPdfFile(null);
      setError(
        `Selected PDF is ${(file.size / (1024 * 1024)).toFixed(1)} MB, which exceeds the ${MAX_PDF_MB} MB direct upload limit. Use 'Fetch .gov.in URL' above to analyze PDFs up to 20 MB server-side.`
      );
      e.target.value = "";
      return;
    }
    setPdfFile(file);
  };

  const executeAnalyze = async () => {
    setIsAnalyzing(true);
    try {
      const modeHeaders: Record<string, string> = demoMode
        ? { "X-Kotak-Data-Mode": "demo" }
        : {};

      let response: Response;
      if (inputMode === "pdf" && pdfFile) {
        if (pdfFile.size > MAX_PDF_BYTES) {
          throw new Error(`PDF exceeds the ${MAX_PDF_MB} MB upload guardrail.`);
        }
        const formData = new FormData();
        formData.append("file", pdfFile);
        formData.append("gr_number", activeGrNumber.trim());
        formData.append("department", activeDepartment.trim());

        response = await fetch("/api/intelligence/ai-analyze-custom", {
          method: "POST",
          headers: modeHeaders,
          credentials: "include",
          body: formData,
        });
      } else if (inputMode === "url") {
        response = await fetch("/api/intelligence/ai-analyze-custom", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...modeHeaders,
          },
          credentials: "include",
          body: JSON.stringify({
            pdf_url: pdfUrl.trim(),
            gr_number: activeGrNumber.trim(),
            department: activeDepartment.trim(),
          }),
        });
      } else {
        response = await fetch("/api/intelligence/ai-analyze-custom", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...modeHeaders,
          },
          credentials: "include",
          body: JSON.stringify({
            gr_text: grText,
            gr_number: activeGrNumber.trim(),
            department: activeDepartment.trim(),
          }),
        });
      }

      if (response.status === 401 && onRequirePin) {
        onRequirePin("Live Gemini Multimodal PDF & Text Extraction", () => executeAnalyze());
        return;
      }

      const data = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(
          data?.detail || data?.error || `Extraction request failed (HTTP ${response.status}).`
        );
      }

      setResult(data);
    } catch (err: any) {
      setError(err.message || `An error occurred during ${geminiModel} analysis.`);
    } finally {
      setIsAnalyzing(false);
    }
  };

  const handleAnalyze = () => {
    setError(null);

    if (inputMode === "pdf" && !pdfFile) {
      setError(`Please select a Maharashtra GR PDF file (up to ${MAX_PDF_MB} MB) to analyze.`);
      return;
    }
    if (inputMode === "url" && !pdfUrl.trim()) {
      setError("Please enter a direct .gov.in or public PDF URL to fetch and analyze.");
      return;
    }
    if (inputMode === "text" && !grText.trim()) {
      setError("Please paste Marathi or English GR text to analyze.");
      return;
    }

    executeAnalyze();
  };

  const docType = result?.document_type || "Fresh Sanction";
  const isCorrigendum =
    docType.toLowerCase().includes("corrigendum") ||
    docType.toLowerCase().includes("shuddhipatrak");
  const releaseCr = Number(
    result?.current_sanctioned_release_crores ??
      result?.total_amount_cr ??
      result?.financial_events?.[0]?.amount_cr ??
      0
  );
  const outlayCr = Number(result?.total_scheme_outlay_crores ?? 0);
  const reasoningFact = result?.reasoning?.fact || result?.reasoning_fact;
  const reasoningInference = result?.reasoning?.inference || result?.reasoning_inference;
  const reasoningPrediction = result?.reasoning?.prediction || result?.reasoning_prediction;
  const puneMatches: string[] = Array.isArray(result?.pune_region_match)
    ? result.pune_region_match
    : [];

  const formatEngineBadge = (engine?: string, modelUsed?: string) => {
    if (engine === "gemini_multimodal") {
      return `Gemini Multimodal Vision (${modelUsed || geminiModel})`;
    }
    if (engine === "gemini_text") {
      return `Gemini Structured Text (${modelUsed || geminiModel})`;
    }
    return "Deterministic Marathi Heuristic";
  };

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-xl border border-slate-200 p-6 shadow-xs">
        <div className="flex items-center space-x-2 text-slate-900 mb-1">
          <Sparkles className="w-5 h-5 text-red-600" />
          <h2 className="text-base font-black">
            Google {geminiModel} Multimodal PDF &amp; Marathi Workbench
          </h2>
        </div>
        <p className="text-xs text-slate-600">
          Upload scanned Marathi GR PDFs, fetch direct <code className="bg-slate-100 px-1 rounded">.gov.in</code> PDF URLs, or paste Devanagari/English text to extract Outlay vs. Sanctioned Release, Shuddhipatrak corrigendums, verbatim quotes, and Kotak GBD product fit.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Input Form */}
        <div className="lg:col-span-6 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          {/* 3-Mode Selector */}
          <div className="grid grid-cols-3 gap-1.5 bg-slate-100 p-1 rounded-lg border border-slate-200">
            <button
              id="analyzer-mode-pdf"
              type="button"
              onClick={() => {
                setInputMode("pdf");
                setError(null);
              }}
              className={`flex items-center justify-center space-x-1.5 py-2 px-2 rounded-md text-xs font-bold transition-colors cursor-pointer ${
                inputMode === "pdf"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Upload className="w-3.5 h-3.5" />
              <span>Upload GR PDF</span>
            </button>
            <button
              id="analyzer-mode-url"
              type="button"
              onClick={() => {
                setInputMode("url");
                setError(null);
              }}
              className={`flex items-center justify-center space-x-1.5 py-2 px-2 rounded-md text-xs font-bold transition-colors cursor-pointer ${
                inputMode === "url"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Link2 className="w-3.5 h-3.5" />
              <span>Fetch .gov.in URL</span>
            </button>
            <button
              id="analyzer-mode-text"
              type="button"
              onClick={() => {
                setInputMode("text");
                setError(null);
              }}
              className={`flex items-center justify-center space-x-1.5 py-2 px-2 rounded-md text-xs font-bold transition-colors cursor-pointer ${
                inputMode === "text"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <FileText className="w-3.5 h-3.5" />
              <span>Paste Marathi/EN</span>
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="live-gr-number" className="text-xs font-bold text-slate-700 block mb-1">
                GR Reference Number {inputMode !== "text" && <span className="font-normal text-slate-500">(optional)</span>}
              </label>
              <input
                id="live-gr-number"
                type="text"
                value={activeGrNumber}
                placeholder={inputMode === "text" ? "GR-UDD-2026-..." : "Auto-detected from PDF"}
                onChange={(e) => handleGrNumberChange(e.target.value)}
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-2 text-slate-900 font-semibold focus:outline-hidden focus:ring-2 focus:ring-red-500"
              />
            </div>
            <div>
              <label htmlFor="live-dept-name" className="text-xs font-bold text-slate-700 block mb-1">
                Department {inputMode !== "text" && <span className="font-normal text-slate-500">(optional)</span>}
              </label>
              <input
                id="live-dept-name"
                type="text"
                value={activeDepartment}
                placeholder={inputMode === "text" ? "Urban Development Department" : "Auto-detected from PDF"}
                onChange={(e) => handleDepartmentChange(e.target.value)}
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-2 text-slate-900 font-semibold focus:outline-hidden focus:ring-2 focus:ring-red-500"
              />
            </div>
          </div>

          {inputMode === "pdf" && (
            <div className="space-y-2">
              <span className="text-xs font-bold text-slate-700 block">
                Upload Official Maharashtra GR PDF (Max {MAX_PDF_MB} MB direct; 20 MB via URL)
              </span>
              <label
                htmlFor="live-pdf-file"
                className="flex flex-col items-center justify-center border-2 border-dashed border-slate-300 hover:border-red-400 focus-within:ring-2 focus-within:ring-red-500 rounded-xl p-8 bg-slate-50 cursor-pointer transition-colors text-center"
              >
                <Upload className="w-7 h-7 text-slate-500 mb-2" />
                <span className="text-xs font-bold text-slate-800">
                  {pdfFile
                    ? `${pdfFile.name} (${(pdfFile.size / (1024 * 1024)).toFixed(2)} MB)`
                    : "Click to choose scanned or digital GR .pdf"}
                </span>
                <span className="text-[11px] text-slate-600 mt-1">
                  Sent directly as raw application/pdf bytes to Google {geminiModel} Multimodal
                </span>
                <input
                  id="live-pdf-file"
                  type="file"
                  accept="application/pdf,.pdf"
                  onChange={handleFileChange}
                  className="sr-only"
                />
              </label>
            </div>
          )}

          {inputMode === "url" && (
            <div className="space-y-2.5">
              <label htmlFor="live-pdf-url" className="text-xs font-bold text-slate-700 block">
                Direct Maharashtra Government Resolution PDF URL
              </label>
              <input
                id="live-pdf-url"
                type="url"
                value={pdfUrl}
                onChange={(e) => setPdfUrl(e.target.value)}
                placeholder="https://gr.maharashtra.gov.in/Site/Upload/Government%20Resolutions/..."
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-3 text-slate-900 font-mono focus:outline-hidden focus:ring-2 focus:ring-red-500"
              />
              <div className="space-y-1.5">
                <span className="text-[11px] font-semibold text-slate-600 block">
                  Quick-load a verified live <code className="bg-slate-100 px-1 rounded">.gov.in</code> Marathi GR PDF:
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {SAMPLE_GOV_URLS.map((sample, idx) => (
                    <button
                      key={idx}
                      id={`sample-gov-url-${idx + 1}`}
                      type="button"
                      onClick={() => {
                        setPdfUrl(sample.url);
                        setCustomGrNumber(sample.grNumber);
                        setCustomDepartment(sample.department);
                        setError(null);
                      }}
                      className="text-[11px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-800 border border-slate-300 px-2.5 py-1 rounded-md transition-colors cursor-pointer"
                    >
                      {sample.label}
                    </button>
                  ))}
                </div>
              </div>
              <p className="text-[11px] text-slate-600">
                Server fetches the PDF (handling NIC .gov.in TLS chains &amp; Marathi mirror fallback up to 20 MB) and parses Devanagari tables natively.
              </p>
            </div>
          )}

          {inputMode === "text" && (
            <div>
              <label htmlFor="live-gr-text" className="text-xs font-bold text-slate-700 block mb-1">
                Raw Government Resolution Text (Marathi / English)
              </label>
              <textarea
                id="live-gr-text"
                rows={11}
                value={grText}
                onChange={(e) => setGrText(e.target.value)}
                placeholder="Paste Maharashtra Government GR content here..."
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-3 text-slate-900 font-mono leading-relaxed focus:outline-hidden focus:ring-2 focus:ring-red-500"
              />
            </div>
          )}

          <button
            id="run-live-ai-btn"
            type="button"
            onClick={handleAnalyze}
            disabled={isAnalyzing}
            className="w-full flex items-center justify-center space-x-2 py-2.5 px-4 bg-[#C7222A] hover:bg-[#A6181F] text-white font-bold text-xs rounded-lg transition-colors disabled:opacity-50 shadow-xs cursor-pointer"
          >
            <Play className={`w-4 h-4 ${isAnalyzing ? "animate-spin" : ""}`} />
            <span>
              {isAnalyzing
                ? `Analyzing with ${geminiModel}...`
                : "Execute Multimodal AI Extraction & Scoring"}
            </span>
          </button>

          {error && (
            <div
              role="alert"
              className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-xs flex items-center space-x-2"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>

        {/* Output Inspector */}
        <div className="lg:col-span-6">
          {result ? (
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <div className="flex justify-between items-start border-b border-slate-200 pb-3 gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] font-extrabold bg-emerald-50 text-emerald-900 px-2 py-0.5 rounded border border-emerald-200">
                      EXTRACTION COMPLETE
                    </span>
                    <span
                      id="extraction-engine-badge"
                      className="text-[10px] font-bold bg-indigo-50 text-indigo-900 px-2 py-0.5 rounded border border-indigo-200 inline-flex items-center space-x-1"
                    >
                      <Cpu className="w-3 h-3" />
                      <span>{formatEngineBadge(result.extraction_engine, result.model_used)}</span>
                    </span>
                    <span
                      title={getTermTooltip(docType)}
                      className={`text-[10px] font-extrabold px-2 py-0.5 rounded border inline-flex items-center space-x-1 ${
                        isCorrigendum
                          ? "bg-amber-100 text-amber-950 border-amber-300"
                          : "bg-slate-100 text-slate-800 border-slate-200"
                      }`}
                    >
                      {isCorrigendum && <FileWarning className="w-3 h-3 mr-0.5" />}
                      <span>{docType}</span>
                    </span>
                  </div>
                  <h3 className="text-sm font-black text-slate-900 mt-1">
                    {result.gr_number || activeGrNumber || "Extracted Resolution"}
                  </h3>
                </div>
                <div className="text-right shrink-0">
                  <span className="text-[10px] uppercase font-bold text-slate-600 block">
                    Banking Fit
                  </span>
                  <span className="text-base font-black text-slate-900">
                    {result.banking_opportunity_score ?? 0}/100
                  </span>
                </div>
              </div>

              {/* Outlay vs Current Sanctioned Release */}
              <div className="grid grid-cols-2 gap-3">
                <div
                  className="bg-emerald-50/70 border border-emerald-200 rounded-lg p-3"
                  title={TERM_TOOLTIPS["Current Sanctioned Release"]}
                >
                  <span className="text-[10px] uppercase font-extrabold text-emerald-900 block">
                    Current Sanctioned Release
                  </span>
                  <span className="text-lg font-black text-emerald-950 mt-0.5 block">
                    ₹{releaseCr.toFixed(2)} Cr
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
                    ₹{outlayCr.toFixed(2)} Cr
                  </span>
                </div>
              </div>

              {/* Kotak Product & Pune Region Tags */}
              <div className="flex flex-wrap items-center gap-1.5">
                {result.kotak_gbd_product && (
                  <span
                    title={getTermTooltip(result.kotak_gbd_product)}
                    className="bg-sky-50 text-sky-900 border border-sky-200 text-xs font-bold px-2.5 py-1 rounded-md cursor-help"
                  >
                    Kotak Product: {result.kotak_gbd_product}
                  </span>
                )}
                <span
                  title={
                    result.verification_confidence === "Verify_PDF"
                      ? TERM_TOOLTIPS["Verify_PDF"]
                      : "Backed by an exact verbatim Marathi/English financial quote."
                  }
                  className={`inline-flex items-center space-x-1 text-[11px] font-bold px-2 py-1 rounded-md border cursor-help ${
                    result.verification_confidence === "Verify_PDF"
                      ? "bg-amber-100 text-amber-950 border-amber-300"
                      : "bg-emerald-50 text-emerald-900 border-emerald-200"
                  }`}
                >
                  <ShieldCheck className="w-3.5 h-3.5" />
                  <span>{formatVerificationLabel(result.verification_confidence)}</span>
                </span>
                {puneMatches.map((entity) => (
                  <span
                    key={entity}
                    className="bg-emerald-100 text-emerald-900 text-[11px] font-bold px-2 py-1 rounded-md inline-flex items-center"
                  >
                    <MapPin className="w-3 h-3 mr-0.5" />
                    {entity}
                  </span>
                ))}
              </div>

              {/* Verbatim Financial Proof */}
              <div className="bg-slate-900 text-slate-100 rounded-lg p-3 space-y-1 border border-slate-800">
                <div className="flex items-center justify-between text-[10px] uppercase font-bold text-slate-300">
                  <span className="inline-flex items-center space-x-1 text-emerald-400">
                    <Quote className="w-3 h-3" />
                    <span>Verbatim Financial Proof</span>
                  </span>
                  <span className="bg-slate-800 text-slate-200 px-1.5 py-0.5 rounded">
                    {result.proof_page_number
                      ? `Page #${result.proof_page_number}`
                      : "Extracted Text"}
                  </span>
                </div>
                <p className="text-xs font-mono text-slate-100 leading-relaxed">
                  {result.verbatim_financial_proof
                    ? `“${result.verbatim_financial_proof}”`
                    : "No verbatim release quote detected (0.0 Cr or Manual PDF Check)."}
                </p>
              </div>

              {/* Reasoning Blocks */}
              {(reasoningFact || reasoningInference || reasoningPrediction) && (
                <div className="space-y-2 text-xs">
                  {reasoningFact && (
                    <div className="p-2.5 bg-slate-50 rounded-lg border border-slate-200">
                      <strong className="text-slate-900 block mb-0.5">Grounded Fact:</strong>
                      <span className="text-slate-700">{reasoningFact}</span>
                    </div>
                  )}
                  {reasoningInference && (
                    <div className="p-2.5 bg-amber-50/50 rounded-lg border border-amber-200">
                      <strong className="text-amber-950 block mb-0.5">Commercial Inference:</strong>
                      <span className="text-amber-900">{reasoningInference}</span>
                    </div>
                  )}
                  {reasoningPrediction && (
                    <div className="p-2.5 bg-red-50/50 rounded-lg border border-red-200">
                      <strong className="text-red-950 block mb-0.5">Kotak RM Action:</strong>
                      <span className="text-red-900">{reasoningPrediction}</span>
                    </div>
                  )}
                </div>
              )}

              {/* JSON Payload */}
              <div>
                <div className="flex items-center space-x-1.5 text-xs font-bold text-slate-700 mb-1.5">
                  <Code2 className="w-3.5 h-3.5" />
                  <span>Structured Schema JSON Output</span>
                </div>
                <pre className="bg-slate-900 text-emerald-400 p-3 rounded-lg text-[11px] font-mono overflow-x-auto max-h-56">
                  {JSON.stringify(result, null, 2)}
                </pre>
              </div>
            </div>
          ) : (
            <div className="bg-white rounded-xl border border-dashed border-slate-300 p-12 text-center text-slate-600">
              <FileText className="w-10 h-10 mx-auto mb-2 opacity-50" />
              <h4 className="text-xs font-bold text-slate-800">Ready for Multimodal Extraction</h4>
              <p className="text-xs text-slate-600 mt-1 max-w-sm mx-auto">
                Upload a GR PDF, click a sample .gov.in PDF link, or run the Marathi text sample to inspect {geminiModel} extraction.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

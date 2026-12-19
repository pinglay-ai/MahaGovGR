export interface FinancialEvent {
  amount_cr: number;
  type: string;
  agency: string;
  pune_component_cr: number;
}

export interface GRRecord {
  id: number;
  gr_code?: string;
  gr_number: string;
  gr_date: string;
  department_code: string;
  department_name: string;
  document_type?: string;
  subject_en: string;
  subject_mr: string;
  raw_text_en: string;
  raw_text_mr: string;
  total_amount_cr: number;
  total_scheme_outlay_crores?: number;
  current_sanctioned_release_crores?: number;
  verbatim_financial_proof?: string;
  proof_page_number?: number | null;
  verification_confidence?: "High" | "Verify_PDF" | string;
  kotak_gbd_product?: string;
  pune_region_match?: string[];
  primary_event_type: string;
  is_new_scheme: boolean;
  scheme_name: string;
  fund_flow_score: number;
  banking_opportunity_score: number;
  pune_relevance_score: number;
  ai_confidence: number;
  reasoning_fact: string;
  reasoning_inference: string;
  reasoning_prediction: string;
  source_url: string;
  financial_events: FinancialEvent[];
}

export interface AlertRecord {
  id: number;
  gr_id: number;
  gr_code?: string;
  gr_number?: string;
  level: "RED" | "ORANGE" | "YELLOW" | "GREEN";
  title: string;
  summary: string;
  action_required: string;
  recommended_banking_product: string;
  amount_cr: number;
  pune_score: number;
  banking_opportunity_score: number;
  is_pune_lead: boolean;
  status: string;
  assigned_to_rm: string;
  triggered_at: string;
}

export interface OfficerRecord {
  id: number;
  name: string;
  cadre: string;
  batch_year: number;
  current_designation: string;
  current_department: string;
  current_location: string;
  previous_designation: string;
  previous_department: string;
  transfer_date: string;
  is_pune_connection: boolean;
  priority_score: number;
  influence_score: number;
  assigned_rm: string;
  action_recommended: string;
  source_url?: string;
  source_type?: string;
}

export interface SchemeHistoryItem {
  fy: string;
  type: string;
  allocated_cr: number;
  released_cr: number;
  districts: string;
}

export interface SchemeRecord {
  id: number;
  name: string;
  department: string;
  is_new: boolean;
  launch_date: string;
  total_allocation_cr: number;
  released_cr: number;
  coverage: string;
  status: string;
  history: SchemeHistoryItem[];
}

export interface SummaryMetrics {
  mode?: "production" | "demo";
  storage_backend?: string;
  total_grs_count: number;
  total_funds_cr: number;
  total_outlay_cr?: number;
  pune_pipeline_cr: number;
  red_alerts_count: number;
  orange_alerts_count: number;
  officers_tracked_count: number;
  schemes_count: number;
  avg_confidence_pct?: number;
  gemini_model?: string;
  pin_required?: boolean;
  unlocked?: boolean;
  last_updated: string;
  last_run?: {
    status: string;
    run_date?: string;
    ingestion_tier?: string;
    grs_processed?: number;
    error_detail?: string | null;
  } | null;
  department_breakdown?: {
    name: string;
    code?: string;
    amount: number;
    pune: number;
  }[];
}

export interface PuneTargetAgency {
  id?: number;
  code?: string;
  name: string;
  type?: string;
  agency_type?: string;
  district?: string;
  priority?: string;
  rating?: string;
  kotak_opportunity_rating?: string;
  lead_amount_cr?: number;
  total_fund_flow_cr?: number;
  leadAmount?: string;
  product_target?: string;
  productTarget?: string;
  focus?: string;
  contact_target?: string;
  contactTarget?: string;
  current_banking_partner?: string;
}

export interface PuneWatchResponse {
  pune_grs: GRRecord[];
  target_agencies: PuneTargetAgency[];
  total_pune_cr: number;
}

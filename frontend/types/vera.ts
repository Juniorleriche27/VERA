export interface ColumnProfile {
  name: string;
  dtype: string;
  role: "measure" | "time" | "dimension" | string;
  missing_count: number;
  missing_rate: number;
  unique_count: number;
  min_timestamp?: string;
  max_timestamp?: string;
}

export interface DatasetProfile {
  row_count: number;
  column_count: number;
  columns: ColumnProfile[];
}

export interface ExcelSheetMeta {
  name: string;
  kind: "data" | "summary" | "dictionary" | string;
  row_count: number;
  column_count: number;
  merged_ranges_count?: number;
  disjoint_blocks?: number;
}

export interface DatasetUploadResponse {
  dataset_id: string;
  filename: string;
  source_type?: string;
  source_url?: string | null;
  is_demo?: boolean;
  sheet_name?: string | null;
  sheets?: ExcelSheetMeta[];
  profile: DatasetProfile;
  warnings?: string[];
  updated_at?: string;
}

export interface DatasetListItem {
  dataset_id: string;
  filename: string;
  source_type: string;
  source_url?: string | null;
  is_demo: boolean;
  sheet_name?: string | null;
  sheets?: ExcelSheetMeta[];
  row_count: number;
  column_count: number;
  warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface DemoItem {
  key: string;
  title: string;
  description: string;
}

export interface V1StatusResponse {
  status: string;
  version: string;
  engine_tool_count: number;
  planner_provider: string;
  knowlia_configured: boolean;
  auth_mode: "demo" | "hybrid" | "required" | string;
  demos: DemoItem[];
}

export interface AuthIdentity {
  user_id: string;
  authenticated: boolean;
  auth_mode: string;
  role: string;
  provider: string;
}

export interface KpiCardData {
  column: string;
  primary_agg?: "sum" | "mean";
  sum: number;
  mean: number;
  median: number;
  min: number;
  max: number;
  count: number;
  change_percent: number | null;
}

export interface QualityOverview {
  score: number;
  status_label: string;
  completeness_percent: number;
  missing_cells: number;
  duplicate_rows: number;
  duplicate_column?: string | null;
  outlier_count: number;
  missing_columns: { column: string; missing_count: number }[];
}

export interface TimeseriesPoint {
  date: string;
  observed: number | null;
  fitted: number | null;
  forecast: number | null;
  lower: number | null;
  upper: number | null;
  is_anomaly: boolean;
}

export interface TimeseriesOverview {
  time_column: string;
  metric_column: string;
  period_count: number;
  trend: {
    slope?: number | null;
    direction?: string;
    r_squared?: number | null;
  };
  change_point: {
    timestamp: string;
    left_mean: number | null;
    right_mean: number | null;
  } | null;
  anomalies: { date: string; value: number; score: number }[];
  forecast_meta: {
    selected_model: string;
    horizon: number;
    coverage: number | null;
    total_predicted: number;
  } | null;
  points: TimeseriesPoint[];
}

export interface BreakdownOverview {
  group_column: string;
  metric_column: string;
  items: {
    group: string;
    total: number;
    mean: number;
    count: number;
    share_percent: number;
  }[];
  significance: {
    test: string;
    p_value: number | null;
    significant: boolean;
    summary_fr: string;
  } | null;
}

export interface DatasetPreview {
  columns: string[];
  rows: Record<string, string | number | null>[];
  total_rows: number;
  shown_rows: number;
  offset?: number;
  limit?: number;
}

export interface DatasetOverviewResponse {
  selected: {
    metric_column: string | null;
    time_column: string | null;
    group_column: string | null;
    granularity?: "day" | "week" | "month" | string;
  };
  available_columns: {
    measures: string[];
    times: string[];
    dimensions: string[];
  };
  dimension_values?: Record<string, string[]>;
  filter_summary?: {
    total_rows: number;
    filtered_rows: number;
    active_filters: Record<string, string>;
    date_from: string | null;
    date_to: string | null;
    time_bounds?: { min: string | null; max: string | null };
  };
  dataset_meta?: {
    source_type?: string;
    sheet_name?: string | null;
    sheets?: ExcelSheetMeta[];
    warnings?: string[];
  };
  kpis: KpiCardData[];
  quality: QualityOverview;
  timeseries: TimeseriesOverview | null;
  breakdown: BreakdownOverview | null;
  highlights_fr: string[];
  suggested_questions: string[];
  preview: DatasetPreview;
}

export interface StudioToolInput {
  key: string;
  label: string;
  role: "measure" | "measure_multi" | "time" | "dimension" | "select" | "text" | "date_text";
  required?: boolean;
  options?: string[];
  default?: string;
}

export interface StudioToolParam {
  key: string;
  label: string;
  type: "integer" | "number";
  default: number;
  min?: number;
  max?: number;
}

export interface StudioToolDef {
  tool: string;
  family: string;
  family_label: string;
  label: string;
  summary: string;
  inputs: StudioToolInput[];
  parameters: StudioToolParam[];
}

export interface StudioCatalogResponse {
  total_engine_tools: number;
  featured_tools: StudioToolDef[];
  all_engine_tools: {
    name: string;
    category: string;
    source: string;
    description: string;
  }[];
}

export interface VisualizationSeries {
  dataKey: string;
  label: string;
  axisLabel?: string;
  role?: string;
}

export interface VisualizationSpec {
  chartType: "line" | "bar" | string;
  meta: {
    title: string;
    description: string;
    footer: string;
  };
  xKey: string;
  series: VisualizationSeries[];
  data: Record<string, string | number | null>[];
  evidence: {
    call_id: string;
    trace_hash: string;
    tool: string;
  };
  annotations: { type: string; label: string; value: string }[];
  bands: { lowerKey: string; upperKey: string; label: string }[];
}

export interface StudioRunResult {
  call_id: string;
  tool: string;
  verification_status: string;
  trace_hash: string;
  headline_fr: string;
  findings_fr: string[];
  chart: VisualizationSpec | null;
  report: {
    status: string;
    passed: boolean;
    checks: { code: string; passed: boolean; severity: string; message: string }[];
  };
  raw_result: Record<string, unknown>;
}

export interface FrenchSummary {
  headline_fr: string;
  summary_fr: string;
  findings_fr: string[];
  actions_fr: string[];
  caveats_fr: string[];
  narrator: string;
}

export interface ToolCallTracePayload {
  call_id: string;
  tool: string;
  objective: string;
  reason: string;
  parameters: Record<string, unknown>;
  bindings: Record<string, unknown>;
  status: string;
  deterministic_result: Record<string, unknown> | null;
  verification_status: string;
  next_decision: string;
  source_call_ids: string[];
  execution_error: string;
  trace_hash: string;
}

export interface PipelineStepPayload {
  index: number;
  trace: ToolCallTracePayload;
  report: {
    status: string;
    passed: boolean;
    trace_hash: string;
    checks: { code: string; passed: boolean; severity: string; message: string }[];
  } | null;
  replanning: {
    status: string;
    decision: string;
    reason: string;
    fallback_tool?: string;
  } | null;
}

export interface DecisionBriefPayload {
  question: string;
  headline: string;
  findings: string[];
  caveats: string[];
  next_action: string;
  tools_used: string[];
  evidence_count: number;
  french_summary?: FrenchSummary;
  evidence: {
    question: string;
    items: {
      call_id: string;
      tool: string;
      trace_hash: string;
      objective: string;
      result: Record<string, unknown>;
      source_call_ids: string[];
    }[];
  };
}

export interface AnalysisResponse {
  analysis_id: string;
  dataset_id: string;
  question: string;
  succeeded: boolean;
  exhausted: boolean;
  unresolved_call_ids: string[];
  steps: PipelineStepPayload[];
  final_status: string | null;
  decision_brief: DecisionBriefPayload | null;
  visualizations: VisualizationSpec[];
}

export interface AnalysisEvent {
  event: string;
  analysis_id: string;
  seq: number;
  timestamp: string;
  payload: Record<string, unknown>;
}

export interface PreprocessingOption {
  key: string;
  label: string;
  pros_fr: string;
  recommended: boolean;
}

export interface PreprocessingProposal {
  id: string;
  category: string;
  category_label: string;
  column: string | null;
  severity: "high" | "medium" | "info" | string;
  affected_rows: number;
  affected_percent: number;
  title: string;
  diagnosis_fr: string;
  recommended_method: string;
  rationale_fr: string;
  options: PreprocessingOption[];
  stats: Record<string, unknown>;
}

export interface PreprocessingPlanResponse {
  agent: string;
  version: string;
  mode: "diagnostic_only" | "human_in_the_loop" | string;
  has_backup?: boolean;
  dataset_structure: {
    row_count: number;
    column_count: number;
    is_continuous_time_series: boolean;
    numeric_column_count: number;
  };
  counts: {
    total: number;
    high: number;
    medium: number;
    info: number;
  };
  summary_fr: string;
  proposals: PreprocessingProposal[];
}

export interface PreprocessingSnapshot {
  row_count: number;
  column_count: number;
  missing_cells: number;
  completeness_percent: number;
  duplicate_rows: number;
  quality_score: number;
}

export interface PreprocessingApplyResponse {
  dataset: DatasetUploadResponse;
  report: {
    agent: string;
    version: string;
    pipeline_hash: string;
    has_backup?: boolean;
    before: PreprocessingSnapshot;
    after: PreprocessingSnapshot;
    applied_count: number;
    steps: {
      column: string | null;
      method: string;
      rows_before: number;
      rows_after: number;
      cells_changed: number;
      summary_fr: string;
    }[];
  };
}

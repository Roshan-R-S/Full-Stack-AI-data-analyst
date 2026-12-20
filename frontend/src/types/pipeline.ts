import type {
  DatasetIngestionMode,
  DatasetLayer,
  DatasetStorageBackend,
  DatasetStorageStatus,
} from "./dataset";

export type PipelineMode = "etl" | "elt";
export type LogicalType = "string" | "int" | "float" | "bool" | "date" | "timestamp";
export type RunStatus =
  | "pending"
  | "staging"
  | "validated"
  | "promoting"
  | "succeeded"
  | "failed";
export type StrictScalar = string | number | boolean;
export type FilterOperator =
  | "eq"
  | "ne"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "in"
  | "contains";

export interface StrictFilterSpec {
  column: string;
  operator: FilterOperator;
  value: StrictScalar | StrictScalar[];
}

export interface TrimStringsStep {
  step_type: "trim_strings";
  columns: string[];
  case: "none" | "lower" | "upper";
}

export interface DropNullsStep {
  step_type: "drop_nulls";
  columns: string[];
  how: "any" | "all";
}

export interface FillNullsStep {
  step_type: "fill_nulls";
  column: string;
  value: StrictScalar;
}

export interface DeduplicateStep {
  step_type: "deduplicate";
  subset: string[] | null;
  keep: "first" | "last";
}

export interface CastTypeStep {
  step_type: "cast_type";
  column: string;
  target_type: LogicalType;
  on_error: "null" | "fail";
}

export interface RenameColumnsStep {
  step_type: "rename_columns";
  mapping: Record<string, string>;
}

export interface DropColumnsStep {
  step_type: "drop_columns";
  columns: string[];
}

export interface FilterRowsStep {
  step_type: "filter_rows";
  filter: StrictFilterSpec;
}

export type PipelineStep =
  | TrimStringsStep
  | DropNullsStep
  | FillNullsStep
  | DeduplicateStep
  | CastTypeStep
  | RenameColumnsStep
  | DropColumnsStep
  | FilterRowsStep;

export interface PipelineCreateRequest {
  name: string;
  description?: string | null;
  default_mode: PipelineMode;
  source_dataset_id?: string | null;
  steps: PipelineStep[];
}

export interface PipelineUpdateRequest {
  name: string;
  description: string | null;
  default_mode: PipelineMode;
  source_dataset_id: string | null;
  steps: PipelineStep[];
}

export interface PipelinePreviewRequest {
  dataset_id: string;
  mode: PipelineMode;
  steps: PipelineStep[];
}

export interface PipelineRunRequest {
  dataset_id: string;
  pipeline_id?: string | null;
  mode: PipelineMode;
  output_name?: string | null;
  steps?: PipelineStep[] | null;
}

export interface StepValidationReport {
  index: number;
  step_type: string;
  rows_in: number;
  rows_out: number;
  nulls_filled: number;
  duplicates_removed: number;
  cast_errors: number;
  warnings: string[];
}

export interface ValidationReport {
  rows_in: number;
  rows_out: number;
  rows_dropped: number;
  nulls_before: number;
  nulls_after: number;
  duplicates_removed: number;
  cast_errors_total: number;
  steps: StepValidationReport[];
}

export interface PipelineSummary {
  id: string;
  name: string;
  description: string | null;
  default_mode: PipelineMode;
  source_dataset_id: string | null;
  step_count: number;
  created_at: string;
  updated_at: string;
}

export interface PipelineRunSummary {
  id: string;
  pipeline_id: string | null;
  source_dataset_id: string | null;
  output_dataset_id: string | null;
  source_dataset_available: boolean;
  output_dataset_available: boolean;
  mode: PipelineMode;
  status: RunStatus;
  rows_in: number | null;
  rows_out: number | null;
  duration_ms: number | null;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface PipelineRunDetail extends PipelineRunSummary {
  steps: PipelineStep[];
  validation_report: ValidationReport | null;
}

export interface PipelineDetail extends PipelineSummary {
  steps: PipelineStep[];
  recent_runs: PipelineRunSummary[];
}

export interface PipelineRunListResponse {
  items: PipelineRunSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface DatasetOutput {
  id: string;
  filename: string;
  row_count: number;
  column_count: number;
  layer: DatasetLayer;
  storage_backend: DatasetStorageBackend;
  storage_status: DatasetStorageStatus;
  parent_dataset_id: string | null;
  pipeline_run_id: string | null;
  ingestion_mode: DatasetIngestionMode;
  uploaded_at: string;
}

export interface PreviewColumn {
  name: string;
  dtype: string;
}

export interface PipelinePreviewResponse {
  dataset_id: string;
  mode: PipelineMode;
  sample_limited: boolean;
  sampled_rows: number;
  total_rows: number;
  preview_truncated: boolean;
  before_columns: PreviewColumn[];
  after_columns: PreviewColumn[];
  before_rows: Record<string, unknown>[];
  after_rows: Record<string, unknown>[];
  validation_report: ValidationReport;
  warnings: string[];
}

export interface PipelineRunResponse {
  run_id: string;
  pipeline_id: string | null;
  mode: PipelineMode;
  status: "succeeded";
  source_dataset_id: string | null;
  output_dataset: DatasetOutput;
  duration_ms: number;
  validation_report: ValidationReport;
}

export interface PipelineRunListParams {
  pipeline_id?: string;
  dataset_id?: string;
  mode?: PipelineMode;
  status?: RunStatus;
  limit?: number;
  offset?: number;
}

export interface PipelineIngestInput {
  file: File;
  mode: PipelineMode;
  name?: string;
  steps: PipelineStep[];
}

export type DatasetLayer = "raw" | "processed";
export type DatasetStorageBackend = "csv" | "duckdb" | "csv+duckdb";
export type DatasetIngestionMode = "raw" | "etl" | "elt";
export type DatasetStorageStatus =
  | "ok"
  | "missing_table"
  | "missing_csv"
  | "unexpected_csv"
  | "invalid_table_ref"
  | "invalid_storage_state";

export interface Dataset {
  id: string;
  filename: string;
  row_count: number;
  column_count: number;
  uploaded_at: string;
  layer?: DatasetLayer;
  storage_backend?: DatasetStorageBackend;
  storage_status?: DatasetStorageStatus;
  parent_dataset_id?: string | null;
  pipeline_run_id?: string | null;
  ingestion_mode?: DatasetIngestionMode;
}

export interface DependentDataset {
  id: string;
  filename: string;
  layer: DatasetLayer;
  depth: number;
}

export interface DependentCounts {
  datasets: number;
  conversations: number;
  saved_analyses: number;
}

export interface HasDependentsErrorPayload {
  detail: string;
  code: "has_dependents";
  dependents: DependentDataset[];
  dependent_counts: DependentCounts;
}

export interface RepairRequiredErrorPayload {
  detail: string;
  code: "repair_required";
  dataset_ids: string[];
}

export type CellValue = string | number | boolean | null;

export interface DatasetPreview {
  dataset_id: string;
  page: number;
  page_size: number;
  total_rows: number;
  columns: string[];
  rows: Record<string, CellValue>[];
}

export interface ColumnProfile {
  name: string;
  dtype: string;
  missing: number;
  unique: number;
  statistics?: {
    min: number;
    max: number;
    mean: number;
    sum: number;
  };
  top_values?: Array<{ value: string; count: number }>;
}

export interface DatasetProfile {
  dataset_id: string;
  row_count: number;
  column_count: number;
  missing_cells: number;
  duplicate_rows: number;
  columns: ColumnProfile[];
}
"""CSV and Excel (.xlsx) parsing, non-destructive cleaning, schema, and preview extraction."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import openpyxl
import pandas as pd

from backend.core.errors import InvalidInputError

_NULL_STRINGS = {"", "na", "n/a", "null", "none", "nan"}
_PREVIEW_LIMIT = 50


@dataclass(frozen=True)
class ProcessedDatasetResult:
    row_count: int
    column_count: int
    schema_json: Dict[str, Any]
    preview_json: Dict[str, Any]
    cleaning_summary_json: Dict[str, Any]
    metadata_updates: Dict[str, Any]
    normalized_csv_bytes: bytes


def _json_safe_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
    if pd.isna(val):
        return None
    if hasattr(val, "isoformat"):
        return val.isoformat()
    if isinstance(val, (int, float, bool, str)):
        return val
    return str(val)


def _clean_dataframe(df: pd.DataFrame) -> tuple[pd.DataFrame, Dict[str, Any]]:
    original_rows = int(len(df))
    original_cols = [str(c) for c in df.columns]

    # 1. Normalize column headers non-destructively
    seen: Dict[str, int] = {}
    new_cols: List[str] = []
    renamed: Dict[str, str] = {}
    for idx, raw_col in enumerate(original_cols):
        base = raw_col.strip() or f"column_{idx + 1}"
        if base in seen:
            seen[base] += 1
            col_name = f"{base}_{seen[base]}"
        else:
            seen[base] = 1
            col_name = base
        if col_name != raw_col:
            renamed[raw_col] = col_name
        new_cols.append(col_name)
    cleaned = df.copy()
    cleaned.columns = new_cols

    # 2. Trim string whitespace and standardize common null strings first
    type_conversions: Dict[str, str] = {}
    for col in cleaned.columns:
        if pd.api.types.is_object_dtype(cleaned[col]) or pd.api.types.is_string_dtype(cleaned[col]):
            series = cleaned[col].astype("string").str.strip()
            series = series.where(~series.str.lower().isin(_NULL_STRINGS), pd.NA)
            cleaned[col] = series

    # 3. Drop completely empty rows and completely empty columns
    cleaned = cleaned.dropna(how="all")
    cleaned = cleaned.dropna(axis=1, how="all")

    # 4. Coerce numeric columns where >= 90% of non-null values parse cleanly
    for col in cleaned.columns:
        if pd.api.types.is_string_dtype(cleaned[col]) or pd.api.types.is_object_dtype(cleaned[col]):
            series = cleaned[col]
            non_null = series.dropna()
            if len(non_null) > 0:
                num = pd.to_numeric(non_null, errors="coerce")
                if num.notna().sum() / len(non_null) >= 0.9:
                    cleaned[col] = pd.to_numeric(series, errors="coerce")
                    type_conversions[col] = "numeric"

    cleaned = cleaned.reset_index(drop=True)
    summary = {
        "original_rows": original_rows,
        "cleaned_rows": int(len(cleaned)),
        "empty_rows_dropped": original_rows - int(len(cleaned)),
        "columns_renamed": renamed,
        "type_conversions": type_conversions,
    }
    return cleaned, summary


def _extract_schema(df: pd.DataFrame) -> Dict[str, Any]:
    cols = []
    for col in df.columns:
        series = df[col]
        null_count = int(series.isna().sum())
        non_null = series.dropna()
        samples = [_json_safe_value(v) for v in non_null.head(3).tolist()]
        cols.append(
            {
                "name": str(col),
                "dtype": str(series.dtype),
                "nullable": null_count > 0,
                "null_count": null_count,
                "distinct_count": int(non_null.nunique()),
                "sample_values": samples,
            }
        )
    return {"columns": cols}


def _extract_preview(df: pd.DataFrame, limit: int = _PREVIEW_LIMIT) -> Dict[str, Any]:
    head = df.head(limit)
    rows = [
        {str(k): _json_safe_value(v) for k, v in row.items()}
        for row in head.to_dict(orient="records")
    ]
    return {
        "columns": [str(c) for c in head.columns],
        "rows": rows,
        "preview_row_count": len(rows),
        "total_row_count": int(len(df)),
    }


def parse_and_clean_dataset(
    raw_bytes: bytes,
    *,
    extension: str,
    sheet_name: Optional[str] = None,
) -> ProcessedDatasetResult:
    """Parse CSV or XLSX bytes, clean non-destructively, and build schema + preview."""
    meta_updates: Dict[str, Any] = {}
    ext = extension.lower()

    if ext == ".csv":
        df = None
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                df = pd.read_csv(io.BytesIO(raw_bytes), encoding=enc)
                meta_updates["detected_encoding"] = enc
                break
            except UnicodeDecodeError:
                continue
        if df is None:
            raise InvalidInputError("Unable to decode CSV file with UTF-8 or Latin-1.")
    elif ext == ".xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        wb.close()
        if not sheets:
            raise InvalidInputError("Excel workbook contains no worksheets.")
        target_sheet = sheet_name or sheets[0]
        if target_sheet not in sheets:
            raise InvalidInputError(f"Worksheet '{target_sheet}' not found. Available: {sheets}")
        df = pd.read_excel(io.BytesIO(raw_bytes), sheet_name=target_sheet, engine="openpyxl")
        meta_updates["sheet_names"] = sheets
        meta_updates["selected_sheet"] = target_sheet
    else:
        raise InvalidInputError(f"Unsupported dataset extension '{ext}'.")

    if df.empty and len(df.columns) == 0:
        raise InvalidInputError("Uploaded dataset contains no columns or data.")

    cleaned_df, cleaning_summary = _clean_dataframe(df)
    schema_json = _extract_schema(cleaned_df)
    preview_json = _extract_preview(cleaned_df)
    normalized_bytes = cleaned_df.to_csv(index=False).encode("utf-8")

    return ProcessedDatasetResult(
        row_count=int(len(cleaned_df)),
        column_count=int(len(cleaned_df.columns)),
        schema_json=schema_json,
        preview_json=preview_json,
        cleaning_summary_json=cleaning_summary,
        metadata_updates=meta_updates,
        normalized_csv_bytes=normalized_bytes,
    )

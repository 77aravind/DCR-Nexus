"""S3-compatible (MinIO / AWS S3) and local object storage + streaming upload validation."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Dict, Optional, Protocol, Set

from fastapi import UploadFile

from backend.core.config import BackendSettings, get_backend_settings
from backend.core.errors import InvalidInputError, UnsupportedInputError

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming chunks

DOCUMENT_EXTENSIONS: Set[str] = {".pdf", ".docx", ".pptx", ".txt", ".md"}
DATASET_EXTENSIONS: Set[str] = {".csv", ".xlsx"}


@dataclass(frozen=True)
class ValidatedUpload:
    """Result of streaming and validating an uploaded file without unbounded RAM usage."""

    original_filename: str
    extension: str
    mime_type: str
    size_bytes: int
    sha256: str
    temp_file: BinaryIO


def sanitize_filename(filename: str) -> str:
    base = Path(filename or "upload").name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned or "file"


def build_tenant_object_key(
    *,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID,
    kind: str,
    resource_id: uuid.UUID,
    filename: str,
) -> str:
    safe_name = sanitize_filename(filename)
    unique_prefix = uuid.uuid4().hex[:12]
    return f"orgs/{organization_id}/workspaces/{workspace_id}/{kind}/{resource_id}/{unique_prefix}_{safe_name}"


def _validate_magic_bytes(ext: str, header: bytes) -> None:
    if not header:
        raise InvalidInputError("Uploaded file is empty.")
    if ext == ".pdf":
        if not header.startswith(b"%PDF-"):
            raise UnsupportedInputError("File content does not match PDF signature (%PDF-).")
    elif ext in {".docx", ".pptx", ".xlsx"}:
        if not header.startswith(b"PK\x03\x04"):
            raise UnsupportedInputError(f"File content does not match OOXML/ZIP signature for {ext}.")
    elif ext in {".csv", ".txt", ".md"}:
        if b"\x00" in header:
            raise UnsupportedInputError(f"Binary NUL bytes detected in text file ({ext}).")
        try:
            header.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                header.decode("latin-1")
            except UnicodeDecodeError as exc:
                raise UnsupportedInputError(f"Unable to decode text file ({ext}).") from exc


async def stream_upload_with_validation(
    upload: UploadFile,
    *,
    allowed_extensions: Set[str],
    max_size_mb: int,
) -> ValidatedUpload:
    """Stream an UploadFile to a SpooledTemporaryFile while validating extension, size, and signature."""
    filename = upload.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in allowed_extensions:
        raise UnsupportedInputError(
            f"Unsupported file extension '{ext or 'none'}'. Allowed: {sorted(allowed_extensions)}"
        )

    max_bytes = max_size_mb * 1024 * 1024
    hasher = hashlib.sha256()
    total_bytes = 0
    header = b""

    tmp = tempfile.SpooledTemporaryFile(max_size=5 * 1024 * 1024, mode="w+b")
    try:
        while True:
            chunk = await upload.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise InvalidInputError(
                    f"File exceeds maximum allowed size of {max_size_mb} MB."
                )
            if len(header) < 4096:
                header += chunk[: 4096 - len(header)]
            hasher.update(chunk)
            tmp.write(chunk)

        _validate_magic_bytes(ext, header)
        tmp.seek(0)
    except Exception:
        tmp.close()
        raise

    return ValidatedUpload(
        original_filename=Path(filename).name,
        extension=ext,
        mime_type=upload.content_type or "application/octet-stream",
        size_bytes=total_bytes,
        sha256=hasher.hexdigest(),
        temp_file=tmp,
    )


class ObjectStorageBackend(Protocol):
    bucket_name: str

    def put_stream(self, key: str, stream: BinaryIO, *, content_type: str = "application/octet-stream") -> str:
        ...

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        ...

    def get_bytes(self, key: str) -> bytes:
        ...

    def delete_object(self, key: str) -> None:
        ...

    def generate_presigned_url(self, key: str, expires_seconds: int = 900) -> str:
        ...


class S3ObjectStorage:
    """S3-compatible storage backend (MinIO locally, AWS S3 in production)."""

    def __init__(self, settings: BackendSettings) -> None:
        import boto3
        from botocore.client import Config as BotoConfig
        from botocore.exceptions import ClientError

        self.bucket_name = settings.s3_bucket
        self._client_error = ClientError
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name=settings.s3_region,
            config=BotoConfig(signature_version="s3v4"),
        )
        self._bucket_checked = False

    def _ensure_bucket(self) -> None:
        if self._bucket_checked:
            return
        try:
            self._client.head_bucket(Bucket=self.bucket_name)
        except self._client_error:
            self._client.create_bucket(Bucket=self.bucket_name)
        self._bucket_checked = True

    def put_stream(self, key: str, stream: BinaryIO, *, content_type: str = "application/octet-stream") -> str:
        self._ensure_bucket()
        stream.seek(0)
        self._client.upload_fileobj(
            stream,
            self.bucket_name,
            key,
            ExtraArgs={"ContentType": content_type},
        )
        return key

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        self._ensure_bucket()
        self._client.put_object(Bucket=self.bucket_name, Key=key, Body=data, ContentType=content_type)
        return key

    def get_bytes(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self.bucket_name, Key=key)
        return resp["Body"].read()

    def delete_object(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket_name, Key=key)

    def generate_presigned_url(self, key: str, expires_seconds: int = 900) -> str:
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name, "Key": key},
            ExpiresIn=expires_seconds,
        )


class LocalObjectStorage:
    """Tenant-scoped local filesystem storage for offline/CI tests."""

    def __init__(self, root_dir: str | Path, bucket_name: str = "local-bucket") -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.bucket_name = bucket_name

    def _resolve_key(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if not str(target).startswith(str(self.root)):
            raise InvalidInputError("Invalid object storage key.")
        return target

    def put_stream(self, key: str, stream: BinaryIO, *, content_type: str = "application/octet-stream") -> str:
        path = self._resolve_key(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        stream.seek(0)
        with path.open("wb") as out:
            while True:
                buf = stream.read(_CHUNK_SIZE)
                if not buf:
                    break
                out.write(buf)
        return key

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        path = self._resolve_key(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get_bytes(self, key: str) -> bytes:
        path = self._resolve_key(key)
        if not path.exists():
            raise FileNotFoundError(f"Object '{key}' not found.")
        return path.read_bytes()

    def delete_object(self, key: str) -> None:
        path = self._resolve_key(key)
        if path.exists():
            path.unlink()

    def generate_presigned_url(self, key: str, expires_seconds: int = 900) -> str:
        return f"local://{self.bucket_name}/{key}"


def get_object_storage(settings: Optional[BackendSettings] = None) -> ObjectStorageBackend:
    cfg = settings or get_backend_settings()
    if cfg.storage_backend.lower() == "local":
        return LocalObjectStorage(cfg.local_storage_dir, bucket_name=cfg.s3_bucket)
    return S3ObjectStorage(cfg)

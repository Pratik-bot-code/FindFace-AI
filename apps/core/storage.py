"""Storage abstraction for private media and vector artifacts.

Ensures private event photographs, thumbnails, and FAISS/NumPy vector files
are never exposed through public static/media URLs and can transition cleanly
from local private filesystem storage to private S3-compatible object storage.
"""

import os
import tempfile
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, Storage


def get_private_media_root() -> Path:
    """Return and ensure the local private media directory exists."""
    root = Path(settings.PRIVATE_MEDIA_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_vector_store_root() -> Path:
    """Return and ensure the local vector store directory exists."""
    root = Path(settings.VECTOR_STORE_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    return root


def validate_storage_key(key: str) -> Path:
    """Sanitize a relative storage key and block path traversal attempts."""
    cleaned = key.strip().lstrip("/\\")
    rel_path = Path(cleaned)
    if (
        not cleaned
        or rel_path.is_absolute()
        or ".." in rel_path.parts
        or "\\" in key
        or any(part in {"", ".", ".."} for part in rel_path.parts)
    ):
        raise ValueError(f"Invalid storage key: {key!r}")
    return rel_path


def resolve_private_path(key: str) -> Path:
    """Resolve a storage key inside PRIVATE_MEDIA_ROOT safely."""
    if settings.STORAGE_BACKEND != "local":
        raise ImproperlyConfigured(
            "Local path resolution is unavailable for "
            f"STORAGE_BACKEND={settings.STORAGE_BACKEND!r}."
        )
    root = get_private_media_root().resolve()
    target = (root / validate_storage_key(key)).resolve()
    if root not in target.parents:
        raise ValueError(f"Storage key escapes private root: {key!r}")
    return target


class PrivateLocalStorage(FileSystemStorage):
    """Local filesystem storage strictly isolated from public media/static URLs."""

    def __init__(self, location=None):
        root = Path(location) if location else get_private_media_root()
        root.mkdir(parents=True, exist_ok=True)
        super().__init__(location=str(root), base_url=None)

    def url(self, name: str) -> str:
        raise ValueError(
            "PrivateLocalStorage does not expose public URLs. "
            "Serve files via authenticated Django views."
        )

    def path(self, name: str) -> str:
        validate_storage_key(name)
        resolved = super().path(name)
        root = Path(self.location).resolve()
        target = Path(resolved).resolve()
        if root not in target.parents:
            raise ValueError(f"Storage key escapes private root: {name!r}")
        return resolved


@lru_cache(maxsize=4)
def _build_storage(backend: str, private_root: str) -> Storage:
    if backend == "local":
        return PrivateLocalStorage(location=private_root)
    if backend == "s3":
        from storages.backends.s3boto3 import S3Boto3Storage

        return S3Boto3Storage(
            bucket_name=settings.AWS_STORAGE_BUCKET_NAME,
            region_name=settings.AWS_S3_REGION_NAME or None,
            endpoint_url=settings.AWS_S3_ENDPOINT_URL or None,
            default_acl="private",
            querystring_auth=True,
            file_overwrite=False,
        )
    raise ImproperlyConfigured(f"Unsupported STORAGE_BACKEND: {backend!r}")


def get_private_storage() -> Storage:
    """Return the active private Django Storage backend (local or S3)."""
    return _build_storage(
        settings.STORAGE_BACKEND,
        str(Path(settings.PRIVATE_MEDIA_ROOT)),
    )


def save_private_bytes(key: str, data: bytes) -> str:
    """Persist raw bytes at a deterministic private storage key without overwriting."""
    rel = validate_storage_key(key).as_posix()
    storage = get_private_storage()
    if storage.exists(rel):
        return rel
    return storage.save(rel, ContentFile(data))


def save_private_bytes_overwrite(key: str, data: bytes) -> str:
    """Persist bytes at a private storage key, replacing any prior file (e.g. thumbnails)."""
    rel = validate_storage_key(key).as_posix()
    storage = get_private_storage()
    if storage.exists(rel):
        storage.delete(rel)
    return storage.save(rel, ContentFile(data))


def open_private_file(key: str):
    """Open a private file handle for streaming through authorized views."""
    rel = validate_storage_key(key).as_posix()
    storage = get_private_storage()
    return storage.open(rel, mode="rb")


def delete_private_file(key: str) -> None:
    """Delete a file from private storage if it exists."""
    if not key:
        return
    rel = validate_storage_key(key).as_posix()
    storage = get_private_storage()
    if storage.exists(rel):
        storage.delete(rel)


def private_file_exists(key: str) -> bool:
    """Return True if the private storage key currently exists."""
    if not key:
        return False
    rel = validate_storage_key(key).as_posix()
    return get_private_storage().exists(rel)


def resolve_vector_path(key: str) -> Path:
    """Resolve a relative storage key safely inside VECTOR_STORE_ROOT."""
    root = get_vector_store_root().resolve()
    target = (root / validate_storage_key(key)).resolve()
    if root not in target.parents:
        raise ValueError(f"Vector key escapes vector store root: {key!r}")
    return target


def write_vector_bytes_atomic(key: str, data: bytes) -> Path:
    """Atomically write bytes inside VECTOR_STORE_ROOT using temp file + os.replace."""
    target = resolve_vector_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp_")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return target


def read_vector_bytes(key: str) -> bytes:
    """Read binary vector/index bytes safely from VECTOR_STORE_ROOT."""
    target = resolve_vector_path(key)
    return target.read_bytes()


def delete_vector_file(key: str) -> None:
    """Delete a file inside VECTOR_STORE_ROOT if it exists."""
    if not key:
        return
    target = resolve_vector_path(key)
    if target.exists():
        target.unlink()


def vector_file_exists(key: str) -> bool:
    """Return True if a vector/index file exists inside VECTOR_STORE_ROOT."""
    if not key:
        return False
    return resolve_vector_path(key).exists()

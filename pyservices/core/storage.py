"""Encrypted file storage (PRD database §10.11).

Every stored file is encrypted (``Crypto.encrypt_bytes``) before it reaches the blob store; ``core_files`` keeps the
plaintext's size and SHA-256. Two blob stores: ``LocalBlobStore`` (``STORAGE_LOCAL_DIR``) and ``S3BlobStore``
(PyServices' own bucket prefix, SSE-S3 on every put).

Blobs follow the session's transaction (B16, B22), through session events that ``save`` / ``delete_content`` attach
once per session, so every commit and rollback is covered (``get_session``, ``run_job``, a job's own units):

- ``save`` stores the blob **before** inserting its row and appends ``(store, key)`` to
  ``session.info["pyservices_new_blobs"]``; on rollback those blobs are deleted, on commit the list is cleared.
  Nothing is ever deleted at save time.
- ``delete_content`` sets ``content_deleted_at`` and appends ``(store, key)`` to
  ``session.info["pyservices_deleted_blobs"]``; the blob is deleted only **after** the commit, and the list is
  forgotten on rollback (the row then still has its content).
- Savepoints (B23): SQLAlchemy fires ``after_commit`` / ``after_rollback`` for savepoints too, so the lists above are
  settled only when the outermost transaction ends. A savepoint that rolls back deletes the blobs saved since it began
  and drops the deletes queued since then; a released savepoint changes nothing.

Deletions are best effort: a failure is logged as WARNING ``blob_cleanup_failed`` with the key only. A session closed
without commit or rollback fires neither event and leaves an unused encrypted blob (no caller does this).
"""

import io
import logging
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Protocol

from fastapi import Request
from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.config import PROJECT_ROOT, Settings
from pyservices.core.crypto import Crypto, sha256
from pyservices.core.db import DbSession
from pyservices.core.exceptions import BlobMissing, ConfigMissing, FileContentDeleted, FileTooLarge
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreFile

logger = logging.getLogger(__name__)

NEW_BLOBS = "pyservices_new_blobs"  # session.info key: (store, key) of blobs saved in the current transaction
DELETED_BLOBS = "pyservices_deleted_blobs"  # session.info key: (store, key) of blobs to delete after the commit
SAVEPOINT_MARKS = "pyservices_blob_marks"  # session.info key: open savepoint → both list lengths when it began

MIB = 1024 * 1024
SIZE_LIMITS = {"attachment": 5 * MIB, "raw_email": 25 * MIB, "excel_import": 5 * MIB}  # ck_cf_size
_FOLDERS = {"attachment": "attachments", "raw_email": "raw-emails", "excel_import": "imports"}
FILENAME_MAX = 255  # core_files.original_filename
STORAGE_KEY_MAX = 500  # core_files.storage_key

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLS, DOC = "application/vnd.ms-excel", "application/msword"
EML = "message/rfc822"
PDF_OR_IMAGE = ("application/pdf", "image/png", "image/jpeg")  # what a browser shows safely; the rest is downloaded
ATTACHMENT_TYPES = (*PDF_OR_IMAGE, DOCX, DOC, XLSX, XLS)  # B129
_SEGMENT_RE = re.compile(r"[A-Za-z0-9._-]+")
_FILENAME_DROP_RE = re.compile(r"[/\\\x00-\x1f\x7f]")  # path separators and control characters


def check_key(key: str) -> str:
    """A relative ``/``-separated ASCII key without ``.``/``..`` segments; ``ValueError`` otherwise."""
    if not isinstance(key, str) or not key or len(key) > STORAGE_KEY_MAX or key.startswith("/"):
        raise ValueError("invalid storage key")
    for segment in key.split("/"):
        if segment in ("", ".", "..") or not _SEGMENT_RE.fullmatch(segment):
            raise ValueError("invalid storage key")
    return key


class BlobStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...  # raises BlobMissing

    def delete(self, key: str) -> None: ...  # idempotent


class LocalBlobStore:
    """Files under ``root``; key → ``root / key``. Writes are atomic (a temporary file, then ``os.replace``)."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self._root / PurePosixPath(check_key(key))).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("invalid storage key")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{new_id()}.tmp")
        try:
            with open(temporary, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())  # on disk before the replace: a committed row never meets an empty file
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        _fsync_folder(path.parent)

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise BlobMissing("the stored file is missing") from None

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


def _fsync_folder(folder: Path) -> None:
    """Makes the replace itself durable (POSIX only; Windows cannot open a folder for fsync)."""
    if os.name == "nt":
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class S3BlobStore:
    """Objects in ``bucket`` (keys already carry ``S3_PREFIX``), stored with SSE-S3 (``ServerSideEncryption``
    ``AES256``) on top of the application encryption. Credentials come from the standard AWS environment."""

    def __init__(self, bucket: str, client: Any = None, region: str | None = None) -> None:
        if client is None:
            import boto3

            client = boto3.client("s3", region_name=region)
        self._bucket = bucket
        self._client = client

    def put(self, key: str, data: bytes) -> None:
        self._client.put_object(Bucket=self._bucket, Key=check_key(key), Body=data, ServerSideEncryption="AES256")

    def get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            response = self._client.get_object(Bucket=self._bucket, Key=check_key(key))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise BlobMissing("the stored file is missing") from None
            raise
        return response["Body"].read()

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=check_key(key))  # S3 deletes are idempotent


def get_blob_store(settings: Settings) -> BlobStore:
    """``STORAGE_BACKEND``: ``local`` (``STORAGE_LOCAL_DIR``, relative to the PyServices folder) or ``s3``."""
    if settings.storage_backend == "local":
        root = Path(settings.storage_local_dir)
        return LocalBlobStore(root if root.is_absolute() else PROJECT_ROOT / root)
    if settings.storage_backend == "s3":
        if settings.s3_bucket is None:
            raise ConfigMissing("S3_BUCKET")
        return S3BlobStore(settings.s3_bucket, region=settings.aws_region)
    raise ValueError("STORAGE_BACKEND is malformed")


def sniff_content_type(data: bytes, filename: str) -> str:
    """The content type from the file's first bytes; the filename only marks a raw email (``.eml``)."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"PK\x03\x04") and (office := _office_type(_zip_names(data))) is not None:
        return office
    if data.startswith(_OLE) and (office := _old_office_type(data, filename)) is not None:
        return office
    if filename.lower().endswith(".eml"):
        return EML
    return "application/octet-stream"


def attachment_type(data: bytes, filename: str) -> str | None:
    """The content type of a file taken from an airport (``ATTACHMENT_TYPES``, by content), or None for any other type
    and for a Word or Excel file with macros or a password (B129: staff open these files, and nothing scans them)."""
    content_type = sniff_content_type(data, filename)
    return content_type if content_type in ATTACHMENT_TYPES and not _has_macros(data) else None


_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # Word and Excel 97-2003 (.doc, .xls)


def _zip_names(data: bytes) -> list[str]:
    """The names in a zip file (its directory only, nothing is unpacked); none for a broken one."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.namelist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return []


def _office_type(names: list[str]) -> str | None:
    if "[Content_Types].xml" not in names:
        return None
    for folder, content_type in (("xl/", XLSX), ("word/", DOCX)):
        if any(name.startswith(folder) for name in names):
            return content_type
    return None


def _old_office_type(data: bytes, filename: str) -> str | None:
    """By the names of its streams; one file can hold the other as an object, then the filename decides."""
    word = "WordDocument".encode("utf-16-le") in data
    excel = any(f"{name}\0".encode("utf-16-le") in data for name in ("Workbook", "Book"))
    if word and excel:
        return XLS if filename.lower().endswith(".xls") else DOC
    return DOC if word else XLS if excel else None


def _has_macros(data: bytes) -> bool:
    if data.startswith(_OLE):
        return "_VBA_PROJECT".encode("utf-16-le") in data
    names = _zip_names(data) if data.startswith(b"PK\x03\x04") else []
    return any(name.lower().endswith("vbaproject.bin") or name.startswith("xl/macrosheets/") for name in names)


def _clean_filename(filename: str) -> str:
    """Path separators and control characters (< 0x20, 0x7f) removed, stripped, cut to 255 characters; ``file`` when
    nothing is left (the column is NOT NULL)."""
    cleaned = _FILENAME_DROP_RE.sub("", filename).strip()[:FILENAME_MAX]
    return cleaned or "file"


def _delete_blobs(entries: list[tuple[BlobStore, str]]) -> None:
    for store, key in entries:
        try:
            store.delete(key)
        except Exception:
            logger.warning("blob_cleanup_failed", extra={"key": key})


def _after_transaction_create(session: Session, transaction: SessionTransaction) -> None:
    """A savepoint remembers how long both lists were when it began (B23)."""
    if transaction.nested:
        marks = session.info.setdefault(SAVEPOINT_MARKS, {})
        marks[transaction] = (len(session.info.get(NEW_BLOBS, ())), len(session.info.get(DELETED_BLOBS, ())))


def _after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    session.info.get(SAVEPOINT_MARKS, {}).pop(transaction, None)


def _after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return  # a savepoint was released: its blobs now belong to the enclosing transaction
    session.info.pop(NEW_BLOBS, None)
    _delete_blobs(session.info.pop(DELETED_BLOBS, None) or [])


def _after_rollback(session: Session) -> None:
    if session.in_nested_transaction():
        _rollback_savepoint(session)
        return
    session.info.pop(DELETED_BLOBS, None)
    _delete_blobs(session.info.pop(NEW_BLOBS, None) or [])


def _rollback_savepoint(session: Session) -> None:
    """Only what the rolled-back savepoint added: its new blobs are deleted, its queued deletes dropped. A savepoint
    without a mark began before the events were attached, so both lists were empty then."""
    savepoint = session.get_nested_transaction()  # inside the event: the savepoint being rolled back
    new_mark, deleted_mark = session.info.get(SAVEPOINT_MARKS, {}).get(savepoint, (0, 0))
    new_blobs = session.info.get(NEW_BLOBS, [])
    _delete_blobs(new_blobs[new_mark:])
    del new_blobs[new_mark:]
    del session.info.get(DELETED_BLOBS, [])[deleted_mark:]


def _track(session: Session, info_key: str, store: BlobStore, key: str) -> None:
    """Queues ``(store, key)`` under ``info_key``; attaches the transaction events once per session."""
    if not event.contains(session, "after_commit", _after_commit):
        event.listen(session, "after_transaction_create", _after_transaction_create)
        event.listen(session, "after_transaction_end", _after_transaction_end)
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_rollback", _after_rollback)
    session.info.setdefault(info_key, []).append((store, key))


class FileService:
    def __init__(self, session: Session, store: BlobStore, crypto: Crypto, backend: str, prefix: str) -> None:
        self._session = session
        self._store = store
        self._crypto = crypto
        self._backend = backend
        self._prefix = prefix.strip("/")

    def save(
        self,
        *,
        module: str,
        purpose: Literal["attachment", "raw_email", "excel_import"],
        filename: str,
        data: bytes,
        key_folder: str | None = None,
        delete_after: datetime | None = None,
        created_by: str | None = None,
    ) -> CoreFile:
        """Encrypts and stores ``data``, then inserts its ``core_files`` row (flushed). ``FileTooLarge`` over the
        purpose limit. Key: ``{prefix}/{module}/{folder}/{id}``; folder = ``key_folder`` (form uploads:
        ``form-uploads/<email_id>``) or ``attachments|raw-emails|imports/YYYY/MM`` (UTC)."""
        limit = SIZE_LIMITS.get(purpose)
        if limit is None:
            raise ValueError("unknown file purpose")
        if len(data) > limit:
            raise FileTooLarge(f"the file is larger than {limit // MIB} MiB")
        file_id = new_id()
        now = clock.utcnow()
        folder = key_folder if key_folder is not None else f"{_FOLDERS[purpose]}/{now:%Y/%m}"
        key = check_key("/".join(part for part in (self._prefix, module, folder, file_id) if part))
        token = self._crypto.encrypt_bytes(data, limit=limit)

        self._store.put(key, token)
        _track(self._session, NEW_BLOBS, self._store, key)
        row = CoreFile(
            id=file_id,
            module=module,
            purpose=purpose,
            storage_backend=self._backend,
            storage_key=key,
            original_filename=_clean_filename(filename),
            content_type=EML if purpose == "raw_email" else sniff_content_type(data, filename),
            size_bytes=len(data),
            sha256=sha256(data),
            enc_key_id=self._crypto.current_key_id,
            delete_after=delete_after,
            created_by=created_by,
            updated_by=created_by,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def read(self, file: CoreFile) -> bytes:
        """The plaintext; ``FileContentDeleted`` once the retention job removed the content."""
        if file.content_deleted_at is not None:
            raise FileContentDeleted("the file's content was deleted")
        return self._crypto.decrypt_bytes(self._store.get(file.storage_key))

    def delete_content(self, file: CoreFile) -> None:
        """Sets ``content_deleted_at``; the stored object is deleted after the commit (B22). The row stays."""
        if file.content_deleted_at is None:
            file.content_deleted_at = clock.utcnow()
        _track(self._session, DELETED_BLOBS, self._store, file.storage_key)

    def reencrypt(self, file: CoreFile) -> None:
        """Re-encrypts the stored object with the current key and updates ``enc_key_id``."""
        if file.content_deleted_at is not None:
            raise FileContentDeleted("the file's content was deleted")
        self._store.put(file.storage_key, self._crypto.reencrypt(self._store.get(file.storage_key)))
        file.enc_key_id = self._crypto.current_key_id


def get_file_service(request: Request, session: DbSession) -> FileService:
    """FastAPI dependency: one ``FileService`` per request on the route's own session (B19), built from
    ``request.app.state.settings`` (B24): ``get_blob_store(settings)``, ``get_crypto()``, the settings' backend, and
    ``S3_PREFIX`` for s3 (``""`` for local). Tests override it."""
    settings: Settings = request.app.state.settings
    prefix = settings.s3_prefix if settings.storage_backend == "s3" else ""
    return FileService(session, get_blob_store(settings), crypto_module.get_crypto(), settings.storage_backend, prefix)

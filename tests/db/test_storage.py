"""Encrypted file storage (PRD database §10.11, §14.2 ``test_storage.py``). S3 is a fake client, never real AWS."""

import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import storage as storage_module
from pyservices.core.config import PROJECT_ROOT, Settings
from pyservices.core.crypto import Crypto, sha256
from pyservices.core.exceptions import BlobMissing, ConfigMissing, FileContentDeleted, FileTooLarge
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreFile
from pyservices.core.storage import (
    DELETED_BLOBS,
    DOCX,
    NEW_BLOBS,
    FileService,
    LocalBlobStore,
    S3BlobStore,
    attachment_type,
    get_blob_store,
    sniff_content_type,
)

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
PLAINTEXT = b"%PDF-1.7 sample attachment body"
MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path)


@pytest.fixture
def files(db_session: Session, store: LocalBlobStore, crypto: Crypto) -> FileService:
    return FileService(db_session, store, crypto, "local", "")


def _save(files: FileService, data: bytes = PLAINTEXT, **values) -> CoreFile:
    defaults = {"module": "onboarding", "purpose": "attachment", "filename": "letter.pdf", "data": data}
    return files.save(**(defaults | values))


def test_local_round_trip(files: FileService, store: LocalBlobStore, tmp_path: Path, crypto: Crypto):
    row = _save(files, created_by="admin-7")
    assert files.read(row) == PLAINTEXT
    on_disk = (tmp_path / row.storage_key).read_bytes()
    assert PLAINTEXT not in on_disk and b"sample attachment" not in on_disk
    assert crypto.decrypt_bytes(on_disk) == PLAINTEXT
    assert (row.size_bytes, row.sha256, row.enc_key_id) == (len(PLAINTEXT), sha256(PLAINTEXT), crypto.current_key_id)
    assert (row.storage_backend, row.content_type, row.original_filename, row.created_by) == (
        "local",
        "application/pdf",
        "letter.pdf",
        "admin-7",
    )
    assert row.storage_key == f"onboarding/attachments/2026/10/{row.id}"


def test_default_folders_per_purpose(files: FileService):
    assert _save(files, purpose="raw_email", filename="x.eml").storage_key.startswith("onboarding/raw-emails/2026/10/")
    assert _save(files, purpose="excel_import").storage_key.startswith("onboarding/imports/2026/10/")


def test_raw_email_content_type(files: FileService):
    assert _save(files, purpose="raw_email", data=b"From: a\r\n\r\nbody").content_type == "message/rfc822"


def test_size_limit(files: FileService):
    with pytest.raises(FileTooLarge):
        _save(files, data=b"x" * (5 * MIB + 1))
    with pytest.raises(FileTooLarge):
        _save(files, purpose="raw_email", data=b"x" * (25 * MIB + 1))
    assert _save(files, purpose="raw_email", data=b"x" * (6 * MIB)).size_bytes == 6 * MIB
    assert _save(files, data=b"x" * (5 * MIB)).size_bytes == 5 * MIB


def test_delete_content_deletes_the_blob_after_the_commit(files: FileService, db_session: Session, tmp_path: Path):
    row = _save(files)
    db_session.commit()
    files.delete_content(row)
    assert row.content_deleted_at == NOW
    assert (tmp_path / row.storage_key).exists()  # still there until the commit
    with pytest.raises(FileContentDeleted):
        files.read(row)
    db_session.commit()
    assert not (tmp_path / row.storage_key).exists()
    assert not db_session.info.get(DELETED_BLOBS)
    files.delete_content(row)  # idempotent
    db_session.commit()


def test_delete_content_is_forgotten_on_rollback(files: FileService, db_session: Session, tmp_path: Path):
    row = _save(files)
    db_session.commit()
    files.delete_content(row)
    db_session.rollback()
    assert (tmp_path / row.storage_key).exists()
    assert not db_session.info.get(DELETED_BLOBS)
    db_session.commit()  # a later commit deletes nothing
    assert (tmp_path / row.storage_key).exists()


def test_missing_blob(files: FileService, store: LocalBlobStore):
    row = _save(files)
    store.delete(row.storage_key)
    store.delete(row.storage_key)  # idempotent
    with pytest.raises(BlobMissing):
        files.read(row)


@pytest.mark.parametrize("key", ["../x", "a/../b", "/abs/x", "a//b", "a/./b", "C:/x", "a\\b", ""])
def test_unsafe_keys_refused(store: LocalBlobStore, key: str):
    for operation in (lambda: store.put(key, b"x"), lambda: store.get(key), lambda: store.delete(key)):
        with pytest.raises(ValueError):
            operation()


def test_atomic_write_leaves_no_temporary_file(store: LocalBlobStore, tmp_path: Path):
    store.put("a/b/c", b"one")
    store.put("a/b/c", b"two")
    assert store.get("a/b/c") == b"two"
    assert [path.name for path in (tmp_path / "a" / "b").iterdir()] == ["c"]


OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _zip(*names: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "filename", "expected"),
    [
        (b"%PDF-1.4 ...", "a.bin", "application/pdf"),
        (b"\x89PNG\r\n\x1a\n...", "a.pdf", "image/png"),
        (b"\xff\xd8\xff\xe0...", "a.png", "image/jpeg"),
        (
            _zip("[Content_Types].xml", "xl/workbook.xml"),
            "a.zip",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (_zip("[Content_Types].xml", "word/document.xml"), "a.xlsx", DOCX),
        (_zip("[Content_Types].xml", "ppt/presentation.xml"), "a.docx", "application/octet-stream"),
        (OLE + "WordDocument".encode("utf-16-le"), "a.bin", "application/msword"),
        (OLE + "Workbook\0".encode("utf-16-le"), "a.doc", "application/vnd.ms-excel"),
        (OLE + "WordDocument Workbook\0".encode("utf-16-le"), "a.xls", "application/vnd.ms-excel"),
        (OLE + b"another program's file", "a.doc", "application/octet-stream"),
        (b"PK\x03\x04 broken zip", "a.xlsx", "application/octet-stream"),
        (b"plain text", "a.pdf", "application/octet-stream"),
        (b"From: a\r\n", "reply.eml", "message/rfc822"),
    ],
)
def test_sniffing(data: bytes, filename: str, expected: str):
    assert sniff_content_type(data, filename) == expected


@pytest.mark.parametrize(
    ("data", "accepted"),
    [
        (b"%PDF-1.4 ...", True),
        (_zip("[Content_Types].xml", "word/document.xml"), True),
        (_zip("[Content_Types].xml", "xl/workbook.xml"), True),
        (OLE + "WordDocument".encode("utf-16-le"), True),
        (_zip("[Content_Types].xml", "word/document.xml", "word/vbaProject.bin"), False),
        (_zip("[Content_Types].xml", "xl/workbook.xml", "xl/vbaProject.bin"), False),
        (_zip("[Content_Types].xml", "xl/workbook.xml", "xl/macrosheets/sheet1.xml"), False),
        (OLE + "WordDocument _VBA_PROJECT".encode("utf-16-le"), False),
        (OLE + "EncryptedPackage".encode("utf-16-le"), False),  # a password
        (_zip("setup.exe"), False),
        (b"MZ\x90\x00", False),
        (b"<html><script></script></html>", False),
    ],
)
def test_attachment_types(data: bytes, accepted: bool):
    """B129: Word and Excel too, by content whatever the name; never with macros, never a program, zip or web page."""
    assert (attachment_type(data, "slots.docx") is not None) == accepted


def test_form_upload_key_layout(files: FileService):
    email_id = new_id()
    row = _save(files, key_folder=f"form-uploads/{email_id}")
    assert row.storage_key == f"onboarding/form-uploads/{email_id}/{row.id}"


def test_filename_is_cleaned(files: FileService):
    assert _save(files, filename="a\r\nb\x00.pdf").original_filename == "ab.pdf"
    assert _save(files, filename="\tx\x1fy\x7f.pdf ").original_filename == "xy.pdf"
    assert _save(files, filename="\r\n").original_filename == "file"
    assert _save(files, filename="..\\..//etc/passwd").original_filename == "....etcpasswd"
    assert _save(files, filename="a" * 300 + ".pdf").original_filename == "a" * 255


def test_reencrypt_uses_the_current_key(db_session: Session, store: LocalBlobStore, crypto_keys):
    old = Crypto(crypto_keys[1:])  # k1 only
    row = FileService(db_session, store, old, "local", "").save(
        module="onboarding", purpose="attachment", filename="a.pdf", data=PLAINTEXT
    )
    assert row.enc_key_id == "k1"
    rotated = Crypto(crypto_keys)  # k2 current, k1 still decrypts
    files = FileService(db_session, store, rotated, "local", "")
    files.reencrypt(row)
    assert row.enc_key_id == "k2"
    assert Crypto(crypto_keys[:1]).decrypt_bytes(store.get(row.storage_key)) == PLAINTEXT
    assert files.read(row) == PLAINTEXT


def test_blob_of_a_rolled_back_transaction_is_deleted(files: FileService, db_session: Session, tmp_path: Path):
    kept = _save(files)
    db_session.commit()  # (a savepoint in the test) the list is cleared on commit
    assert not db_session.info.get(NEW_BLOBS)
    dropped = _save(files)
    assert [key for _, key in db_session.info[NEW_BLOBS]] == [dropped.storage_key]
    db_session.rollback()
    assert not (tmp_path / dropped.storage_key).exists()
    assert (tmp_path / kept.storage_key).exists()
    assert not db_session.info.get(NEW_BLOBS)


class FakeS3:
    """Stands in for a boto3 S3 client (no network)."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.puts: list[dict] = []

    def put_object(self, **kwargs) -> dict:
        self.puts.append(kwargs)
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]
        return {}

    def get_object(self, *, Bucket: str, Key: str) -> dict:  # noqa: N803 - boto3's names
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def delete_object(self, *, Bucket: str, Key: str) -> dict:  # noqa: N803 - boto3's names
        self.objects.pop((Bucket, Key), None)
        return {}


def test_s3_store_with_a_fake_client(db_session: Session, crypto: Crypto):
    client = FakeS3()
    files = FileService(db_session, S3BlobStore("sf-bucket", client=client), crypto, "s3", "pyservices")
    email_id = new_id()
    row = _save(files, key_folder=f"form-uploads/{email_id}")
    assert row.storage_key == f"pyservices/onboarding/form-uploads/{email_id}/{row.id}"
    [put] = client.puts
    assert (put["Bucket"], put["Key"], put["ServerSideEncryption"]) == ("sf-bucket", row.storage_key, "AES256")
    assert PLAINTEXT not in put["Body"]
    assert files.read(row) == PLAINTEXT
    files.delete_content(row)
    db_session.commit()
    assert client.objects == {}
    with pytest.raises(BlobMissing):
        S3BlobStore("sf-bucket", client=client).get(row.storage_key)


def test_get_blob_store():
    store = get_blob_store(Settings(_env_file=None))
    assert isinstance(store, LocalBlobStore) and store._root == (PROJECT_ROOT / "out" / "storage").resolve()
    with pytest.raises(ConfigMissing, match="S3_BUCKET"):
        get_blob_store(Settings(_env_file=None, storage_backend="s3"))
    with pytest.raises(ValueError, match="^STORAGE_BACKEND is malformed$"):
        get_blob_store(Settings(_env_file=None, storage_backend="ftp"))


def test_two_stores_in_one_transaction(db_session: Session, crypto: Crypto, tmp_path: Path):
    """Each pending blob keeps its own store; nothing is deleted at save time (B22)."""

    def save_both() -> list[Path]:
        rows = [
            _save(FileService(db_session, LocalBlobStore(tmp_path), crypto, "local", ""), filename=name)
            for name in ("a.pdf", "b.pdf")
        ]
        return [tmp_path / row.storage_key for row in rows]

    committed = save_both()
    assert all(path.exists() for path in committed)
    db_session.commit()
    assert all(path.exists() for path in committed)

    rolled_back = save_both()
    db_session.rollback()
    assert not any(path.exists() for path in rolled_back)
    assert all(path.exists() for path in committed)


def test_savepoint_rollback_deletes_only_its_own_blobs(db_session: Session, files: FileService, tmp_path: Path):
    """B23: SQLAlchemy fires after_rollback for a savepoint too; only the savepoint's blob may go."""
    earlier = tmp_path / _save(files, filename="earlier.pdf").storage_key
    savepoint = db_session.begin_nested()
    inner = tmp_path / _save(files, filename="inner.pdf").storage_key
    savepoint.rollback()
    assert not inner.exists()
    assert earlier.exists()
    db_session.commit()
    assert earlier.exists()
    assert NEW_BLOBS not in db_session.info and DELETED_BLOBS not in db_session.info


def test_savepoint_begun_before_the_first_blob(db_session: Session, files: FileService, tmp_path: Path):
    """A savepoint that began before the events were attached has no mark: everything tracked is its own."""
    savepoint = db_session.begin_nested()
    inner = tmp_path / _save(files).storage_key
    savepoint.rollback()
    assert not inner.exists()
    later = tmp_path / _save(files).storage_key
    db_session.commit()
    assert later.exists()


def test_delete_content_in_a_rolled_back_savepoint_keeps_the_file(
    db_session: Session, files: FileService, tmp_path: Path
):
    row = _save(files)
    db_session.commit()
    path = tmp_path / row.storage_key
    savepoint = db_session.begin_nested()
    files.delete_content(row)
    savepoint.rollback()
    db_session.commit()
    assert path.exists()
    db_session.refresh(row)
    assert row.content_deleted_at is None and files.read(row) == PLAINTEXT


def test_released_savepoint_waits_for_the_outer_transaction(db_session: Session, files: FileService, tmp_path: Path):
    """A released savepoint settles nothing: its new blobs go and its deletes are dropped if the outer one rolls
    back, and its deletes happen only after the outer commit."""
    kept = _save(files)
    db_session.commit()
    kept_path = tmp_path / kept.storage_key

    with db_session.begin_nested():
        new_path = tmp_path / _save(files).storage_key
        files.delete_content(kept)
    assert new_path.exists() and kept_path.exists()  # released: nothing deleted yet
    db_session.rollback()
    assert not new_path.exists()
    assert kept_path.exists()

    db_session.refresh(kept)
    with db_session.begin_nested():
        files.delete_content(kept)
    assert kept_path.exists()
    db_session.commit()
    assert not kept_path.exists()


def test_local_write_is_fsynced_before_the_replace(store: LocalBlobStore, monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    real_fsync, real_replace = storage_module.os.fsync, storage_module.os.replace

    def fsync(descriptor: int) -> None:
        calls.append("fsync")
        real_fsync(descriptor)

    def replace(source, target) -> None:
        calls.append("replace")
        real_replace(source, target)

    monkeypatch.setattr(storage_module.os, "fsync", fsync)
    monkeypatch.setattr(storage_module.os, "replace", replace)
    store.put("a/b", b"data")
    folder = ["fsync"] if storage_module.os.name != "nt" else []  # the folder: POSIX only
    assert calls == ["fsync", "replace", *folder]
    assert store.get("a/b") == b"data"

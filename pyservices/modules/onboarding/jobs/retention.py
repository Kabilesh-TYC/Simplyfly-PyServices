"""Retention cleanup job (PRD API §23.8), daily.

Batches of 500, one commit per batch, in this order:

1. inbound emails past ``content_delete_after``: bodies NULL, the raw file's content deleted, ``content_deleted_at``;
2. ``core_files`` past ``delete_after`` that still have content: ``FileService.delete_content`` (unused attachments,
   form uploads after 1 day, raw emails);
3. answer sets past ``raw_payload_delete_after``: ``raw_payload_enc = NULL``, ``raw_payload_deleted_at``;
   3a. Zoho Forms deliveries past ``payload_delete_after`` (B73; never assigned, the others have no payload left):
   ``payload_enc = NULL``, ``payload_deleted_at``;
4. ``core_change_set_ips`` past ``delete_after``: deleted;
5. ``core_job_runs`` older than 180 days: deleted.

Evidence under review is kept (B17): steps 1 and 3 skip a row whose answer set (the inbound email's newest set, or the
set itself) is ``needs_review``, and so does step 2 for the raw email of such a reply; a later day handles them once
the set is confirmed or rejected. Counts go to the run
summary; nothing is recorded in the history (operational deletions; the rows' timestamps show them).
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, delete, or_, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.config import Settings
from pyservices.core.jobs import JobContext
from pyservices.core.models.core import CoreChangeSetIp, CoreFile, CoreJobRun
from pyservices.core.storage import FileService, get_blob_store
from pyservices.modules.onboarding.models import OnboardingAnswerSet, OnboardingInboundEmail, OnboardingZohoSubmission

MODULE = "onboarding"
BATCH = 500
JOB_RUN_RETENTION = timedelta(days=180)
SUMMARY_KEYS = (
    "replyContentsDeleted",
    "filesDeleted",
    "rawPayloadsDeleted",
    "zohoPayloadsDeleted",
    "ipAddressesDeleted",
    "jobRunsDeleted",
)


def _newest_set_not_in_review() -> ColumnElement[bool]:
    """The inbound email's newest answer set (if any) is not ``needs_review``."""
    newest = (
        select(OnboardingAnswerSet.status)
        .where(OnboardingAnswerSet.inbound_email_id == OnboardingInboundEmail.id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
        .limit(1)
        .correlate(OnboardingInboundEmail)
        .scalar_subquery()
    )
    return or_(newest.is_(None), newest != "needs_review")


def _batches(session: Session, step: Callable[[], int]) -> int:
    """Runs ``step`` (one batch, returning how many rows it handled) and commits, until a batch is not full."""
    total = 0
    while True:
        done = step()
        session.commit()
        total += done
        if done < BATCH:
            return total


class Retention:
    def __init__(self, ctx: JobContext, files: FileService, now: datetime) -> None:
        self.session = ctx.session
        self.ctx = ctx
        self.files = files
        self.now = now

    def run(self) -> None:
        session = self.session
        summary = {
            "replyContentsDeleted": _batches(session, self.reply_contents),
            "filesDeleted": _batches(session, self.file_contents),
            "rawPayloadsDeleted": _batches(session, self.raw_payloads),
            "zohoPayloadsDeleted": _batches(session, self.zoho_payloads),
            "ipAddressesDeleted": _batches(session, self.ip_addresses),
            "jobRunsDeleted": _batches(session, self.job_runs),
        }
        self.ctx.summary.update(summary)

    def reply_contents(self) -> int:
        """Step 1."""
        rows = self.session.scalars(
            select(OnboardingInboundEmail)
            .where(
                OnboardingInboundEmail.content_delete_after <= self.now,
                OnboardingInboundEmail.content_deleted_at.is_(None),
                _newest_set_not_in_review(),
            )
            .order_by(OnboardingInboundEmail.id)
            .limit(BATCH)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        raw_ids = [row.raw_file_id for row in rows if row.raw_file_id is not None]
        raw_files = (
            self.session.scalars(select(CoreFile).where(CoreFile.id.in_(raw_ids)).with_for_update()).all()
            if raw_ids
            else []
        )
        for file in raw_files:
            if file.content_deleted_at is None:
                self.files.delete_content(file)
        for row in rows:
            row.text_body_enc = None
            row.html_body_enc = None
            row.content_deleted_at = self.now
        self.session.flush()
        return len(rows)

    def file_contents(self) -> int:
        """Step 2. A reply's raw email stays while the reply's newest set is in review (B17, as step 1)."""
        in_review = select(OnboardingInboundEmail.id).where(
            OnboardingInboundEmail.raw_file_id == CoreFile.id, ~_newest_set_not_in_review()
        )
        rows = self.session.scalars(
            select(CoreFile)
            .where(CoreFile.delete_after <= self.now, CoreFile.content_deleted_at.is_(None), ~in_review.exists())
            .order_by(CoreFile.id)
            .limit(BATCH)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        for file in rows:
            self.files.delete_content(file)
        self.session.flush()
        return len(rows)

    def raw_payloads(self) -> int:
        """Step 3."""
        rows = self.session.scalars(
            select(OnboardingAnswerSet)
            .where(
                OnboardingAnswerSet.raw_payload_delete_after <= self.now,
                OnboardingAnswerSet.raw_payload_enc.is_not(None),
                OnboardingAnswerSet.status != "needs_review",
            )
            .order_by(OnboardingAnswerSet.id)
            .limit(BATCH)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        for row in rows:
            row.raw_payload_enc = None
            row.raw_payload_deleted_at = self.now
        self.session.flush()
        return len(rows)

    def zoho_payloads(self) -> int:
        """Step 3a (B73)."""
        rows = self.session.scalars(
            select(OnboardingZohoSubmission)
            .where(
                OnboardingZohoSubmission.payload_delete_after <= self.now,
                OnboardingZohoSubmission.payload_enc.is_not(None),
            )
            .order_by(OnboardingZohoSubmission.id)
            .limit(BATCH)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        for row in rows:
            row.payload_enc = None
            row.enc_key_id = None
            row.payload_deleted_at = self.now
        self.session.flush()
        return len(rows)

    def ip_addresses(self) -> int:
        """Step 4."""
        ids = self.session.scalars(
            select(CoreChangeSetIp.change_set_id)
            .where(CoreChangeSetIp.delete_after <= self.now)
            .order_by(CoreChangeSetIp.change_set_id)
            .limit(BATCH)
        ).all()
        if ids:
            self.session.execute(delete(CoreChangeSetIp).where(CoreChangeSetIp.change_set_id.in_(ids)))
        return len(ids)

    def job_runs(self) -> int:
        """Step 5."""
        ids = self.session.scalars(
            select(CoreJobRun.id)
            .where(and_(CoreJobRun.created_at < self.now - JOB_RUN_RETENTION))
            .order_by(CoreJobRun.id)
            .limit(BATCH)
        ).all()
        if ids:
            self.session.execute(delete(CoreJobRun).where(CoreJobRun.id.in_(ids)))
        return len(ids)


def file_service(session: Session, settings: Settings) -> FileService:
    """The job's ``FileService`` on its own session, from the app settings (as the API's ``get_file_service``)."""
    prefix = settings.s3_prefix if settings.storage_backend == "s3" else ""
    return FileService(session, get_blob_store(settings), crypto.get_crypto(), settings.storage_backend, prefix)


def run(ctx: JobContext, *, settings: Settings) -> None:
    """The retention cleanup job (§23.8); ``settings`` = the app settings (storage keys)."""
    Retention(ctx, file_service(ctx.session, settings), clock.utcnow()).run()

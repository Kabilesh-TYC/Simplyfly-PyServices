"""Group 18 — Jobs (PRD API §22): confirmed superadmins only (capability ``jobs.run``). Job runs are operational
data: queueing a manual run writes no history (``requested_by`` on the run row records who)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require_superadmin
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound
from pyservices.core.http import ApiRoute, Page
from pyservices.core.jobs import JOBS, queue_manual_run
from pyservices.core.models.core import CoreJobRun
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import Limit, Page_, PathId, Users, comma_list
from pyservices.modules.onboarding.schemas.jobs import JobItem, JobList, JobQueued, JobRun, JobRunRequest
from pyservices.modules.onboarding.services.airports import UserRefs
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

MODULE = "onboarding"
RUN_STATUSES = ("queued", "running", "succeeded", "failed", "skipped")

Superadmin = Annotated[AuthUser, Depends(require_superadmin())]


def job_run_view(run: CoreJobRun, users: UserRefs) -> JobRun:
    return JobRun(
        id=run.id,
        job=run.job,
        run_trigger=run.run_trigger,
        requested_by=users(run.requested_by),
        status=run.status,
        requested_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        summary=run.summary,
        error=run.error,
    )


def _newest(session: Session, *conditions: object) -> CoreJobRun | None:
    return session.scalar(
        select(CoreJobRun)
        .where(CoreJobRun.module == MODULE, *conditions)
        .order_by(CoreJobRun.created_at.desc(), CoreJobRun.id.desc())
        .limit(1)
    )


@router.get("/jobs", response_model=JobList)
def list_jobs(session: DbSession, user: Superadmin, users: Users) -> JobList:
    """The seven jobs (``core.jobs.JOBS``): the newest run that is not waiting, the next scheduled run (null for a job
    not in the worker's registry, B30) and the queued manual run."""
    from pyservices import worker

    starts = worker.last_scheduled_starts(session)
    registered = worker.REGISTERED_JOBS
    now, timezone = clock.utcnow(), load_settings(session)["mailing.timezone"]
    items = []
    for job in JOBS:
        last = _newest(session, CoreJobRun.job == job, CoreJobRun.status != "queued")
        queued = _newest(
            session, CoreJobRun.job == job, CoreJobRun.run_trigger == "manual", CoreJobRun.status == "queued"
        )
        items.append(
            JobItem(
                job=job,
                last_run=None if last is None else job_run_view(last, users),
                next_scheduled_at=worker.next_scheduled_at(
                    job, starts.get(job), job in registered, now=now, timezone=timezone
                ),
                queued_manual_run=None if queued is None else job_run_view(queued, users),
            )
        )
    return JobList(items=items)


@router.get("/jobs/runs", response_model=Page[JobRun])
def list_runs(
    session: DbSession,
    user: Superadmin,
    users: Users,
    job: str | None = None,
    status: str | None = None,
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[JobRun]:
    """Newest first (tie-breaker ``id``); ``job`` and ``status`` are comma lists."""
    conditions = [CoreJobRun.module == MODULE]
    jobs = comma_list("job", job, JOBS)
    statuses = comma_list("status", status, RUN_STATUSES)
    if jobs:
        conditions.append(CoreJobRun.job.in_(jobs))
    if statuses:
        conditions.append(CoreJobRun.status.in_(statuses))
    total = session.scalar(select(func.count()).select_from(CoreJobRun).where(*conditions))
    runs = session.scalars(
        select(CoreJobRun)
        .where(*conditions)
        .order_by(CoreJobRun.created_at.desc(), CoreJobRun.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    return Page[JobRun].of([job_run_view(run, users) for run in runs], total=total, page=page, limit=limit)


@router.get("/jobs/runs/{run_id}", response_model=JobRun)
def get_run(run_id: PathId, session: DbSession, user: Superadmin, users: Users) -> JobRun:
    run = session.get(CoreJobRun, str(run_id))
    if run is None or run.module != MODULE:
        raise NotFound("job run not found")
    return job_run_view(run, users)


@router.post("/jobs/{job}/run", response_model=JobQueued, status_code=202)
def run_now(
    job: str, request: Request, session: DbSession, user: Superadmin, body: JobRunRequest | None = None
) -> JobQueued:
    """Queues a manual run (``queue_manual_run``, DB §10.12) for any of the seven jobs; unknown job → 404."""
    if job not in JOBS:
        raise NotFound("job not found")
    run, created = queue_manual_run(session, MODULE, job, request.state.actor.user_id)
    return JobQueued(run_id=run.id, created=created)

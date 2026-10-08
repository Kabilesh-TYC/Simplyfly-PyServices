"""Models of the jobs endpoints (PRD API §4.8 ``JobRun``, §22)."""

from typing import Any, Literal

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, UserRef


class JobRun(CamelModel):
    id: str
    job: str
    run_trigger: Literal["schedule", "manual"]
    requested_by: UserRef | None
    status: str
    requested_at: DateTimeZ  # = core_job_runs.created_at
    started_at: DateTimeZ | None
    finished_at: DateTimeZ | None
    summary: dict[str, Any] | None
    error: str | None


class JobItem(CamelModel):
    job: str
    last_run: JobRun | None
    next_scheduled_at: DateTimeZ | None
    queued_manual_run: JobRun | None


class JobList(CamelModel):
    items: list[JobItem]


class JobRunRequest(RequestModel):
    """``POST /jobs/{job}/run`` takes no body; an empty ``{}`` is accepted, any key → 422 (§22)."""


class JobQueued(CamelModel):
    run_id: str
    created: bool

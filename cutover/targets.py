from dataclasses import dataclass

from artwork.revisions import FrozenRevision
from shop.jobs import Job
from workshop_core import Problem, request_json


@dataclass(frozen=True)
class TargetBinding:
    job_id: int
    sheet_id: str
    target: FrozenRevision

    @property
    def target_revision_id(self):
        return self.target.revision_id


def resolve_target(workshop_url, station_url, job_id, revision_id):
    job = Job.from_wire(request_json(workshop_url, 'GET', '/internal/job', query={'job_id': job_id}))
    target = FrozenRevision.from_wire(request_json(workshop_url, 'GET', '/revision',
                                                  query={'revision_id': revision_id}))
    if job.job_id != job_id or target.revision_id != revision_id:
        raise Problem(409, 'target_binding_conflict')
    query = {'job_id': job_id}
    try:
        view = request_json(station_url, 'GET', '/view', query=query)
    except Problem as exc:
        if exc.code != 'unknown_session':
            raise
        request_json(workshop_url, 'POST', '/internal/mount', data=query)
        view = request_json(station_url, 'GET', '/view', query=query)
    if (view['job_id'], view['sheet_id']) != (job.job_id, job.sheet_id):
        raise Problem(409, 'wrong_sheet')
    if view['next_step'] is None:
        raise Problem(409, 'job_complete')
    return TargetBinding(job_id, job.sheet_id, target)

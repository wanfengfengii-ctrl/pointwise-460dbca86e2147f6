from artwork.proof import layers_wire
from delivery.inspection import inspect_card
from delivery.provenance import collect_sources
from plotter.surface import Mark
from workshop_core import Problem, pending


def seal_card(db, cards, revisions, job, gated_view, cover=None):
    existing = cards.get_by_job(job.job_id)
    if existing is not None:
        return existing.wire()

    take_receipt = None
    if cover is not None:
        if cover.seal_blocked(job):
            return pending()
        take_receipt = cover.recovered_take(job)

    view = gated_view(job)
    if view is None:
        return {'status': 'pending'}
    with db.transaction() as connection:
        revision = revisions.get(connection, view['revision_id'])
    marks = tuple(Mark.from_wire(entry) for entry in view['marks'])
    inspection = inspect_card(revision, marks)
    if not inspection.complete or view['next_step'] is not None:
        raise Problem(409, 'incomplete_card')
    source_entries = collect_sources(marks)
    card = cards.put_once(job, revision, layers_wire(inspection.layers), source_entries,
                          take_receipt)
    if cover is not None:
        cover.client.seal(job.job_id)
    return card.wire()

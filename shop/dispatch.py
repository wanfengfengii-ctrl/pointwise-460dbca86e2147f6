from dataclasses import dataclass

from shop.progress import read_progress
from workshop_core import signed


@dataclass(frozen=True)
class DispatchResult:
    status: str
    progress: str | None = None
    ticket: dict | None = None

    def wire(self):
        result = {'status': self.status}
        if self.ticket is not None:
            result.update(progress=self.progress, ticket=self.ticket)
        return result


def next_step(db, tickets, key, job, view):
    if view is None:
        return DispatchResult('pending')
    with db.transaction(write=True) as connection:
        progress = read_progress(connection, tickets, job, view)
        if progress.step is None:
            return DispatchResult('complete')
        ticket = progress.ticket
        if ticket is None:
            ticket = tickets.get_or_issue(connection, job, progress.generation,
                                          progress.revision_id, progress.step)
        return DispatchResult('issued', progress.state, signed(key, 'draw-ticket', ticket.wire()))

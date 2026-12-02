from dataclasses import dataclass

from artwork.proof import Step
from shop.tickets import StepTicket


@dataclass(frozen=True)
class Progress:
    state: str
    generation: int
    revision_id: int
    step: Step | None
    ticket: StepTicket | None


def read_progress(connection, tickets, job, view):
    generation = view['generation']
    revision_id = view['revision_id']
    raw_step = view['next_step']
    if raw_step is None:
        return Progress('complete', generation, revision_id, None, None)
    step = Step.from_wire(raw_step)
    ticket = tickets.for_step(connection, job, generation, step.position)
    state = 'awaiting_receipt' if ticket is not None else 'ready'
    return Progress(state, generation, revision_id, step, ticket)

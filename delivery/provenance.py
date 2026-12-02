from dataclasses import dataclass

from artwork.proof import Step


@dataclass(frozen=True)
class SourceEntry:
    sequence: int
    revision_id: int
    ticket_id: int
    receipt_id: str
    step: Step

    def wire(self):
        return {
            'sequence': self.sequence,
            'revision_id': self.revision_id,
            'ticket_id': self.ticket_id,
            'receipt_id': self.receipt_id,
            **self.step.wire(),
        }


def collect_sources(marks):
    return tuple(SourceEntry(mark.sequence, mark.revision_id, mark.ticket_id, mark.receipt_id, mark.step)
                 for mark in marks)

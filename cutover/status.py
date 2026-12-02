from dataclasses import asdict, dataclass
import json

from workshop_core import json_text


@dataclass(frozen=True)
class ChangeDecision:
    change_id: str
    job_id: int
    sheet_id: str
    target_revision_id: int
    status: str
    reason: str | None = None

    def wire(self):
        return asdict(self)

    @classmethod
    def from_candidate(cls, request, candidate):
        if not isinstance(candidate, dict):
            return None
        pending = pending_decision(request)
        identity = (pending.change_id, pending.job_id, pending.sheet_id, pending.target_revision_id)
        observed = tuple(candidate.get(field) for field in ('change_id', 'job_id', 'sheet_id', 'target_revision_id'))
        if any(type(got) is not type(want) or got != want for got, want in zip(observed, identity)):
            return None
        status = candidate.get('status')
        reason = candidate.get('reason')
        if status == 'accepted' and reason is None:
            return cls(*identity, status)
        if status == 'rejected' and reason in ('incompatible_surface', 'job_complete'):
            return cls(*identity, status, reason)
        return None


class DecisionStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS decisions (
            change_id TEXT PRIMARY KEY REFERENCES change_requests(change_id),
            status TEXT NOT NULL CHECK(status IN ('accepted', 'rejected')),
            document TEXT NOT NULL
        );
    '''

    def __init__(self, db):
        self.db = db

    def get(self, change_id, connection=None):
        if connection is None:
            with self.db.transaction() as read:
                return self.get(change_id, read)
        row = connection.execute('SELECT document FROM decisions WHERE change_id = ?', (change_id,)).fetchone()
        return None if row is None else ChangeDecision(**json.loads(row['document']))

    def remember(self, decision):
        with self.db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO decisions(change_id, status, document) VALUES (?, ?, ?)
                ON CONFLICT(change_id) DO NOTHING
            ''', (decision.change_id, decision.status, json_text(decision.wire())))
            return self.get(decision.change_id, connection)


def pending_decision(request):
    binding = request.binding
    return ChangeDecision(request.change_id, binding.job_id, binding.sheet_id,
                          binding.target_revision_id, 'pending')


def resolve_status(store, request, candidate=None):
    original = store.get(request.change_id)
    if original is not None:
        return original
    decision = ChangeDecision.from_candidate(request, candidate)
    if decision is not None:
        return store.remember(decision)
    return pending_decision(request)

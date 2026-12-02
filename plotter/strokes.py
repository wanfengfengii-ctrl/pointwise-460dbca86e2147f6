from workshop_core import Problem


def accept_draw(connection, sessions, surface, receipts, session, ticket):
    if (ticket.job_id, ticket.sheet_id) != (session.job_id, session.sheet_id):
        raise Problem(409, 'wrong_sheet')
    original = receipts.lookup(connection, session, ticket.ticket_id)
    if original is not None:
        if original.mark.revision_id != ticket.revision_id or original.mark.step != ticket.step:
            raise Problem(409, 'ticket_identity_conflict')
        return original
    if (ticket.generation != session.generation or ticket.revision_id != session.revision_id
            or ticket.step != session.next_step):
        raise Problem(409, 'stale_step')
    mark = surface.append(connection, session, ticket)
    receipt = receipts.remember(connection, session, mark)
    sessions.advance(connection, session)
    return receipt

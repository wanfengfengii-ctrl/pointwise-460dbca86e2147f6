from workshop_core import Problem


def read_card(cards, number):
    result = cards.get_by_number(number)
    if result is None:
        raise Problem(404, 'unknown_card')
    return result

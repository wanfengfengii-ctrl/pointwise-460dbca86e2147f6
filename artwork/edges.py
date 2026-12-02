from dataclasses import dataclass

from workshop_core import Problem


@dataclass(frozen=True, order=True)
class Edge:
    start: tuple[int, int]
    end: tuple[int, int]

    def wire(self):
        return [list(self.start), list(self.end)]


def grid_point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise Problem(400, 'invalid_edge')
    if any(type(coordinate) is not int for coordinate in value):
        raise Problem(400, 'invalid_edge')
    return tuple(value)


def canonical_edge(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise Problem(400, 'invalid_edge')
    first, second = map(grid_point, value)
    distance = abs(first[0] - second[0]) + abs(first[1] - second[1])
    if distance != 1:
        raise Problem(400, 'invalid_edge')
    start, end = sorted((first, second))
    return Edge(start, end)

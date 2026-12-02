from dataclasses import dataclass

from artwork.edges import Edge
from artwork.proof import layers_by_edge
from plotter.surface import project_surface


@dataclass(frozen=True)
class InspectionResult:
    complete: bool
    layers: dict[Edge, list[str]]
    unmatched_edges: tuple[Edge, ...]


def inspect_card(revision, marks):
    desired = layers_by_edge(revision.steps)
    actual = project_surface(marks)
    unmatched = tuple(edge for edge in sorted(desired.keys() | actual.keys())
                      if actual.get(edge) != desired.get(edge))
    return InspectionResult(not unmatched, actual, unmatched)

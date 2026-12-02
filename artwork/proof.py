from dataclasses import dataclass

from artwork.edges import Edge, canonical_edge
from artwork.palette import require_color
from workshop_core import Problem


@dataclass(frozen=True)
class Step:
    position: int
    edge: Edge
    color: str

    def wire(self):
        return {'position': self.position, 'edge': self.edge.wire(), 'color': self.color}

    @classmethod
    def from_wire(cls, document):
        if not isinstance(document, dict):
            raise Problem(400, 'invalid_step')
        position = document.get('position')
        if type(position) is not int or position < 0:
            raise Problem(400, 'invalid_position')
        return step_at(position, document)


def step_at(position, raw):
    if not isinstance(raw, dict):
        raise Problem(400, 'invalid_step')
    return Step(position, canonical_edge(raw.get('edge')), require_color(raw.get('color')))


@dataclass(frozen=True)
class Proof:
    steps: tuple[Step, ...]
    layers: dict[Edge, list[str]]

    def wire(self):
        return {
            'empty': not self.steps,
            'steps': [step.wire() for step in self.steps],
            'layers': layers_wire(self.layers),
        }


def layers_by_edge(steps):
    layers = {}
    for step in steps:
        layers.setdefault(step.edge, []).append(step.color)
    return layers


def layers_wire(layers):
    return [{'edge': edge.wire(), 'colors': colors} for edge, colors in sorted(layers.items())]


def make_proof(raw_steps):
    if not isinstance(raw_steps, list):
        raise Problem(400, 'invalid_steps')
    steps = tuple(step_at(position, raw) for position, raw in enumerate(raw_steps))
    return Proof(steps, layers_by_edge(steps))

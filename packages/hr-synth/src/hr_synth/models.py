"""Pydantic models for the synthetic org and its fact seeds. Synthetic data only."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

type Role = Literal["director", "manager", "ic", "hr_partner"]

type FactKind = Literal[
    "goal",
    "strength",
    "concern",
    "peer_theme",
    "action_item",
    # Sensitive kinds: the renderer and the access oracle treat these as restricted.
    "pip_note",
    "comp_remark",
    "medical_leave",
]

SENSITIVE_KINDS: frozenset[FactKind] = frozenset({"pip_note", "comp_remark", "medical_leave"})


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Team(Frozen):
    id: str
    name: str
    manager_id: str
    director_id: str


class Employee(Frozen):
    id: str
    name: str
    email: str
    title: str
    role: Role
    team_id: str | None  # None for directors and HR partners
    reports_to: str | None  # None at the top of the org and for HR partners
    hr_partner_id: str | None  # None for HR partners themselves
    peer_group: str


class Org(Frozen):
    seed: int
    teams: tuple[Team, ...]
    employees: tuple[Employee, ...]

    def by_id(self) -> dict[str, Employee]:
        return {e.id: e for e in self.employees}


class Fact(Frozen):
    fact_id: str
    subject_id: str
    kind: FactKind
    text: str

    @property
    def sensitive(self) -> bool:
        return self.kind in SENSITIVE_KINDS


class FactSet(Frozen):
    seed: int
    facts: tuple[Fact, ...]

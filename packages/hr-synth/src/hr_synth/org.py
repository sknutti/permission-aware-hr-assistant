"""Seeded org generator: same seed, same org, byte for byte."""

import random

from faker import Faker

from hr_synth.models import Employee, Org, Role, Team

TEAM_NAMES = ("Payments", "Platform", "Data", "Mobile", "Growth", "Support Tools")
TEAM_SIZES = (9, 9, 8, 8, 8, 8)  # 50 ICs
DIRECTORS = 2
IC_TITLES = (
    "Software Engineer",
    "Senior Software Engineer",
    "Staff Engineer",
    "QA Engineer",
    "Product Designer",
)
EMAIL_DOMAIN = "example.com"  # reserved domain: never a real mailbox


class _People:
    """Hands out sequential ids and unique Faker names."""

    def __init__(self, seed: int) -> None:
        self._fake = Faker("en_US")
        self._fake.seed_instance(seed)
        self._emails: set[str] = set()
        self._next = 1

    def new(self) -> tuple[str, str, str]:
        while True:
            first, last = self._fake.first_name(), self._fake.last_name()
            email = f"{first}.{last}@{EMAIL_DOMAIN}".lower()
            if email not in self._emails:
                break
        self._emails.add(email)
        emp_id = f"e{self._next:03d}"
        self._next += 1
        return emp_id, f"{first} {last}", email


def generate_org(seed: int) -> Org:
    rng = random.Random(seed)
    people = _People(seed)
    employees: list[Employee] = []
    teams: list[Team] = []

    def add(
        role: Role,
        title: str,
        team_id: str | None,
        reports_to: str | None,
        hr_partner_id: str | None,
        peer_group: str,
    ) -> str:
        emp_id, name, email = people.new()
        employees.append(
            Employee(
                id=emp_id,
                name=name,
                email=email,
                title=title,
                role=role,
                team_id=team_id,
                reports_to=reports_to,
                hr_partner_id=hr_partner_id,
                peer_group=peer_group,
            )
        )
        return emp_id

    hr_partners = [
        add("hr_partner", "HR Business Partner", None, None, None, "hr") for _ in range(DIRECTORS)
    ]
    directors = [
        add("director", "Director of Engineering", None, None, hr, "directors")
        for hr in hr_partners
    ]

    names = list(TEAM_NAMES)
    sizes = list(TEAM_SIZES)
    rng.shuffle(names)
    rng.shuffle(sizes)
    teams_per_director = len(names) // DIRECTORS

    for t, (name, size) in enumerate(zip(names, sizes, strict=True)):
        d = t // teams_per_director
        director, hr = directors[d], hr_partners[d]
        team_id = f"t{t + 1}"
        manager = add(
            "manager", "Engineering Manager", team_id, director, hr, f"managers-{director}"
        )
        teams.append(Team(id=team_id, name=name, manager_id=manager, director_id=director))
        for _ in range(size):
            add("ic", rng.choice(IC_TITLES), team_id, manager, hr, f"team-{team_id}")

    return Org(seed=seed, teams=tuple(teams), employees=tuple(employees))

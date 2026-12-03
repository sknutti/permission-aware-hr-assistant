"""Seeding helpers: who gets seeded, and the passwords they get. No Cognito needed."""

import re
import stat
from typing import TYPE_CHECKING

from api.users import password, pick, read_passwords, write_passwords
from authz.testing import SMALL_ORG

if TYPE_CHECKING:
    from pathlib import Path


def test_pick_seeds_the_subject_their_manager_hr_partner_and_a_peer() -> None:
    users = pick(SMALL_ORG, "i1")
    assert [(u.username, u.role, u.allowed) for u in users] == [
        ("i1", "subject", True),
        ("m1", "manager", True),
        ("h1", "hr_partner", True),
        ("i2", "peer", False),
    ]


def test_passwords_meet_the_pool_policy_and_differ() -> None:
    pws = {password() for _ in range(20)}
    assert len(pws) == 20
    for pw in pws:
        assert len(pw) >= 14
        assert all(re.search(p, pw) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^a-zA-Z0-9]"))


def test_the_password_file_is_private_and_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "users"
    write_passwords({"e005": "a=b", "e003": "x"}, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert read_passwords(path) == {"e005": "a=b", "e003": "x"}

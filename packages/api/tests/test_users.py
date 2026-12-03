"""Seeding helpers: who gets seeded, and the passwords they get. No Cognito needed."""

import re
import stat
from typing import TYPE_CHECKING

from api.users import password, pick, read_passwords, seed_cast, walkthrough_cast, write_passwords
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


def test_the_walkthrough_cast_adds_a_skip_level_and_another_teams_manager() -> None:
    users = walkthrough_cast(SMALL_ORG, "i1")
    assert [(u.username, u.role, u.allowed) for u in users] == [
        ("i1", "subject", True),
        ("m1", "manager", True),
        ("d1", "director", True),
        ("h1", "hr_partner", True),
        ("i2", "peer", False),
        ("m2", "other_manager", False),
    ]


def test_seeding_both_casts_names_each_user_once() -> None:
    users = seed_cast(SMALL_ORG, smoke_subject="i1", walkthrough_subject="i2")
    names = [u.username for u in users]
    assert len(names) == len(set(names))
    assert set(names) == {"i1", "m1", "h1", "i2", "d1", "m2"}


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

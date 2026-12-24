import numpy as np

from aces_face.matching import ASK, SURE, UNKNOWN, angle, match_photo


def v(*numbers):
    a = np.array(numbers, float)
    return a / np.linalg.norm(a)


RAHUL, AMAN = v(1, 0, 0), v(0, 1, 0)
MEMBERS = {"Rahul": [RAHUL], "Aman": [AMAN]}


def test_clear_match_is_sure():
    m = match_photo([v(1, 0.1, 0)], MEMBERS)[0]
    assert (m.name, m.status) == ("Rahul", SURE)


def test_stranger_is_unknown():
    m = match_photo([v(0, 0, 1)], MEMBERS)[0]
    assert (m.name, m.status) == (None, UNKNOWN)


def test_two_close_members_are_asked():
    assert match_photo([v(1, 0.98, 0)], MEMBERS)[0].status == ASK


def test_weak_match_is_asked():
    assert match_photo([v(0.35, 0, 0.94)], MEMBERS)[0].status == ASK


def test_member_is_used_once_per_photo():
    matches = match_photo([v(1, 0.05, 0), v(1, 0, 0.6)], MEMBERS)
    assert [m.name for m in matches] == ["Rahul", None]


def test_side_selfie_helps():
    side = v(0, 0, 1)
    face = v(0.1, 0, 1)
    assert match_photo([face], MEMBERS)[0].name is None
    assert match_photo([face], {**MEMBERS, "Rahul": [RAHUL, side]})[0].status == SURE


def test_empty_inputs():
    assert match_photo([], MEMBERS) == []
    assert match_photo([RAHUL], {})[0].status == UNKNOWN


def test_angle_works_when_head_is_tilted():
    points = np.array([[-30, 0], [30, 0], [0, 35], [-22, 65], [22, 65]], float)
    turned = points.copy()
    turned[2, 0] = 32
    r = np.array([[0.8, -0.6], [0.6, 0.8]])
    assert angle(points @ r) == "front"
    assert angle(turned @ r) == "side"

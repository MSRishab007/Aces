"""Decides which group member each face in one photo belongs to."""
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment

SURE, ASK, UNKNOWN = "sure", "ask", "unknown"


@dataclass
class Limits:
    accept: float = 0.45  # at or above this, the name can be added without asking
    ask: float = 0.30  # from here up to `accept`, ask "Is this Rahul?"
    gap: float = 0.06  # how far ahead of the next possible member a sure match must be


@dataclass
class Match:
    name: str | None
    score: float
    status: str


def member_scores(vectors, members):
    """Rows are faces, columns are members. Uses each member's best-matching selfie."""
    table = np.zeros((len(vectors), len(members)))
    for column, selfies in enumerate(members.values()):
        for row, vector in enumerate(vectors):
            table[row, column] = max(float(np.dot(vector, s)) for s in selfies)
    return table


def match_photo(vectors, members, limits=None):
    """`members` maps a name to a list of vectors. Each member is used at most once."""
    limits = limits or Limits()
    if not len(vectors) or not members:
        return [Match(None, 0.0, UNKNOWN) for _ in vectors]
    names = list(members)
    table = member_scores(vectors, members)
    # One spare column per face, so a face can stay unmatched instead of taking a poor match.
    spare = np.full((len(vectors), len(vectors)), limits.ask - 1e-6)
    allowed = np.where(table >= limits.ask, table, -10.0)
    rows, columns = linear_sum_assignment(np.hstack([allowed, spare]), maximize=True)
    chosen = {r: c for r, c in zip(rows, columns) if c < len(names)}
    owner = {c: r for r, c in chosen.items()}

    result = []
    for row in range(len(vectors)):
        best = float(table[row].max())
        if row not in chosen:
            result.append(Match(None, best, UNKNOWN))
            continue
        column = chosen[row]
        score = float(table[row, column])
        # A rival only counts if it does not clearly belong to another face in this photo.
        rivals = [
            table[row, c]
            for c in range(len(names))
            if c != column and not (c in owner and table[owner[c], c] >= table[row, c] + limits.gap)
        ]
        clear = score - max(rivals, default=-1.0) >= limits.gap
        status = SURE if score >= limits.accept and clear else ASK
        result.append(Match(names[column], score, status))
    return result


def turn(points):
    """How far the head is turned: 0 is straight ahead, and the sign tells left from right."""
    right_eye, left_eye, nose, right_mouth, left_mouth = np.asarray(points, float)
    eyes = (right_eye + left_eye) / 2
    down = (right_mouth + left_mouth) / 2 - eyes
    length = np.linalg.norm(down)
    if length < 1e-6:
        return 1.0
    across = np.array([-down[1], down[0]]) / length
    return float(np.dot(nose - eyes, across)) / length


def angle(points):
    """Rough guess from the nose position: "front", "half" or "side"."""
    size = abs(turn(points))
    return "front" if size < 0.17 else "half" if size < 0.35 else "side"

"""Uses a made-up dataset and a stand-in model, so nothing is downloaded."""
import io
import re
import zipfile

import numpy as np
from PIL import Image

from aces_face.engine import Face
import cfp
import side_angle

PEOPLE = 20


class CodeEngine:
    """Reads the person and pose from the picture's colour. Side faces only match side selfies."""

    calls = 0

    def faces(self, image):
        CodeEngine.calls += 1
        person, pose = (int(n) // 10 for n in image[image.shape[0] // 2, image.shape[1] // 2, ::-1][:2])
        if pose == 3:
            return []
        vector = np.zeros(PEOPLE * 3, np.float32)
        vector[person + PEOPLE * pose] = 1
        nose = {0: 0, 1: 30, 2: -30}[pose]
        return [Face([0, 0, 9, 9], [[-20, 0], [20, 0], [nose, 30], [-15, 60], [15, 60]], vector)]


def make_zip(path):
    with zipfile.ZipFile(path, "w") as z:
        for person in range(PEOPLE):
            sides = [1, 1, 2, 3 if person == 0 else 2]  # person 0 has one picture with no face
            for kind, poses in (("frontal", [0] * 10), ("profile", sides)):
                for i, pose in enumerate(poses, 1):
                    out = io.BytesIO()
                    Image.new("RGB", (40, 40), (person * 10 + 5, pose * 10 + 5, 0)).save(out, "PNG")
                    z.writestr(f"cfp-dataset/Data/Images/{person + 1:03}/{kind}/{i:02}.png", out.getvalue())
        z.writestr("cfp-dataset/Data/Fiducials/001/frontal/01.txt", "1,2")


def test_scores_and_reuse(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(side_angle, "make_engine", CodeEngine)
    make_zip(tmp_path / "in.zip")
    command = ["--zip", str(tmp_path / "in.zip"), "--data", str(tmp_path / "work"), "--people", "20"]
    cfp.main(command)
    text = capsys.readouterr().out
    rows = [[int(n) for n in re.findall(r"\d+(?!\d|%)", line)] for line in text.splitlines() if re.match(r"(front|side) ", line)]
    # tests, right, asked, missed, wrong, no face
    assert rows == [[180, 180, 0, 0, 0, 0], [40, 0, 0, 39, 0, 1], [180, 180, 0, 0, 0, 0], [40, 39, 0, 0, 0, 1]]
    assert text.count("Strangers given a member's name: 0 of 100") == 2
    calls = CodeEngine.calls
    assert calls == PEOPLE * 14
    cfp.main(command + ["--accept", "0.5"])
    assert CodeEngine.calls == calls  # saved faces were used


def test_selfies_face_both_ways():
    v = np.ones(1)
    faces = {"f": (v, 0), "a": (v, 0.4), "b": (v, 0.5), "c": (v, -0.4)}
    assert cfp.choose_selfies({"front": ["f"], "side": ["a", "b", "c"]}, faces) == ("f", ["a", "c"])

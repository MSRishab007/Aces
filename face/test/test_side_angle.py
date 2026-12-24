"""Runs find, review and score with a stand-in model, so no real faces are needed."""
import json
import re
import threading
import urllib.error
import urllib.request

import numpy as np
from PIL import Image
import pytest

from aces_face.engine import Face
import side_angle

COLOURS = {"Rahul": (255, 0, 0), "Aman": (0, 255, 0), "Guest": (0, 0, 255)}


class ColourEngine:
    """Treats every solid red, green or blue square as a face."""

    def faces(self, image):
        found = []
        for i, colour in enumerate(COLOURS.values()):
            ys, xs = np.where((image[:, :, ::-1] == colour).all(axis=2))
            if len(xs):
                x, y, w, h = map(float, (xs.min(), ys.min(), np.ptp(xs) + 1, np.ptp(ys) + 1))
                points = [[x, y], [x + w, y], [x + w / 2, y + h / 2], [x, y + h], [x + w, y + h]]
                found.append(Face([x, y, w, h], points, np.eye(3, dtype=np.float32)[i]))
        return found


def picture(path, *names):
    im = Image.new("RGB", (400, 200), "white")
    for i, name in enumerate(names):
        im.paste(COLOURS[name], (20 + 120 * i, 40, 100 + 120 * i, 120))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(side_angle, "make_engine", ColourEngine)
    for name in ("Rahul", "Aman"):
        picture(tmp_path / "selfies" / name / "front.png", name)
    picture(tmp_path / "photos" / "दोस्त" / "one.png", "Rahul", "Aman", "Guest")
    picture(tmp_path / "photos" / "two.png", "Aman")
    side_angle.main(["find", "--data", str(tmp_path)])
    return tmp_path


def test_whole_flow(data, capsys):
    server = side_angle.make_server(data, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        shown = json.load(urllib.request.urlopen(base + "/data"))
        assert urllib.request.urlopen(base + "/photo/0").headers["Content-Type"] == "image/jpeg"
        names = {"one": ["Rahul", "Aman", side_angle.GUEST], "two": ["Rahul"]}  # last one is a wrong match
        for photo in shown["photos"]:
            for face, name in zip(photo["faces"], names[photo["photo"].split("/")[-1][:3]]):
                face["name"] = name
            body = {"photo": photo["photo"], "faces": photo["faces"], "missed": 1}
            post(base, body)
        with pytest.raises(urllib.error.HTTPError):
            post(base, body, Origin="http://evil.example")
        again = json.load(urllib.request.urlopen(base + "/data"))
        assert all(f["name"] for p in again["photos"] for f in p["faces"])
    finally:
        server.shutdown()
        server.server_close()
    capsys.readouterr()
    side_angle.main(["score", "--data", str(data)])
    text = capsys.readouterr().out
    row = [line for line in text.splitlines() if line.startswith("all")][-1]
    assert re.findall(r"\d+(?!\d|%)", row) == ["3", "2", "0", "0", "1"]  # faces, right, asked, missed, wrong
    assert "Guests given a member's name: 0 of 1" in text
    assert "never found at all: 2" in text


def post(base, body, **headers):
    headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + "/save", json.dumps(body).encode(), headers)
    urllib.request.urlopen(request)

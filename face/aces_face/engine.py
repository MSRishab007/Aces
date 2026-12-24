"""Finds faces and turns each one into a list of numbers.

Any other model can replace OpenCVEngine if it has the same `faces` method.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import urllib.request

import cv2
import numpy as np

ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        f"{ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        f"{ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}


@dataclass
class Face:
    box: list  # x, y, width, height in pixels
    points: list  # right eye, left eye, nose, right mouth corner, left mouth corner
    vector: np.ndarray  # length 1


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def download_models(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in MODELS.items():
        path = folder / name
        if path.exists() and sha256(path) == expected:
            print(f"Already there: {name}")
            continue
        print(f"Downloading {name} ...")
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(url, part)
        if sha256(part) != expected:
            part.unlink()
            raise SystemExit(f"{name} did not match its checksum, so it was deleted. Try again.")
        part.replace(path)


class OpenCVEngine:
    """YuNet finds the faces; SFace makes the numbers."""

    LONG_SIDE = 1600  # large photos are searched at this size, then cropped from the original

    def __init__(self, folder, min_score=0.7):
        paths = [Path(folder) / name for name in MODELS]
        if not all(p.exists() for p in paths):
            raise SystemExit("The face models are missing. Run the setup step first.")
        self.finder = cv2.FaceDetectorYN.create(str(paths[0]), "", (320, 320), min_score, 0.3, 5000)
        self.reader = cv2.FaceRecognizerSF.create(str(paths[1]), "")

    def faces(self, image):
        """`image` is a BGR array. Returns a list of Face."""
        height, width = image.shape[:2]
        scale = min(1.0, self.LONG_SIDE / max(height, width))
        small = image
        if scale < 1:
            small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        self.finder.setInputSize((small.shape[1], small.shape[0]))
        _, rows = self.finder.detect(small)
        found = []
        for row in rows if rows is not None else []:
            row = row.copy()
            row[:14] /= scale
            crop = self.reader.alignCrop(image, row)
            vector = self.reader.feature(crop).flatten().astype(np.float32)
            vector /= np.linalg.norm(vector) or 1
            found.append(Face(row[:4].tolist(), row[4:14].reshape(5, 2).tolist(), vector))
        return found

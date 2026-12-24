"""Side-angle face matching test.

  setup    make the folders and download the face models
  find     find every face in the photos
  review   open a page where you say who each face really is
  score    compare the app's matches with your answers
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import threading
import webbrowser

import numpy as np
from PIL import Image, ImageOps
import pillow_heif

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from aces_face.engine import OpenCVEngine, download_models  # noqa: E402
from aces_face.matching import ASK, SURE, Limits, angle, match_photo  # noqa: E402

pillow_heif.register_heif_opener()
MODELS = HERE.parent / "models"
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
GUEST, NOT_FACE = "(someone else)", "(not a face)"
ANGLES = ["front", "half", "side"]


def images(folder):
    return sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in IMAGES)


def open_photo(path):
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def bgr(im):
    return np.asarray(im)[:, :, ::-1].copy()


def make_engine():
    return OpenCVEngine(MODELS)


def save_json(path, value):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
    part.replace(path)


def load_json(path, default=None):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if default is None:
        raise SystemExit(f"{path.name} is missing. Run the find step first.")
    return default


# ---------- setup and find ----------


def setup(data):
    for name in ("selfies", "photos", "results"):
        (data / name).mkdir(parents=True, exist_ok=True)
    download_models(MODELS)
    print(f"\nReady. Put your pictures here:\n  {data / 'selfies'}\n  {data / 'photos'}")


def find(data):
    people = [p for p in sorted((data / "selfies").glob("*")) if p.is_dir()]
    photos = images(data / "photos")
    if not people or not photos:
        raise SystemExit("Add selfies (one folder per person) and photos first.")
    engine, vectors, selfies, found = make_engine(), [], [], []

    for person in people:
        for path in images(person):
            faces = engine.faces(bgr(open_photo(path)))
            if not faces:
                print(f"  No face found in the selfie {person.name}/{path.name}. Try another one.")
                continue
            face = max(faces, key=lambda f: f.box[2] * f.box[3])
            selfies.append({"name": person.name, "file": path.name, "vector": len(vectors)})
            vectors.append(face.vector)
        if not any(s["name"] == person.name for s in selfies):
            raise SystemExit(f"{person.name} has no usable selfie.")

    for number, path in enumerate(photos, 1):
        print(f"\r  Photo {number} of {len(photos)}", end="", flush=True)
        try:
            im = open_photo(path)
        except OSError as error:
            print(f"\n  Skipped {path.name}: {error}")
            continue
        faces = []
        for face in engine.faces(bgr(im)):
            faces.append({"box": face.box, "angle": angle(face.points), "vector": len(vectors)})
            vectors.append(face.vector)
        name = path.relative_to(data / "photos").as_posix()
        found.append({"photo": name, "width": im.width, "height": im.height, "faces": faces})

    results = data / "results"
    results.mkdir(exist_ok=True)
    np.savez_compressed(results / "vectors.npz", vectors=np.array(vectors))
    save_json(results / "faces.json", {"selfies": selfies, "photos": found})
    total = sum(len(p["faces"]) for p in found)
    print(f"\nFound {total} faces in {len(found)} photos. Next: review")


# ---------- review ----------


def overlap(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    both = max(w, 0) * max(h, 0)
    return both / (a[2] * a[3] + b[2] * b[3] - both or 1)


def answer_for(box, saved):
    """Finds the saved answer for a face, even if its box moved slightly after a new find."""
    best = max(saved, key=lambda s: overlap(box, s["box"]), default=None)
    return best if best and overlap(box, best["box"]) > 0.5 else None


def make_server(data, port=8765):
    faces = load_json(data / "results" / "faces.json")
    answers_file = data / "results" / "answers.json"
    page = (HERE / "review.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, kind="application/json", code=200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            """Only pages opened from this computer may read or save anything."""
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (
                not origin or origin.removeprefix("http://") in hosts
            )

        def do_GET(self):
            if not self.local():
                return self.reply(b"{}", code=403)
            if self.path == "/":
                return self.reply(page, "text/html; charset=utf-8")
            if self.path == "/data":
                answers = load_json(answers_file, {})
                photos = []
                for photo in faces["photos"]:
                    saved = answers.get(photo["photo"], {})
                    rows = []
                    for face in photo["faces"]:
                        old = answer_for(face["box"], saved.get("faces", []))
                        rows.append(
                            {
                                "box": face["box"],
                                "angle": old["angle"] if old else face["angle"],
                                "name": old["name"] if old else "",
                            }
                        )
                    photos.append({**photo, "faces": rows, "missed": saved.get("missed", 0)})
                names = sorted({s["name"] for s in faces["selfies"]})
                body = {"photos": photos, "names": names + [GUEST, NOT_FACE]}
                return self.reply(json.dumps(body).encode())
            if self.path.startswith("/photo/"):
                try:
                    index = int(self.path[7:])
                    name = faces["photos"][index]["photo"] if index >= 0 else None
                    im = open_photo(data / "photos" / name)
                except (ValueError, IndexError, TypeError, OSError):
                    return self.reply(b"{}", code=404)
                im.thumbnail((1600, 1600))
                out = io.BytesIO()
                im.save(out, "JPEG", quality=88)
                return self.reply(out.getvalue(), "image/jpeg")
            self.reply(b"{}", code=404)

        def do_POST(self):
            if not self.local() or self.headers.get("Content-Type") != "application/json":
                return self.reply(b"{}", code=403)
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with self.server.lock:
                answers = load_json(answers_file, {})
                answers[sent["photo"]] = {"faces": sent["faces"], "missed": sent["missed"]}
                save_json(answers_file, answers)
            self.reply(b"{}")

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.lock = threading.Lock()
    return server


def review(data):
    server = make_server(data)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Open {url} if it doesn't open by itself.\nAnswers save as you go. Press Ctrl+C to stop.")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Next: score")


# ---------- score ----------


def compare(faces, answers, vectors, members, limits):
    """Counts results for each angle, using only faces you have named."""
    count = {a: dict(right=0, asked=0, missed=0, wrong=0, total=0) for a in ANGLES}
    guests = dict(total=0, wrong=0)
    for photo in faces["photos"]:
        saved = answers.get(photo["photo"], {}).get("faces", [])
        found = [vectors[f["vector"]] for f in photo["faces"]]
        for face, match in zip(photo["faces"], match_photo(found, members, limits)):
            truth = answer_for(face["box"], saved)
            if not truth or truth["name"] in ("", NOT_FACE):
                continue
            if truth["name"] == GUEST:
                guests["total"] += 1
                guests["wrong"] += match.status == SURE
                continue
            row = count[truth["angle"]]
            row["total"] += 1
            if match.status == SURE:
                row["right" if match.name == truth["name"] else "wrong"] += 1
            elif match.status == ASK and match.name == truth["name"]:
                row["asked"] += 1
            else:
                row["missed"] += 1
    return count, guests


def score(data, limits):
    faces = load_json(data / "results" / "faces.json")
    answers = load_json(data / "results" / "answers.json", {})
    vectors = np.load(data / "results" / "vectors.npz")["vectors"]
    if not answers:
        raise SystemExit("No answers yet. Run the review step first.")
    everyone = {s["name"] for s in faces["selfies"]}
    every, front = {}, {}
    for s in faces["selfies"]:
        every.setdefault(s["name"], []).append(vectors[s["vector"]])
        if Path(s["file"]).stem.lower().startswith("front"):
            front.setdefault(s["name"], []).append(vectors[s["vector"]])

    lines = [f"Limits: accept {limits.accept}, ask {limits.ask}, gap {limits.gap}"]
    sets = [("All selfies", every)]
    if set(front) == everyone:
        sets.insert(0, ("Front selfie only", front))
    else:
        lines.append("Name one selfie front.jpg for every person to compare front-only with all.")
    for title, members in sets:
        count, guests = compare(faces, answers, vectors, members, limits)
        lines += ["", title, f"{'Angle':8}{'Faces':>7}{'Right':>13}{'Asked':>13}{'Missed':>13}{'Wrong':>13}"]
        whole = {k: sum(count[a][k] for a in ANGLES) for k in count["front"]}
        for name, row in [*count.items(), ("all", whole)]:
            total = row["total"]
            cells = "".join(
                f"{row[k]:>6} ({row[k] / total if total else 0:>4.0%})" for k in ("right", "asked", "missed", "wrong")
            )
            lines.append(f"{name:8}{total:>7}{cells}")
        lines.append(f"Guests given a member's name: {guests['wrong']} of {guests['total']}")
    lines += ["", f"Members' faces never found at all: {sum(a.get('missed', 0) for a in answers.values())}"]
    lines.append("Those are not part of the tables above.")
    text = "\n".join(lines)
    (data / "results" / "score.txt").write_text(text + "\n", encoding="utf-8")
    print(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["setup", "find", "review", "score"])
    parser.add_argument("--data", type=Path, default=HERE / "data", help="folder with your pictures")
    parser.add_argument("--accept", type=float, default=Limits.accept)
    parser.add_argument("--ask", type=float, default=Limits.ask)
    parser.add_argument("--gap", type=float, default=Limits.gap)
    args = parser.parse_args(argv)
    if args.ask > args.accept:
        parser.error("--ask cannot be higher than --accept")
    if args.step == "score":
        score(args.data, Limits(args.accept, args.ask, args.gap))
    else:
        {"setup": setup, "find": find, "review": review}[args.step](args.data)


if __name__ == "__main__":
    main()

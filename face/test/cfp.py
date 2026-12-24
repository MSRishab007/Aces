"""Tests front and side matching with CFP, a research dataset of internet photos.

It makes pretend friend groups. Each member gets one front selfie and up to two
side selfies, and every other picture of that person is used for testing.
"""
import argparse
import io
from pathlib import Path, PurePosixPath
import random
import urllib.request
import zipfile

import numpy as np
from PIL import Image

import side_angle
from aces_face.matching import ASK, SURE, Limits, match_photo, turn

URL = "http://www.cfpw.io/cfp-dataset.zip"
KINDS = {"frontal": "front", "profile": "side"}
SEED = 7


def download(path):
    part = path.with_suffix(".part")
    request = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=60) as source, open(part, "wb") as out:
            done = 0
            while block := source.read(1 << 20):
                out.write(block)
                done += len(block)
                print(f"\r  Downloaded {done / 1e6:.0f} MB", end="", flush=True)
        print()
        if not zipfile.is_zipfile(part):
            raise OSError("the site did not send a zip file")
    except OSError as error:
        part.unlink(missing_ok=True)
        raise SystemExit(
            f"\nThe download failed: {error}\n"
            "Get cfp-dataset.zip from http://www.cfpw.io/ in your browser, then run this again with\n"
            '  --zip "path to cfp-dataset.zip"'
        )
    part.replace(path)


def list_pictures(archive):
    """Returns {person: {"front": [names], "side": [names]}} from .../Images/001/frontal/01.jpg"""
    people = {}
    for name in sorted(archive.namelist()):
        parts = PurePosixPath(name).parts
        if len(parts) < 4 or "__MACOSX" in parts or parts[-1].startswith("."):
            continue
        if parts[-4] == "Images" and parts[-2] in KINDS and parts[-1].lower().endswith((".jpg", ".jpeg", ".png")):
            people.setdefault(parts[-3], {"front": [], "side": []})[KINDS[parts[-2]]].append(name)
    return people


def read_faces(archive, names, cache_file):
    """Returns {picture name: (numbers, turn)}, or None where no face was found."""
    known = {}
    if cache_file.exists():
        with np.load(cache_file) as old:
            known = {n: (v, t) if ok else None for n, v, t, ok in zip(old["names"].tolist(), old["vectors"], old["turns"], old["found"])}
    todo = [n for n in names if n not in known]
    if todo:
        engine = side_angle.make_engine()
        try:
            for number, name in enumerate(todo, 1):
                print(f"\r  Picture {number} of {len(todo)}", end="", flush=True)
                with Image.open(io.BytesIO(archive.read(name))) as im:
                    image = np.asarray(im.convert("RGB"))[:, :, ::-1]
                # CFP pictures are cropped tightly, so add a plain border around the head.
                edge = max(image.shape[:2]) // 4
                image = np.pad(image, ((edge, edge), (edge, edge), (0, 0)), constant_values=127)
                faces = engine.faces(np.ascontiguousarray(image))
                face = max(faces, key=lambda f: f.box[2] * f.box[3], default=None)
                known[name] = (face.vector, turn(face.points)) if face else None
        finally:  # keep finished work, even after Ctrl+C
            save_faces(cache_file, known)
            print()
    return known


def save_faces(cache_file, known):
    size = next((len(v[0]) for v in known.values() if v), 1)
    np.savez_compressed(
        cache_file,
        names=np.array(list(known)),
        vectors=np.array([v[0] if v else np.zeros(size, np.float32) for v in known.values()]),
        turns=np.array([v[1] if v else 0.0 for v in known.values()]),
        found=np.array([v is not None for v in known.values()]),
    )


def choose_selfies(pictures, faces):
    """One front picture, and one side picture facing each way where possible."""
    front = next((n for n in pictures["front"] if faces[n]), None)
    sides = [n for n in pictures["side"] if faces[n]]
    if not front:
        return None, []
    one = sides[0] if sides else None
    other = next((n for n in sides[1:] if faces[n][1] * faces[one][1] < 0), None)
    return front, [n for n in (one, other) if n]


def run(people, faces, limits, group_size=10):
    """Scores the same test pictures twice: with front selfies only, then with all selfies."""
    order = sorted(people)
    random.Random(SEED).shuffle(order)
    empty = lambda: dict(total=0, noface=0, right=0, asked=0, missed=0, wrong=0)  # noqa: E731
    tables = {t: {"front": empty(), "side": empty()} for t in ("Front selfie only", "All selfies")}
    guests = {t: [0, 0] for t in tables}
    skipped = 0
    for start in range(0, len(order), group_size):
        group, front_only, every, tests = order[start : start + group_size], {}, {}, []
        for person in group:
            front, sides = choose_selfies(people[person], faces)
            if not front:
                skipped += 1
                continue
            front_only[person] = [faces[front][0]]
            every[person] = [faces[n][0] for n in (front, *sides)]
            used = {front, *sides}
            tests += [(person, k, n) for k in ("front", "side") for n in people[person][k] if n not in used]
        outsiders = [n for p in order if p not in group for k in ("front", "side") for n in people[p][k] if faces[n]]
        outsiders = random.Random(SEED + start).sample(outsiders, min(50, len(outsiders)))
        for title, members in (("Front selfie only", front_only), ("All selfies", every)):
            if not members:
                continue
            for person, kind, name in tests:
                row = tables[title][kind]
                row["total"] += 1
                if not faces[name]:
                    row["noface"] += 1
                    continue
                match = match_photo([faces[name][0]], members, limits)[0]
                if match.status == SURE:
                    row["right" if match.name == person else "wrong"] += 1
                elif match.status == ASK and match.name == person:
                    row["asked"] += 1
                else:
                    row["missed"] += 1
            for name in outsiders:
                guests[title][0] += 1
                guests[title][1] += match_photo([faces[name][0]], members, limits)[0].status == SURE
    return tables, guests, skipped


def report(tables, guests, skipped, people, limits):
    keys = [("right", "Right"), ("asked", "Asked"), ("missed", "Missed"), ("wrong", "Wrong"), ("noface", "No face")]
    lines = [f"CFP, {people} people in groups of 10", f"Limits: accept {limits.accept}, ask {limits.ask}, gap {limits.gap}"]
    for title, table in tables.items():
        lines += ["", title, f"{'Angle':7}{'Tests':>7}" + "".join(f"{label:>14}" for _, label in keys)]
        for kind, row in table.items():
            total = row["total"]
            cells = "".join(f"{row[k]:>7} ({row[k] / total if total else 0:>4.0%})" for k, _ in keys)
            lines.append(f"{kind:7}{total:>7}{cells}")
        lines.append(f"Strangers given a member's name: {guests[title][1]} of {guests[title][0]}")
    if skipped:
        lines += ["", f"{skipped} people were left out because no front face was found."]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--zip", type=Path, help="use a cfp-dataset.zip you already have")
    parser.add_argument("--people", type=int, default=100, help="how many people to test, from 20 to 500")
    parser.add_argument("--data", type=Path, default=side_angle.HERE / "data" / "cfp")
    parser.add_argument("--accept", type=float, default=Limits.accept)
    parser.add_argument("--ask", type=float, default=Limits.ask)
    parser.add_argument("--gap", type=float, default=Limits.gap)
    args = parser.parse_args(argv)
    if not 20 <= args.people <= 500:
        parser.error("--people must be from 20 to 500")
    if args.ask > args.accept:
        parser.error("--ask cannot be higher than --accept")
    limits = Limits(args.accept, args.ask, args.gap)
    args.data.mkdir(parents=True, exist_ok=True)

    path = args.zip or args.data / "cfp-dataset.zip"
    if args.zip and not path.exists():
        parser.error(f"{path} does not exist")
    if not path.exists():
        print("CFP is for research and testing only. Don't share its pictures or put them in the app.")
        download(path)
    if not zipfile.is_zipfile(path):
        raise SystemExit(f"{path} is not a working zip file. Delete it and download it again.")
    with zipfile.ZipFile(path) as archive:
        everyone = list_pictures(archive)
        if len(everyone) < 20:
            raise SystemExit("This zip doesn't have the expected folders, such as Data/Images/001/frontal.")
        people = {p: everyone[p] for p in sorted(everyone)[: args.people]}
        names = [n for p in people.values() for kind in p.values() for n in kind]
        faces = read_faces(archive, names, args.data / "faces.npz")
    text = report(*run(people, faces, limits), len(people), limits)
    (args.data / "score.txt").write_text(text + "\n", encoding="utf-8")
    print("\n" + text)


if __name__ == "__main__":
    main()

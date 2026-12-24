# Face matching

This tests one question: **how well can we recognise friends from the side?** Everything runs on your computer. Photos are not uploaded anywhere.

## 1. Install

You need Python 3.10 to 3.13. In PowerShell, from the `Aces` folder:

```powershell
cd face
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python test\side_angle.py setup
```

The last command downloads two face models (about 39 MB) and makes the folders.

## 2. Add pictures

Get each person's permission first.

```
face/test/data/
├── selfies/
│   ├── Rahul/   front.jpg  left.jpg  right.jpg
│   └── Aman/    front.jpg  left.jpg  right.jpg
└── photos/      about 200 group photos
```

- Use the names `front`, `left` and `right`. JPG, PNG, WebP and iPhone HEIC all work.
- Only one person should be in each selfie.
- Use original photos, not copies from WhatsApp, and don't put the selfies in `photos`.
- Include plenty of side faces. Aim for at least 50.

Git ignores `face/test/data/`, so these pictures stay out of the repository.

## 3. Run

```powershell
.venv\Scripts\python test\side_angle.py find
.venv\Scripts\python test\side_angle.py review
.venv\Scripts\python test\side_angle.py score
```

`review` opens a page where you choose the real name for each face. It saves as you go, so you can stop and continue later.

## 4. Read the score

| Column | Meaning |
| --- | --- |
| Right | Named correctly without asking |
| Asked | Would ask "Is this Rahul?", and it is Rahul |
| Missed | No name, or asked about the wrong person |
| Wrong | Confidently gave the wrong name. This is the worst result |

The score shows "Front selfie only" and "All selfies". The difference on the `side` row tells us whether left and right selfies help.

To try stricter or looser limits without starting over:

```powershell
.venv\Scripts\python test\side_angle.py score --accept 0.45 --ask 0.35
```

The starting limits are guesses. Choose final ones using some of the photos, then check them on photos you didn't use.

## Bigger test with internet photos

CFP is a research dataset with 500 celebrities, each with 10 front and 4 side pictures. This script downloads it (about 85 MB), makes pretend friend groups of 10, and scores front and side pictures separately. You don't need to name any faces.

```powershell
.venv\Scripts\python test\cfp.py
```

It uses 100 people. Add `--people 500` for all of them, or try other limits with `--accept`, `--ask` and `--gap`. Faces are only read once, so later runs are quick.

If the download fails, get `cfp-dataset.zip` from [cfpw.io](http://www.cfpw.io/) in your browser, then run:

```powershell
.venv\Scripts\python test\cfp.py --zip "$HOME\Downloads\cfp-dataset.zip"
```

- Use CFP only for testing. It has no clear licence, so don't put its pictures in the app or the repository.
- The face model may have seen some of these celebrities before, so real scores with friends could be lower.
- Each picture shows one face, so this doesn't test crowded group photos.

## How it works

`aces_face/engine.py` finds faces with YuNet and turns them into numbers with SFace. `aces_face/matching.py` compares those with the selfies, uses each member once per photo, and asks when unsure. Another model can replace `OpenCVEngine` without changing the matching.

YuNet uses the MIT licence and SFace uses the Apache 2.0 licence. Both come from [OpenCV Zoo](https://github.com/opencv/opencv_zoo).

To check the code itself, run `.venv\Scripts\python -m pytest` in this folder.

# Aces

Aces (working title) is a private app for groups of about 8-10 friends. Its main job is to help everyone find the photos they are in, including photos taken from the side.

Everything happens in one group chat. Other tools, such as splitting expenses, polls and buying lists, are modules that a group admin can switch on or off.

## Status

Early stage. We are testing side-angle face matching before building the app.

| Part | Folder | State |
| --- | --- | --- |
| Face matching | `face/` | Test ready to run |
| App for web, Android and iOS (Expo) | `app/` | Not started |
| Server | `server/` | Not started |
| Plan | `docs/plan.md` | First draft |

## First version

- Group chat with typed commands such as `/spent` and `/myphotos`
- Shared albums with face matching, tags and "My photos"
- Expenses, balances and UPI payment links

## Privacy rules for this repository

- Never commit photos of people, selfies or face data.
- Never commit passwords, AWS keys or `.env` files.

`.gitignore` blocks the usual places, but check `git status` before every commit.

## Try the face matching test

See [face/README.md](face/README.md).

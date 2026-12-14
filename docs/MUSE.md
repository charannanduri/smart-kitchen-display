# Showing Muse on the kitchen display

The Muse tile shows what your Muse agent needs from you and what it's working on.
Muse writes a small status file to a **private** GitHub repository (through its
GitHub connector), and the display's build reads it with a read-only token. Nothing
current in the file, no tile.

## Setup (about 5 minutes)

1. **A private repository for the file.** On GitHub, create a new *private* repository,
   for example `kitchen-inbox`. Keep it private: the file holds what Muse is doing for you.
2. **A read-only token.** GitHub → Settings → Developer settings → Fine-grained tokens →
   *Generate new token*. Repository access: only `kitchen-inbox`. Permissions: **Contents:
   Read-only**. Copy the token.
3. **Two secrets** in this repository (Settings → Secrets and variables → Actions):
   - `MUSE_FEED_URL`: `https://api.github.com/repos/<your-username>/kitchen-inbox/contents/muse.json`
   - `MUSE_FEED_TOKEN`: the token from step 2
4. **Connect GitHub in Muse** (Muse → Connectors → GitHub) and give it access to
   `kitchen-inbox`. Then send Muse the message below.

## The message for Muse

> I have a kitchen display that shows your status. Please keep the file `muse.json` in my
> GitHub repo `<your-username>/kitchen-inbox` up to date whenever something changes:
> when you start or finish a task for me, or when you need my approval or an answer.
> Use this format, newest information only, at most 5 items:
>
> ```json
> {"updated": "<now, ISO 8601 with time zone>",
>  "items": [
>    {"text": "Approve the Friday 7:30 PM table for four", "status": "needs_you"},
>    {"text": "Comparing flights to Cleveland for the 23rd", "status": "working"},
>    {"text": "Ordered paper towels, arriving Tuesday", "status": "done", "at": "<when finished>"}
>  ]}
> ```
>
> `status` is one of `needs_you`, `working`, `done` or `info`. Keep each `text` under 60
> characters, written so I understand it at a glance. Remove items once they're over.
> An item can have `"until": "<ISO time>"` to disappear by itself.

## How the tile decides

- **Needs you** items come first, with a black "Needs you" badge; then work in progress,
  notes, and things finished in the last 12 hours.
- The tile shows while anything needs you or is in progress. If Muse hasn't updated the
  file in 36 hours, it's treated as out of date and the tile hides.
- A Markdown list works too: `- [!] needs you`, `- [ ] in progress`, `- [x] done`.

Any other agent or automation (a Shortcut, Zapier, a script) can write the same file;
change `title:` under `muse:` in `config.yaml` to rename the tile.

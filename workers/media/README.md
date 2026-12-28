# Media production worker (prototype)

Runs the short-video pipeline described in `docs/SRS.md` (Media Production Process): frames from the keyframe document (Gemini web), clips (Google Flow), then voice, subtitles, sound effects, and merge.

## Setup

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python flow_login.py     # log in once; the session is kept in ~/.desk-buddy/flow-profile
```

The scripts re-run themselves with this environment, so afterwards `python3 produce.py ...` works.

## Use

```
python3 produce.py M02-1                  # frames only, then stops for frame review
python3 produce.py M02-1 --from flow      # clips (spends Flow credits)
python3 produce.py M02-1 --from render    # render only
python3 produce.py M02-1 --yes-flow       # continue through clips and render without stopping
```

Unattended behaviour:

- Cuts without a prompt in `keyframes.md` are drawn locally by `flow-science/scripts/render_mNN_frames.py` (missing files only).
- A clip that was submitted to Flow is recorded first and only collected afterwards, so it is not generated (and charged) twice. It is resubmitted only after the collect step times out.
- Voices set to `gemini-tts-*` in `episode.json` use Gemini TTS (`GEMINI_API_KEY`, cached per line, daily request limit applies).
- An episode with `narrate.py` and no `episode.json` (M01-1) gets its sound from that script.

Run it from a normal terminal so it does not depend on an assistant session.

Each step is tried up to 3 times. Exhausted credits or a usage limit stop the run at once (exit 2). Running the same command again resumes from the last finished cut.

## Device API server

```
python3 produce_daemon.py serve
python3 produce_daemon.py pair --name phone --kind android --verified
```

See the header of `produce_daemon.py` for the `/v1` endpoints. Start and approve commands are accepted only from devices registered as verified; an ESP32 is never verified.

## Paths and state

- Set `PRODUCE_FLOW_ROOT` to the folder that holds `videos/`, `characters/`, `scenario/` and `scripts/`, for example `export PRODUCE_FLOW_ROOT="$HOME/path/to/project"`. `PRODUCE_VIDEOS_DIR` overrides the videos folder only (see `paths.py`).
- Login session, device list, and evidence log are kept in `~/.desk-buddy/` (the name is kept so the existing login stays valid).

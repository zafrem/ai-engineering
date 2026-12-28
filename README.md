# ai-engineering
A repository created to explore various engineering techniques

## Layout

| Path | Contents |
| --- | --- |
| `docs/SRS.md` | Requirements for the AI engineering task server: tasks, gates, evidence, device API, media production, remote access |
| `server/` | Status server (read-only project status, device API, phone screen) the local agent page (`agents.py`) and the menu bar app (`build_app.sh`). See its README |
| `relay/` | Vercel relay and phone screen for read-only status from outside the Mac. See its README |
| `workers/media/` | Prototype of the media production worker and the device API server (`produce.py`, `produce_daemon.py`). See its README |

The device code (ESP32 firmware and the Android app) lives in the desk-buddy repository.

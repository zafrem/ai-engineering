#!/usr/bin/env python3
"""Minimal renderer: joins the clips, adds a macOS 'say' voice and a subtitle track, one mp4 per language.

  build_short.py <episode folder> [--lang all|ko|en] [--force-overlays]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"{cmd[0]} failed: {r.stderr.strip()[-400:]}")


def stamp(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def build(ep, lang, cfg):
    text = cfg["languages"][lang]
    voice = cfg.get("voices", {}).get(lang)
    out = os.path.join(ep, f"{os.path.basename(ep)}-{lang}.mp4")
    with tempfile.TemporaryDirectory() as tmp:
        parts, subs, start = [], [], 0.0
        for n, cut in enumerate(cfg["timeline"], 1):
            clip = os.path.join(ep, "clips", f"cut{cut['cut']:02d}.mp4")
            dur = float(cut["dur"])
            if not os.path.exists(clip):
                sys.exit(f"missing clip: {clip}")
            lines = [v for v in text.get("voice_lines", []) if v["cut"] == cut["cut"]]
            speech = os.path.join(tmp, f"{n}.aiff")
            if lines:
                say = ["say", "-o", speech, "-r", str(lines[0].get("rate", 190))]
                run(*say, *(["-v", voice] if voice else []), " ".join(v["text"] for v in lines))
                audio = ["-i", speech]
            else:
                audio = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
            part = os.path.join(tmp, f"{n}.mp4")
            run("ffmpeg", "-y", "-i", clip, *audio, "-map", "0:v:0", "-map", "1:a:0",
                "-vf", "scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,fps=30,"
                       "tpad=stop_mode=clone:stop_duration=30",
                "-af", "apad", "-t", str(dur), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", part)
            parts.append(part)
            shown = text.get("overlays", {}).get(str(cut["cut"]))
            if shown:
                subs.append(f"{len(subs) + 1}\n{stamp(start)} --> {stamp(start + dur)}\n{shown}\n")
            start += dur
        listing, srt = os.path.join(tmp, "list.txt"), os.path.join(tmp, "s.srt")
        with open(listing, "w") as f:
            f.writelines(f"file '{p}'\n" for p in parts)
        cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listing]
        if subs:
            with open(srt, "w", encoding="utf-8") as f:
                f.write("\n".join(subs))
            cmd += ["-i", srt, "-c:s", "mov_text"]
        run(*cmd, "-c:v", "copy", "-af", "loudnorm=I=-16:TP=-1.5", "-c:a", "aac", "-ar", "44100", out)
    print(f"DONE {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode")
    ap.add_argument("--lang", default="all")
    ap.add_argument("--force-overlays", action="store_true", help="accepted for compatibility")
    a = ap.parse_args()
    ep = os.path.abspath(a.episode)
    with open(os.path.join(ep, "episode.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    for lang in cfg["languages"] if a.lang == "all" else [a.lang]:
        build(ep, lang, cfg)


if __name__ == "__main__":
    main()

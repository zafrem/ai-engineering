"""merge 단계 실제 구현: ffmpeg 병합 + Claude CLI 자막 생성 + (선택) BGM 믹스.

작업 폴더(work/):
  videos/*.mp4     병합할 영상 (파일명 순)
  scenario.md      시나리오 (자막 생성 입력)
  audio/bgm.mp3    (선택) 있으면 배경음으로 믹스
  out/             결과: merged.mp4, subtitles.srt, final.mp4
환경변수: CLAUDE_BIN (기본 claude), FFMPEG_BIN (기본 ffmpeg)
"""
import glob, json, os, re, subprocess, time

CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")

LIMIT_RE = re.compile(r"usage limit|limit reached|rate limit|overloaded|capacity|too many requests", re.I)


def parse_reset(text, now=None):
    """리밋 문구에서 풀릴 때까지 남은 초를 추출. 못 찾으면 None.
    지원: 'resets at 3pm' / 'resets 3:30 PM' / 'in 2 hours 15 minutes' / 'in 45 minutes'"""
    now = now or time.time()
    m = re.search(r"\bin\s+(?:(\d+)\s*h(?:ours?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?", text, re.I)
    if m and (m.group(1) or m.group(2)):
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text, re.I)
    if m:
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if ap == "pm" and h < 12: h += 12
        if ap == "am" and h == 12: h = 0
        lt = time.localtime(now)
        t = time.mktime(lt[:3] + (h, mi, 0) + lt[6:])
        if t <= now: t += 86400
        return int(t - now)
    return None


def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def duration(path):
    p = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(p.stdout.strip())


def make_subtitles(scenario, clips, limit_exc):
    """Claude CLI(-p)에 시나리오+클립 길이를 주고 SRT를 받는다. 리밋이면 limit_exc 발생."""
    timeline = "\n".join(f"- 클립 {i+1}: {os.path.basename(p)} ({d:.1f}초)" for i, (p, d) in enumerate(clips))
    prompt = ("아래 시나리오와 클립 길이를 보고 한국어 자막을 SRT 형식으로만 출력하라. "
              "설명이나 코드블록 없이 SRT 본문만. 클립 순서대로 이어 붙인 전체 타임라인 기준 시간으로 작성.\n\n"
              f"[클립]\n{timeline}\n\n[시나리오]\n{scenario}")
    p = _run([CLAUDE, "-p", prompt, "--output-format", "json", "--max-turns", "1",
              "--disallowedTools", "Bash", "Edit", "Write"])
    raw = (p.stdout or "") + (p.stderr or "")
    try:
        res = json.loads(p.stdout)
        text, is_err = res.get("result", ""), res.get("is_error", False)
    except ValueError:
        text, is_err = p.stdout, True
    if p.returncode != 0 or is_err:
        if LIMIT_RE.search(raw):
            raise limit_exc(parse_reset(raw))
        raise RuntimeError(f"claude 실패: {raw[:300]}")
    srt = re.sub(r"^```\w*\n|\n```$", "", text.strip())
    if "-->" not in srt:
        raise RuntimeError(f"SRT 형식이 아님: {srt[:200]}")
    return srt + "\n"


def run_merge(work, limit_exc):
    vids = sorted(f for e in ("mp4", "mov", "webm") for f in glob.glob(os.path.join(work, "videos", f"*.{e}")))
    if not vids:
        raise RuntimeError(f"영상 없음: {work}/videos/*.mp4")
    out = os.path.join(work, "out"); os.makedirs(out, exist_ok=True)
    merged, srt_path, final = (os.path.join(out, n) for n in ("merged.mp4", "subtitles.srt", "final.mp4"))

    # 1) 병합 (재인코딩: 코덱/해상도가 달라도 안전)
    if not os.path.exists(merged):
        inputs = [x for v in vids for x in ("-i", v)]
        n = len(vids)
        fc = "".join(f"[{i}:v:0]scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:-1:-1,setsar=1,fps=30[v{i}];"
                     f"[{i}:a:0]aresample=44100[a{i}];" if _has_audio(v) else
                     f"[{i}:v:0]scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:-1:-1,setsar=1,fps=30[v{i}];"
                     f"anullsrc=r=44100:cl=stereo,atrim=duration={duration(v)}[a{i}];"
                     for i, v in enumerate(vids))
        fc += "".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
        p = _run([FFMPEG, "-y", *inputs, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", merged])
        if p.returncode: raise RuntimeError("병합 실패: " + p.stderr[-300:])

    # 2) 자막 (Claude CLI) — 이미 있으면 재사용 (리밋 후 재실행 시 앞 작업을 반복하지 않음)
    if not os.path.exists(srt_path):
        scenario = open(os.path.join(work, "scenario.md"), encoding="utf-8").read()
        clips = [(v, duration(v)) for v in vids]
        srt = make_subtitles(scenario, clips, limit_exc)   # 실패/리밋이면 여기서 예외 -> 빈 파일을 남기지 않음
        open(srt_path, "w", encoding="utf-8").write(srt)

    # 3) 자막 합성 + (선택) BGM. libass가 없는 ffmpeg는 자막을 영상에 못 박으므로 소프트 자막 트랙으로 넣는다.
    bgm = os.path.join(work, "audio", "bgm.mp3")
    burn = _has_filter("subtitles")
    cmd = [FFMPEG, "-y", "-i", merged]
    if os.path.exists(bgm): cmd += ["-stream_loop", "-1", "-i", bgm]
    sub_idx = 2 if os.path.exists(bgm) else 1
    if not burn: cmd += ["-i", srt_path]
    if os.path.exists(bgm):
        vpart = f"[0:v]subtitles={srt_path}[v];" if burn else ""
        cmd += ["-filter_complex", vpart + "[0:a][1:a]amix=inputs=2:duration=first:weights=1 0.25[a]",
                "-map", "[v]" if burn else "0:v", "-map", "[a]"]
    else:
        cmd += ["-vf", f"subtitles={srt_path}", "-map", "0:v", "-map", "0:a"] if burn else ["-map", "0:v", "-map", "0:a"]
    if not burn: cmd += ["-map", f"{sub_idx}:s", "-c:s", "mov_text"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", final]
    p = _run(cmd)
    if p.returncode: raise RuntimeError("자막 합성 실패: " + p.stderr[-300:])
    return final + ("" if burn else " (소프트 자막: 이 ffmpeg는 자막 합성 필터 없음)")


def _has_filter(name):
    p = _run([FFMPEG, "-hide_banner", "-filters"])
    return any(l.split()[1:2] == [name] for l in p.stdout.splitlines())


def _has_audio(path):
    p = _run([FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path])
    return bool(p.stdout.strip())

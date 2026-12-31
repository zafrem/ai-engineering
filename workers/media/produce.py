#!/usr/bin/env python3
"""숏 영상 제작 파이프라인: 키프레임 문서 -> Gemini 프레임 -> Flow 클립 -> TTS/자막/효과음/병합.

  python3 produce.py M02-1                  # 프레임까지 만들고 멈춤 (프레임 검수 후 이어서)
  python3 produce.py M02-1 --from flow      # 클립 생성부터 (Flow 크레딧 사용)
  python3 produce.py M02-1 --from render    # 렌더링만
  python3 produce.py M02-1 --yes-flow       # 프레임 뒤 멈추지 않고 Flow/렌더까지 계속
  옵션: --cuts 1-15  --retries 3  --new-project

규칙
- 각 단계(프레임은 컷 단위)는 최대 3번 시도. 3번 모두 실패하면 상태를 남기고 종료(exit 1).
- 한도/용량/크레딧 오류는 재시도하지 않고 바로 종료(exit 2).
- 다시 실행하면 이미 끝난 컷은 건너뛰고 이어서 진행한다.
"""
import os, sys, re, json, time, glob, argparse, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths
PY = os.path.join(HERE, ".venv", "bin", "python")
try:
    import playwright  # noqa: F401
except ImportError:
    if os.path.exists(PY) and not os.environ.get("PRODUCE_REEXEC"):
        os.environ["PRODUCE_REEXEC"] = "1"          # playwright 가 든 venv 파이썬으로 다시 실행
        os.execv(PY, [PY, "-X", "utf8"] + sys.argv)
    sys.exit("playwright 를 찾지 못했습니다. workers/media/.venv (python3 -m venv .venv && .venv/bin/pip install -r requirements.txt) 를 확인하세요")
if not os.environ.get("PRODUCE_CAFFEINATE") and os.path.exists("/usr/bin/caffeinate"):
    os.environ["PRODUCE_CAFFEINATE"] = "1"          # 실행 중 Mac 슬립 방지 (슬립되면 브라우저가 멈춰 시간 초과로 오인됨)
    os.execv("/usr/bin/caffeinate", ["caffeinate", "-dis", sys.executable, "-X", "utf8"] + sys.argv)
FLOW_ROOT = paths.flow_root()
BACKOFF = (30, 90)           # 1->2번째, 2->3번째 시도 사이 대기(초)
FATAL = ("크레딧", "credit", "quota", "한도", "limit", "용량", "capacity")


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def parse_cuts(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


class Stop(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code


def load_state(path):
    return json.load(open(path)) if os.path.exists(path) else {"stages": {}, "cut_attempts": {}}


def save_state(path, st):
    json.dump(st, open(path, "w"), ensure_ascii=False, indent=1)


def retry_stage(name, fn, st, spath, retries):
    """fn() 을 최대 retries번 실행. 치명 오류(한도 등)는 즉시 종료."""
    s = st["stages"].setdefault(name, {"attempts": 0})
    for attempt in range(1, retries + 1):
        s["attempts"] = attempt; s["status"] = "RUNNING"; save_state(spath, st)
        try:
            r = fn()
            s["status"] = "DONE"; save_state(spath, st); return r
        except Stop:
            raise
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            s["status"], s["error"] = "FAILED", msg[:300]; save_state(spath, st)
            log(f"[{name}] 시도 {attempt}/{retries} 실패: {msg[:200]}")
            if any(k in msg.lower() for k in FATAL):
                raise Stop(2, f"[{name}] 한도/용량 오류로 재시도 없이 종료: {msg[:200]}")
            if attempt == retries:
                raise Stop(1, f"[{name}] {retries}번 시도 모두 실패. 마지막 오류: {msg[:200]}")
            w = BACKOFF[min(attempt - 1, len(BACKOFF) - 1)]
            log(f"[{name}] {w}초 후 재시도"); time.sleep(w)


# ---------------- 단계 1: 프레임 (로컬 그래픽 + Gemini) ----------------
def motion_cuts(ep_dir, cuts):
    """에피소드에 motion.py 가 있으면 그 스크립트의 CUTS 는 코드로 그린다 (프레임+클립, Gemini/Flow 불필요)."""
    script = os.path.join(ep_dir, "motion.py")
    if not os.path.exists(script):
        return []
    m = re.search(r"^CUTS = \(([\d, ]+)\)", open(script, encoding="utf-8").read(), re.M)
    return [n for n in cuts if m and str(n) in [x.strip() for x in m.group(1).split(",")]]


def run_motion(ep_dir, cuts):
    mine = motion_cuts(ep_dir, cuts)
    if mine:
        r = subprocess.run([PY, os.path.join(ep_dir, "motion.py")] + [str(n) for n in mine], capture_output=True, text=True)
        if r.returncode != 0:
            raise Stop(1, f"[motion] 생성 실패: {(r.stdout + r.stderr).strip()[-300:]}")
        for line in r.stdout.splitlines():
            log(f"[motion] {line}")


def local_frames(ep_dir, cuts, specs):
    """keyframes.md 에 프롬프트가 없는 컷은 scripts/render_mNN_frames.py 로 만든다. Gemini 로 만들 컷 목록을 돌려준다."""
    local = [n for n in cuts if n not in specs]
    path = lambda n: os.path.join(ep_dir, "frames", f"cut{n:02d}.png")
    if any(not os.path.exists(path(n)) for n in local):
        ep = os.path.basename(ep_dir)
        script = FLOW_ROOT + f"scripts/render_{ep.split('-')[0].lower()}_frames.py"
        if not os.path.exists(script):
            raise Stop(1, f"[frames] 프롬프트 없는 컷 {local} 을 만들 로컬 렌더러가 없습니다: {script}")
        log(f"[frames] 로컬 그래픽 생성 {local}")
        r = subprocess.run(["python3", "-X", "utf8", script, ep], capture_output=True, text=True)
        left = [n for n in local if not os.path.exists(path(n))]
        if r.returncode != 0 or left:
            raise Stop(1, f"[frames] 로컬 프레임 생성 실패 {left}: {(r.stdout + r.stderr).strip()[-250:]}")
    return [n for n in cuts if n in specs]


def stage_frames(ep_dir, cuts, st, spath, retries):
    import gemini_frames as gf
    everything = cuts
    motion = motion_cuts(ep_dir, cuts)
    cuts = local_frames(ep_dir, [n for n in cuts if n not in motion], gf.parse_keyframes(os.path.join(ep_dir, "keyframes.md")))
    if not cuts:
        run_motion(ep_dir, everything)
        return
    ep = st.setdefault("gemini", {})
    attempts = st.setdefault("cut_attempts", {})
    while True:
        try:
            gf.generate_frames(ep_dir, cuts, ep, log, new_chat_cuts=set(
                int(c) for c, n in attempts.items() if c.isdigit() and n >= 1))   # 한 번 실패한 컷은 새 채팅으로 다시 시도
            save_state(spath, st)
            chats = ep.get("chats", [])
            if chats:                       # 다 쓴 채팅은 삭제 (이 파이프라인이 만든 것만)
                gone = gf.delete_chats(chats, log)
                ep["chats"] = [c for c in chats if c not in gone]
                if not ep["chats"]:
                    ep.pop("chat_url", None)
                save_state(spath, st)
            run_motion(ep_dir, everything)      # 배경으로 Gemini 그림을 쓰므로 프레임 다음에 만든다
            return
        except gf.LimitError as e:
            save_state(spath, st); raise Stop(2, f"[frames] Gemini 한도 오류, 재시도 없이 종료: {e}")
        except gf.CutFailed as e:
            n = attempts.get(str(e.cut), 0) + 1; attempts[str(e.cut)] = n; save_state(spath, st)
            log(f"[frames] 컷 {e.cut} 시도 {n}/{retries} 실패: {e.reason}")
            if n >= retries:
                raise Stop(1, f"[frames] 컷 {e.cut} 을 {retries}번 시도했으나 실패: {e.reason}")
            w = BACKOFF[min(n - 1, len(BACKOFF) - 1)]; log(f"[frames] {w}초 후 재시도"); time.sleep(w)
        except ImportError as e:
            raise Stop(1, f"[frames] 환경 오류(재시도 안 함): {e}")
        except Exception as e:
            n = attempts.get("_stage", 0) + 1; attempts["_stage"] = n; save_state(spath, st)
            log(f"[frames] 시도 {n}/{retries} 실패: {type(e).__name__}: {str(e)[:150]}")
            if n >= retries:
                raise Stop(1, f"[frames] {retries}번 시도 모두 실패: {e}")
            time.sleep(BACKOFF[min(n - 1, 1)])


# ---------------- 단계 2: 클립 (Google Flow) ----------------
def missing_clips(ep_dir, cuts):
    out = []
    for n in cuts:
        p = os.path.join(ep_dir, "clips", f"cut{n:02d}.mp4")
        ok = os.path.exists(p) and os.path.getsize(p) > 100_000
        if ok:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True)
            try:
                ok = float(r.stdout.strip()) > 3.0
            except ValueError:
                ok = False
        if not ok:
            out.append(n)
    return out


def fmt_cuts(c):
    return ",".join(str(x) for x in c)


def stage_flow(ep_dir, cuts, new_project):
    fstate = os.path.join(ep_dir, ".flow_state.json")
    if new_project and os.path.exists(fstate):
        s = json.load(open(fstate)); s["old_project_url"] = s.pop("project_url", None); s["cuts"] = {}
        json.dump(s, open(fstate, "w"))
    def once():
        run_motion(ep_dir, cuts)
        miss = missing_clips(ep_dir, cuts)
        if not miss:
            return
        frames_missing = [n for n in miss if not os.path.exists(os.path.join(ep_dir, "frames", f"cut{n:02d}.png"))]
        if frames_missing:
            raise Stop(1, f"[flow] 시작 프레임이 없는 컷: {frames_missing} (먼저 frames 단계를 완료하세요)")
        log(f"[flow] 생성 대상 컷 {miss}")
        subprocess.run([PY, "orchestrator.py", "reset"], cwd=HERE, capture_output=True)
        cmd = ["caffeinate", "-dis", PY, "-u", "orchestrator.py", "run", "--real", "flow", "--work", ep_dir,
               "--cuts", fmt_cuts(miss), "--parallel", "3"]
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
        tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
        left = missing_clips(ep_dir, cuts)
        if left:
            raise RuntimeError(f"클립 누락 {left} (종료코드 {r.returncode}): {' | '.join(tail)[:250]}")
    return once


# ---------------- 단계 3: 렌더 (TTS, 자막, 효과음, 병합) ----------------
def languages(ep_dir):
    try:
        with open(os.path.join(ep_dir, "episode.json"), encoding="utf-8") as f:
            return list(json.load(f)["languages"])
    except (OSError, ValueError, KeyError, TypeError):
        return paths.settings()["languages"]


def stage_render(ep_dir):
    def once():
        narrate = os.path.join(ep_dir, "narrate.py")          # 화면은 두고 음성/효과음만 입히는 편 (M01-1)
        if not os.path.exists(os.path.join(ep_dir, "episode.json")):
            if not os.path.exists(narrate):
                raise Stop(1, "[render] episode.json 이 없습니다")
            r = subprocess.run(["python3", "-X", "utf8", narrate], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"음성 입히기 실패: {(r.stdout + r.stderr).strip()[-250:]}")
            return
        r = subprocess.run(["python3", "-X", "utf8", FLOW_ROOT + "scripts/build_short.py", ep_dir, "--lang", "all", "--force-overlays"],
                           capture_output=True, text=True)
        ep = os.path.basename(ep_dir)
        outs = [os.path.join(ep_dir, f"{ep}-{l}.mp4") for l in languages(ep_dir)]
        bad = [o for o in outs if not os.path.exists(o) or os.path.getmtime(o) < time.time() - 3600]
        if r.returncode != 0 or bad:
            raise RuntimeError(f"렌더 실패 (종료코드 {r.returncode}): {(r.stdout + r.stderr).strip()[-250:]}")
        for line in r.stdout.splitlines():
            if "음량" in line or "DONE" in line:
                log(f"[render] {line.strip()}")
    return once


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode"); ap.add_argument("--from", dest="start", default="frames", choices=["frames", "flow", "render"])
    ap.add_argument("--cuts", help="기본값: episode.json 의 컷 (없으면 1-15)"); ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--to", dest="stop", default="render", choices=["frames", "flow", "render"], help="이 단계까지만 실행")
    ap.add_argument("--yes-flow", action="store_true", help="프레임 단계 후 멈추지 않고 Flow(크레딧 사용)로 계속")
    ap.add_argument("--new-project", action="store_true", help="Flow 새 프로젝트에서 생성")
    a = ap.parse_args()
    ep_dir = os.path.join(paths.videos_dir() or FLOW_ROOT + "videos/shorts", a.episode)
    if not os.path.isdir(ep_dir):
        sys.exit(f"에피소드 폴더가 없습니다: {ep_dir}")
    ej = os.path.join(ep_dir, "episode.json")
    if a.cuts:
        cuts = parse_cuts(a.cuts)
    elif os.path.exists(ej):
        cuts = [c["cut"] for c in json.load(open(ej, encoding="utf-8"))["timeline"]]
    else:
        cuts = parse_cuts("1-15")
    spath = os.path.join(ep_dir, ".produce_state.json"); st = load_state(spath)
    order = ["frames", "flow", "render"]; run = order[order.index(a.start):order.index(a.stop) + 1]
    try:
        if "frames" in run:
            log(f"== {a.episode} 프레임 (Gemini) ==")
            stage_frames(ep_dir, cuts, st, spath, a.retries)
            if a.start == "frames" and not a.yes_flow:
                log("프레임 생성 완료. 검수 후 `--from flow` 로 이어가세요 (Flow 크레딧 약 12/컷 사용).")
                return 0
        if "flow" in run:
            log(f"== {a.episode} 클립 (Google Flow) ==")
            retry_stage("flow", stage_flow(ep_dir, cuts, a.new_project), st, spath, a.retries)
        if "render" in run:
            log(f"== {a.episode} 렌더 ==")
            retry_stage("render", stage_render(ep_dir), st, spath, a.retries)
        log("모든 단계 완료")
        return 0
    except Stop as e:
        log(f"종료: {e}"); return e.code


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""영상 제작 파이프라인 mock 오케스트레이터 (표준 라이브러리만 사용).

단계: frames(agy) -> flow(Google Flow) -> download -> merge(Claude CLI)
각 단계는 지금은 mock이다. 리밋이 걸리면 재개 시각(execute_at)을 정해 WAIT_LIMIT로 대기하고,
시각이 되면(+지터) 같은 단계를 다시 실행한다. 상태는 pipeline.json에 저장되어 재시작해도 이어진다.

사용:
  python3 orchestrator.py run                          # 실행 (끝까지 / Ctrl+C로 중단 후 재개 가능)
  python3 orchestrator.py run --limit flow=5           # flow 단계가 최초 1회 5초 리밋에 걸림(재개 시각 알려줌)
  python3 orchestrator.py run --limit flow=ask         # 리밋 걸림 + 재개 시각을 모름 -> 사용자에게 물음
  python3 orchestrator.py run --real merge             # merge 단계만 실제(ffmpeg + Claude CLI)로 실행 (work/ 폴더 사용)
  python3 orchestrator.py run --real download --expect 5   # ~/Downloads 감시, 새 영상 5개를 work/videos/로 이동 (--downloads 로 폴더 변경)
  python3 orchestrator.py run --real flow --work <영상폴더> --cuts 1-3   # Google Flow로 컷 생성 -> <영상폴더>/clips/ (--dry-run: 크레딧 미사용)
  python3 orchestrator.py status                       # 현재 상태 출력
  python3 orchestrator.py cmd PROCEED|SKIP             # ESP32 대역: 대기 중 단계를 즉시 진행/건너뜀
  python3 orchestrator.py reset                        # 상태 초기화
"""
import argparse, json, os, random, sys, time

DIR = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(DIR, "pipeline.json")
CMD = os.path.join(DIR, "command.json")

STEPS = [
    {"name": "frames",   "app": "agy_desktop",    "desc": "인덱스 -> 프레임 이미지/프롬프트"},
    {"name": "flow",     "app": "browser",        "desc": "Google Flow에서 영상 생성"},
    {"name": "download", "app": "browser",        "desc": "영상 다운로드 -> 폴더"},
    {"name": "merge",    "app": "claude_cli",     "desc": "병합 + mp3 + 자막 + 효과음"},
]
POLL = 1.0          # 명령 폴링 주기(초). 실제로는 2~3초
CMD_TTL = 30        # 이보다 오래된 명령은 무시
JITTER = (0, 3)     # 재개 시 랜덤 지연(초). 실제로는 더 크게
PRESETS = {"1": 30 * 60, "2": 60 * 60, "3": 5 * 3600}   # 리밋 시각을 모를 때 선택지


class LimitHit(Exception):
    """리밋/용량 오류. reset_in은 풀릴 때까지 남은 초(모르면 None)."""
    def __init__(self, reset_in=None, kind="WAIT_LIMIT"):
        self.reset_in, self.kind = reset_in, kind


# ---------- 상태 저장 ----------
def fresh_state():
    return {"steps": {s["name"]: {"status": "PENDING", "attempts": 0, "execute_at": None,
                                  "limit_injected": False} for s in STEPS}}

def load():
    if os.path.exists(STATE):
        return json.load(open(STATE))
    return fresh_state()

def save(st):
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"), indent=2, ensure_ascii=False)
    os.replace(tmp, STATE)       # 원자적 교체: 중간에 죽어도 파일이 깨지지 않음

def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------- 명령 (ESP32 -> 릴레이 대역) ----------
def read_command():
    """유효한 명령을 읽고 즉시 NONE으로 초기화(중복 실행 방지). 없으면 'NONE'."""
    try:
        c = json.load(open(CMD))
    except (OSError, ValueError):
        return "NONE"
    if c.get("command", "NONE") == "NONE":
        return "NONE"
    json.dump({"command": "NONE"}, open(CMD, "w"))          # 실행 전 초기화
    if time.time() - c.get("issued_at", 0) > CMD_TTL:
        log(f"오래된 명령 무시: {c['command']}")
        return "NONE"
    return c["command"]

def send_command(c):
    json.dump({"command": c, "issued_at": time.time()}, open(CMD, "w"))
    print(f"command={c} 기록")


# ---------- mock 단계 실행 ----------
REAL = set()                                  # --real 로 지정한 단계는 mock 대신 실제 구현을 쓴다
WORK = os.path.join(DIR, "work")
DOWNLOADS = os.path.expanduser("~/Downloads")   # download 단계가 감시할 폴더
CUTS = [1]                                      # --cuts (예: 1,2,3 또는 1-15)
PARALLEL = 1                                    # --parallel: flow에서 동시에 생성 시작해 둘 컷 수
DRY = False                                     # --dry-run: flow를 '생성 시작' 직전까지만
EXPECT = 0                                      # 기다릴 영상 개수 (--expect)
TIMEOUT = 1800

def run_step(step, entry, inject):
    """mock은 잠깐 일하고 가끔 리밋을 흉내 낸다. REAL에 든 단계는 실제 구현 호출."""
    name = step["name"]
    if name in REAL:
        if name == "merge":
            import steps_merge
            return steps_merge.run_merge(WORK, LimitHit)
        if name == "flow":
            import steps_flow
            return steps_flow.run_flow(WORK, CUTS, dry_run=DRY, limit_exc=LimitHit, log=log, shots=os.path.join(WORK, '.flow_shots'), parallel=PARALLEL)
        if name == "download":
            import steps_download
            return steps_download.run_download(WORK, DOWNLOADS, EXPECT, TIMEOUT, log=log)
        raise NotImplementedError(name)
    time.sleep(0.5)
    spec = inject.get(name)
    if spec is not None and not entry["limit_injected"]:
        entry["limit_injected"] = True      # 1회만 발생 (재실행 시 통과)
        raise LimitHit(None if spec == "ask" else float(spec))
    return f"{name} 완료 (mock)"


def ask_reset_time():
    """리밋 해제 시각을 모를 때 사용자에게 묻는다. 반환: 초."""
    if not sys.stdin.isatty():
        log("비대화형: 기본 30분 대기")
        return PRESETS["1"]
    print("리밋이 걸렸습니다. 언제 다시 실행할까요?\n"
          "  1) 30분 후  2) 1시간 후  3) 5시간 후  또는 HH:MM / 분 단위 숫자 입력")
    while True:
        a = input("> ").strip()
        if a in PRESETS:
            return PRESETS[a]
        if a.isdigit():
            return int(a) * 60
        try:
            h, m = a.split(":")
            now = time.localtime()
            t = time.mktime(now[:3] + (int(h), int(m), 0) + now[6:])
            if t <= time.time():
                t += 86400
            return t - time.time()
        except ValueError:
            print("형식을 확인하세요.")


# ---------- 메인 루프 ----------
def wait_until(st, name, entry):
    """execute_at까지 대기. PROCEED면 즉시 진행(True), SKIP이면 건너뜀(False)."""
    while time.time() < entry["execute_at"]:
        cmd = read_command()
        if cmd == "PROCEED":
            log(f"[{name}] PROCEED 명령 -> 즉시 재개")
            return True
        if cmd == "SKIP":
            log(f"[{name}] SKIP 명령 -> 건너뜀")
            return False
        left = int(entry["execute_at"] - time.time())
        print(f"\r[{name}] 대기 중... 남은 {left}s ", end="", flush=True)
        time.sleep(POLL)
    print()
    time.sleep(random.uniform(*JITTER))     # 정각 대신 약간의 지연
    return True

def run(inject):
    st = load()
    for step in STEPS:
        name, entry = step["name"], st["steps"][step["name"]]
        if entry["status"] in ("DONE", "SKIPPED"):
            continue
        while True:
            if entry["status"] == "WAIT_LIMIT":         # 재시작 후 이어서 대기
                go = wait_until(st, name, entry)
                if not go:
                    entry["status"], entry["execute_at"] = "SKIPPED", None; save(st); break
            entry["status"] = "RUNNING"; entry["attempts"] += 1; save(st)
            log(f"[{name}] 시작 ({step['desc']}) 시도 {entry['attempts']}")
            try:
                result = run_step(step, entry, inject)
            except (KeyboardInterrupt, SystemExit):
                raise
            except LimitHit as e:
                secs = e.reset_in if e.reset_in is not None else ask_reset_time()
                entry["status"], entry["execute_at"] = "WAIT_LIMIT", time.time() + secs
                save(st)
                log(f"[{name}] 리밋 -> {time.strftime('%H:%M:%S', time.localtime(entry['execute_at']))}에 재개")
                continue
            except Exception as e:                      # 리밋이 아닌 실패: 상태를 남기고 중단 (재실행하면 이 단계부터)
                entry["status"] = "FAILED"; entry["error"] = str(e); save(st)
                log(f"[{name}] 실패: {e}")
                sys.exit(1)
            entry["status"], entry["execute_at"] = "DONE", None
            save(st); log(f"[{name}] {result}")
            break
    log("파이프라인 완료")

def status():
    st = load()
    for s in STEPS:
        e = st["steps"][s["name"]]
        at = (time.strftime("%H:%M:%S", time.localtime(e["execute_at"])) if e["execute_at"] else "-")
        print(f"{s['name']:9} {e['status']:10} 시도 {e['attempts']}  execute_at {at}  [{s['app']}]")

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--real", action="append", default=[], metavar="STEP"); r.add_argument("--work", default=WORK)
    r.add_argument("--downloads", default=DOWNLOADS); r.add_argument("--expect", type=int, default=0, help="download 단계가 기다릴 영상 개수")
    r.add_argument("--timeout", type=int, default=TIMEOUT, help="download 대기 제한(초)")
    r.add_argument("--cuts", default="1", help="flow 단계가 만들 컷 번호 (예: 1,2 또는 1-15)"); r.add_argument("--parallel", type=int, default=1, help="flow: 동시에 생성해 둘 컷 수 (크레딧 총량은 동일)"); r.add_argument("--dry-run", action="store_true", help="flow: 생성 직전까지만(크레딧 미사용)"); r.add_argument("--limit", action="append", default=[], metavar="STEP=SEC|ask")
    sub.add_parser("status"); sub.add_parser("reset")
    c = sub.add_parser("cmd"); c.add_argument("value", choices=["PROCEED", "SKIP", "NONE"])
    a = ap.parse_args()
    if a.cmd == "run":
        inject = dict(x.split("=", 1) for x in a.limit)
        REAL.update(a.real); globals()["WORK"] = os.path.abspath(a.work)
        cuts = []
        for part in a.cuts.split(","):
            lo, _, hi = part.partition("-"); cuts += range(int(lo), int(hi or lo) + 1)
        globals().update(CUTS=cuts, DRY=a.dry_run, PARALLEL=a.parallel)
        globals().update(DOWNLOADS=os.path.expanduser(a.downloads), EXPECT=a.expect, TIMEOUT=a.timeout)
        if "download" in REAL and a.expect < 1:
            sys.exit("--real download 에는 --expect N(기다릴 영상 개수)이 필요합니다")
        try: run(inject)
        except KeyboardInterrupt: print("\n중단됨. 같은 명령으로 이어서 실행됩니다.")
    elif a.cmd == "status": status()
    elif a.cmd == "cmd": send_command(a.value)
    elif a.cmd == "reset":
        for f in (STATE, CMD):
            if os.path.exists(f): os.remove(f)
        print("초기화됨")

if __name__ == "__main__":
    main()

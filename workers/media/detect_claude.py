#!/usr/bin/env python3
"""Claude Desktop 리밋/용량 오류 감지 프로토타입 (표준 라이브러리만 사용).

접근성(AX) API로 Claude 창의 텍스트를 읽어 패턴과 매칭한다.
화면에는 아무것도 하지 않는다(읽기 전용). 텍스트는 로컬 출력에만 쓴다.

사용:
  python3 detect_claude.py --dump        # 창의 텍스트/버튼 전부 출력 (패턴 찾기용)
  python3 detect_claude.py               # 1회 감지 후 상태 출력
  python3 detect_claude.py --watch 5     # 5초마다 감지 (상태 변할 때만 출력)

필요 권한: 시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용 > 실행하는 터미널
"""
import argparse, json, plistlib, re, subprocess, sys, time

APP = "Claude"

# status -> 정규식 (대소문자 무시). --dump 결과를 보고 실제 문구로 다듬는다.
PATTERNS = {
    "WAIT_LIMIT": [
        r"usage limit", r"limit reached", r"reached your .*limit",
        r"resets? (at|in)\s", r"message limit", r"사용량.*한도", r"한도.*도달",
    ],
    "CAPACITY_ERROR": [
        r"capacity", r"overloaded", r"high demand", r"try again later",
        r"용량", r"수요가 많",
    ],
}

# AX 트리 수집: role|텍스트 한 줄씩. Electron은 접근성을 켜야 트리가 노출된다.
SCRIPT = r'''
on run argv
  set appName to item 1 of argv
  tell application "System Events"
    if not (exists process appName) then return "ERR:not_running"
    tell process appName
      try
        set value of attribute "AXManualAccessibility" to true
      end try
      if (count of windows) is 0 then return "ERR:no_window"
      set out to {}
      try
        set els to entire contents of window 1
      on error
        return "ERR:ax_denied"
      end try
      repeat with e in els
        try
          set r to role of e as text
          set t to ""
          if r is in {"AXStaticText", "AXTextField", "AXTextArea"} then
            try
              set t to value of e as text
            end try
          end if
          if t is "" or t is "missing value" then
            try
              set t to (title of e as text)
            end try
          end if
          if (t is "" or t is "missing value") then
            try
              set t to (description of e as text)
            end try
          end if
          if t is not "" and t is not "missing value" then set end of out to r & "|" & t
        end try
      end repeat
      set AppleScript's text item delimiters to linefeed
      return out as text
    end tell
  end tell
end run
'''

def read_ax(timeout=60):
    p = subprocess.run(["osascript", "-e", SCRIPT, APP],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "osascript failed")
    out = p.stdout.strip()
    if out.startswith("ERR:"):
        raise RuntimeError(out)
    items = []
    for line in out.splitlines():
        role, _, text = line.partition("|")
        items.append((role, text.strip()))
    return items

def screen_locked():
    """화면 잠금 여부. 잠기면 입력이 잠금 화면으로 가서 앱을 제어할 수 없다."""
    p = subprocess.run(["ioreg", "-n", "Root", "-d1", "-a"], capture_output=True)
    d = plistlib.loads(p.stdout)
    if d.get("IOConsoleLocked"):
        return True
    return any(u.get("CGSSessionScreenIsLocked") for u in d.get("IOConsoleUsers") or [])

def display_count():
    """연결된 디스플레이 수 (더미 플러그도 1개로 잡힌다). 0이면 클릭/OCR 불안정."""
    p = subprocess.run(["system_profiler", "SPDisplaysDataType", "-json"],
                       capture_output=True, text=True)
    gpus = json.loads(p.stdout).get("SPDisplaysDataType", [])
    return sum(len(g.get("spdisplays_ndrvs", [])) for g in gpus)

def env_state():
    """재개 가능 여부를 판단하는 환경 정보."""
    locked, displays = screen_locked(), display_count()
    reason = "locked" if locked else "no_display" if displays == 0 else None
    return {"locked": locked, "displays": displays,
            "can_resume": reason is None, "blocked_reason": reason}

def classify(items):
    """(status, 매칭된 문구 목록). 입력창(AXTextArea)은 사용자 타이핑이라 제외."""
    hits = []
    for status, pats in PATTERNS.items():
        for role, text in items:
            if role == "AXTextArea":
                continue
            for pat in pats:
                if re.search(pat, text, re.I):
                    hits.append((status, text[:120]))
                    break
    if not hits:
        return "RUNNING", []
    order = list(PATTERNS)  # 먼저 정의된 status 우선
    hits.sort(key=lambda h: order.index(h[0]))
    return hits[0][0], hits

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", action="store_true", help="수집한 텍스트 전부 출력")
    ap.add_argument("--watch", type=float, metavar="SEC", help="주기적으로 감지")
    a = ap.parse_args()

    def once():
        items = read_ax()
        if a.dump:
            for role, text in items:
                print(f"{role:14} {text[:200]}")
            print(f"-- {len(items)} items", file=sys.stderr)
        return classify(items)

    last = None
    while True:
        try:
            status, hits = once()
            state = {"app": "claude_desktop", "status": status, **env_state()}
        except Exception as e:
            status, hits = "UNKNOWN", []
            state = {"app": "claude_desktop", "status": "UNKNOWN", "error": str(e)}
            try:
                state.update(env_state())
            except Exception:
                pass
        if not a.watch or state != last:
            print(json.dumps(state, ensure_ascii=False),
                  *[f"\n  match[{s}]: {t}" for s, t in hits])
        last = state
        if not a.watch:
            break
        time.sleep(a.watch)

if __name__ == "__main__":
    main()

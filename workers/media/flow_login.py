#!/usr/bin/env python3
"""Flow 자동화용 Chrome 프로필에 Google 로그인을 한 번 해 두는 도우미.

창이 열리면 직접 로그인하세요(비밀번호는 이 스크립트가 다루지 않습니다).
Flow 홈이 보이면 자동으로 감지해 창을 닫고 프로필(~/.media-worker/flow-profile)에 세션이 저장됩니다.
"""
import os, sys, time
from playwright.sync_api import sync_playwright
from ui import label

PROFILE = os.path.expanduser("~/.media-worker/flow-profile")

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(
        PROFILE, channel="chrome", headless=False, viewport=None,
        ignore_default_args=["--enable-automation"],
        args=["--disable-blink-features=AutomationControlled"])
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://flow.google.com/")
    print("로그인 창이 열렸습니다. 로그인 후 Flow 홈이 보이면 자동으로 종료됩니다.", flush=True)
    deadline = time.time() + 600
    while time.time() < deadline:
        try:
            # 로그아웃 상태의 홈에도 입력창이 있으므로, 계정 버튼("Google 계정: 이름 (이메일)")이 보여야 로그인 완료
            if page.url.startswith("https://flow.google.com/") and page.get_by_role("button", name=label("google_account")).count() > 0:
                time.sleep(2); print("로그인 확인됨. 프로필 저장 완료."); break
        except Exception:
            pass
        time.sleep(1)
    else:
        print("시간 초과", file=sys.stderr)
    ctx.close()

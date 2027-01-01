"""flow 단계 실제 구현: Playwright로 Google Flow에서 '프레임 -> 영상' 장면을 만든다.

작업 폴더(예: videos/M01-2/)의 구조:
  frames/cutNN.png      시작 프레임
  veo-prompts.md        '### Cut NN | Start Frame: cutNN.png | Output: cutNN.mp4' 뒤에 프롬프트 한 단락
  clips/                결과 영상 저장 위치 (download 단계)

로그인: 한 번 `python flow_login.py`로 프로필(~/.media-worker/flow-profile)에 로그인해 둔다.
주의: Escape 키는 장면 편집기를 닫으므로 쓰지 않는다.
"""
import json, os, re, time
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
from ui import label

PROFILE = os.path.expanduser("~/.media-worker/flow-profile")
HOME = "https://flow.google.com/"


class FlowError(RuntimeError):
    pass


class FlowCreditError(FlowError):
    """Flow 크레딧 소진. 기다려도 풀리지 않으므로(월 재설정/충전 필요) 재시도·대기 없이 종료해야 한다."""


CREDIT_TEXT = re.compile(r"크레딧이 부족|크레딧이 모두|크레딧을 모두|insufficient credits|out of credits|not enough credits", re.I)


def _credit_check(pg):
    try:
        body = pg.locator("body").inner_text(timeout=5000)
    except Exception:
        return
    m = CREDIT_TEXT.search(body)
    if m:
        raise FlowCreditError("Flow 크레딧이 소진되었습니다 (월 재설정 또는 충전 후 같은 명령으로 다시 실행하면 이어서 진행)")


def parse_prompts(md_path):
    """veo-prompts.md -> {1: {'frame': 'cut01.png', 'out': 'cut01.mp4', 'prompt': '...'}, ...}"""
    text = open(md_path, encoding="utf-8").read()
    pat = re.compile(r"^### Cut (\d+) \| Start Frame: (\S+) \| Output: (\S+)\s*\n(.+?)(?=\n###|\n---|\Z)", re.S | re.M)
    out = {}
    for m in pat.finditer(text):
        out[int(m.group(1))] = {"frame": m.group(2), "out": m.group(3), "prompt": " ".join(m.group(4).split())}
    return out


def launch(p, headless=False):
    return p.chromium.launch_persistent_context(
        PROFILE, channel="chrome", headless=headless, viewport={"width": 1400, "height": 850},
        chromium_sandbox=True, ignore_default_args=["--enable-automation"],
        args=["--disable-blink-features=AutomationControlled"])


def ensure_login(pg):
    pg.goto(HOME); pg.wait_for_load_state("domcontentloaded")
    try:
        pg.get_by_role("button", name=re.compile(re.escape(label("google_account")))).wait_for(timeout=15000)
    except PWTimeout:
        raise FlowError("Flow에 로그인되어 있지 않습니다. `python flow_login.py`로 로그인하세요.")


def ensure_project(pg, state_path, title):
    """저장된 프로젝트 URL을 열고, 없으면 새로 만든다."""
    st = json.load(open(state_path)) if os.path.exists(state_path) else {}
    if st.get("project_url"):
        pg.goto(st["project_url"]); pg.wait_for_load_state("domcontentloaded")
        return st["project_url"]
    pg.goto(HOME); pg.get_by_role("tab").nth(1).click()
    pg.get_by_role("button", name=label("new_project")).click()
    pg.wait_for_url(re.compile(r"/project/[0-9a-f-]+$"), timeout=30000)
    st["project_url"] = pg.url
    json.dump(st, open(state_path, "w"))
    return pg.url


def shot(pg, shots, name):
    if shots:
        os.makedirs(shots, exist_ok=True)
        pg.screenshot(path=os.path.join(shots, name + ".png"))


TILE = label("image_tile")   # 라이브러리 이미지 타일의 alt (파일명은 DOM에 없음). 최신 업로드가 맨 앞.


def _open_image(pg, project_url, frame_path, upload=True):
    """프로젝트 라이브러리에서 프레임 이미지를 연다. upload=True면 먼저 업로드해 맨 앞 타일로 만든다.
    upload=False는 이미 올려 둔 가장 최근 이미지를 그대로 쓴다(재실행/시험용)."""
    pg.goto(project_url); pg.wait_for_load_state("domcontentloaded")
    tiles = pg.get_by_role("img", name=TILE)
    time.sleep(3)
    before = tiles.count()
    n_videos = pg.get_by_role("img", name=VIDEO_TILE).count()
    if upload:
        pg.get_by_role("button", name=label("add_media")).click()
        with pg.expect_file_chooser() as fc:
            pg.get_by_role("menuitem", name=label("upload")).click()
        fc.value.set_files(frame_path)
        for _ in range(60):
            if tiles.count() > before:
                break
            time.sleep(1)
        else:
            raise FlowError("업로드 후 새 이미지 타일이 나타나지 않았습니다")
    elif before == 0:
        raise FlowError("라이브러리에 이미지가 없습니다 (upload=True 필요)")
    tiles.first.click()
    pg.get_by_role("button", name=label("animate")).first.wait_for(timeout=20000)
    return n_videos


def _set_duration(pg, seconds):
    """길이 슬라이더를 키보드로 맞춘다 (Escape 금지: 편집기가 닫힘)."""
    sl = pg.get_by_role("slider").first
    sl.focus()
    for _ in range(40):
        text = pg.locator("body").inner_text()
        cur = int(re.search(label("seconds_re"), text[text.index(label("duration")):][:20]).group(1))
        if cur == seconds:
            return
        pg.keyboard.press("ArrowLeft" if cur > seconds else "ArrowRight"); time.sleep(0.2)
    raise FlowError(f"길이를 {seconds}초로 맞추지 못했습니다")


def generate_cut(pg, project_url, frame_path, prompt, out_path, shots=None, dry_run=False, upload=True,
                 seconds=4, res="720p", max_credits=30, timeout=900, resume_url=None, on_started=None, start_only=False, on_rejected=None):
    """프레임 1개 -> 영상 생성 -> out_path로 다운로드. dry_run이면 '생성 시작' 직전에 멈춘다."""
    if resume_url:                     # 이미 생성이 시작된 장면: 다시 만들지 않고 결과만 기다린다
        pg.goto(resume_url); pg.wait_for_load_state("domcontentloaded")
        return _wait_done(pg, project_url, shots, timeout, None, prompt, None)
    n_videos = _open_image(pg, project_url, frame_path, upload)
    _credit_check(pg)                  # 크레딧이 없으면 시작하지 않고 바로 종료
    pg.get_by_role("button", name=label("animate")).first.click()
    box = pg.get_by_role("textbox", name=label("motion_box"))
    try:
        box.wait_for(timeout=15000)
    except Exception:                  # 업로드 직후 전환이 늦으면 한 번 더 누르고 오래 기다린다
        time.sleep(3)
        pg.get_by_role("button", name=label("animate")).first.click()
        box.wait_for(timeout=40000)
    box.click(); box.fill(prompt)
    # 설정: 9:16 / 해상도 / 길이
    pg.get_by_role("button", name=label("settings")).click(); time.sleep(1)
    pg.get_by_role("radio", name=re.compile("9:16")).click()
    pg.get_by_role("radio", name=re.compile(res)).click()
    _set_duration(pg, seconds)
    body = pg.locator("body").inner_text()
    m = re.search(label("credits_re"), body)
    credits = int(m.group(1)) if m else None
    shot(pg, shots, "1-settings")
    if credits is None or credits > max_credits:
        raise FlowError(f"크레딧 확인 불가/초과: {credits} (상한 {max_credits})")
    pg.get_by_role("button", name=label("settings")).click(); time.sleep(0.8)   # 팝오버 닫기
    shot(pg, shots, "2-ready")
    if dry_run:
        return {"credits": credits, "dry_run": True}
    go = pg.get_by_role("button", name=label("start"))
    if go.is_disabled():
        raise FlowError("생성 시작 버튼이 비활성화되어 있습니다")
    pre = pg.url
    go.click()
    shot(pg, shots, "3-started")
    if start_only:
        # 생성 요청이 접수되면 Flow가 편집 화면을 떠나 프로젝트 라이브러리로 돌아간다(생성 중 타일은 알트가 달라 셀 수 없음).
        for _ in range(45):
            if "/edit/" not in pg.url:
                break
            time.sleep(1)
        else:
            shot(pg, shots, "not-started")
            raise FlowError("생성 요청이 접수되지 않았습니다 (편집 화면에서 벗어나지 않음)")
        # 여기부터는 '제출됨'으로 본다. 라이브러리 타일 수로는 등록을 판정할 수 없어(목록이 보이는 만큼만 그려짐)
        # 성공한 생성을 실패로 보고 다시 만들어 크레딧이 낭비됐었다. 먼저 기록하고, 결과는 수집 단계에서 확인한다.
        if on_started:
            on_started(project_url)
        time.sleep(20)                 # 요청이 서버에 닿기 전에 페이지를 이동하면 취소된다
        pg.goto(project_url); pg.wait_for_load_state("domcontentloaded"); time.sleep(5)
        try:
            _credit_check(pg)
        except FlowCreditError:
            if on_rejected:
                on_rejected()
            raise
        return {"credits": credits, "started": True}
    for _ in range(60):                # 생성이 시작되면 URL이 새 장면으로 바뀐다 -> 기록해 두고 재실행 시 이어받기
        if pg.url != pre:
            break
        time.sleep(1)
    if on_started:
        on_started(pg.url)
    return _wait_done(pg, project_url, shots, timeout, credits, prompt, n_videos)


VIDEO_TILE = label("video_tile")


def _norm(t):
    return " ".join(t.split())


def _dlog(msg):
    """대기 루프 진단 로그 (FLOW_DEBUG_LOG 경로가 설정된 경우만)."""
    p = os.environ.get("FLOW_DEBUG_LOG")
    if p:
        with open(p, "a") as fh:
            fh.write(time.strftime("%H:%M:%S ") + msg + "\n")


def _all_tiles(pg, n):
    """영상 타일이 n개 모두 잡히는 화면을 돌려준다. 썸네일 하나가 목록에서 빠진 채 열리면 순번이 밀려 그 영상을
    영영 확인하지 않으므로, 마우스를 치우고 새로 연다."""
    tiles = pg.get_by_role("img", name=VIDEO_TILE)
    for _ in range(4):
        pg.mouse.move(0, 0)
        for _ in range(4):
            if tiles.count() >= n:
                return tiles
            time.sleep(1)
        pg.reload(); pg.wait_for_load_state("domcontentloaded"); time.sleep(3)
    return tiles


def _find_ready(pg, project_url, shots, prompt, seconds=4):
    """라이브러리를 한 번 훑어, 이 컷의 프롬프트와 일치하고 재생 가능한 영상이 있으면 그 페이지를 열어 둔 채 URL을 반환."""
    key = _norm(prompt)[56:116]          # 모든 프롬프트가 같은 문구로 시작하므로 컷마다 다른 중간 부분을 쓴다
    pg.goto(project_url); pg.wait_for_load_state("domcontentloaded"); time.sleep(4)
    txt = pg.locator("body").inner_text()
    tiles = pg.get_by_role("img", name=VIDEO_TILE)
    n = tiles.count()
    _dlog(f"sweep: 영상 타일 {n}개, key={key[:30]!r}")
    for i in range(min(n, 8)):                   # 최신 것부터 여러 개를 확인 (여러 컷이 동시에 진행될 수 있음)
        pg.goto(project_url) if i else None
        if i:
            pg.wait_for_load_state("domcontentloaded"); time.sleep(3)
        tiles = _all_tiles(pg, n)
        if i >= tiles.count():
            break
        tiles.nth(i).click(); time.sleep(3)
        for _ in range(12):          # 프롬프트 기록은 늦게 뜬다. 뜨기 전에 읽으면 내 영상을 못 알아보고 계속 다시 훑는다
            body = _norm(pg.locator("body").inner_text())
            if key in body or re.search(r"Cut \d+\. ", body):
                break
            time.sleep(1)
        play = pg.get_by_role("button", name=label("play"), exact=True)
        _dlog(f"  tile {i}: key일치={key in body} 길이4초={label('total_time').format(seconds) in body} 재생버튼={play.count()}")
        if (key in body and label("total_time").format(seconds) in body and play.count() > 0 and play.first.is_enabled(timeout=1000)
                and pg.get_by_role("button", name=label("save_frame")).count() > 0):
            shot(pg, shots, "4-done")
            return pg.url
    if n == 0 and re.search(label("generation_error_re"), txt, re.I):
        shot(pg, shots, "err")
        raise FlowError("생성 중 오류/한도 문구 감지: " + next(l for l in txt.splitlines() if re.search(label("generation_error_re"), l, re.I)))
    return None


def _wait_done(pg, project_url, shots, timeout, credits, prompt, n_videos_before=None, start_grace=150):
    deadline = time.time() + timeout
    while time.time() < deadline:
        url = _find_ready(pg, project_url, shots, prompt)
        if url:
            return {"credits": credits, "url": url}
        time.sleep(20)
    shot(pg, shots, "timeout")
    raise FlowError("생성 대기 시간 초과")


def download_clip(pg, scene_url, out_path, timeout=120):
    """생성된 장면 페이지에서 720p 원본 크기로 다운로드해 out_path에 저장한다 (추가 크레딧 없음)."""
    if pg.url != scene_url:
        pg.goto(scene_url); pg.wait_for_load_state("domcontentloaded")
    pg.get_by_role("button", name=label("play"), exact=True).wait_for(timeout=30000)
    pg.get_by_role("button", name=label("download_media")).click()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with pg.expect_download(timeout=timeout * 1000) as dl:
        pg.get_by_text(label("original_size"), exact=True).click()
    dl.value.save_as(out_path)
    return out_path


LIMIT_TEXT = re.compile(r"한도|할당량|사용량|용량|quota|limit|capacity", re.I)


def run_flow(work, cuts, project_title="media-worker", dry_run=False, max_credits=30, shots=None, limit_exc=None, log=print, parallel=1):
    """work/frames/cutNN.png + work/veo-prompts.md -> work/clips/cutNN.mp4 (이미 있으면 건너뜀).
    parallel>1이면 최대 parallel개 컷의 생성을 먼저 시작해 두고, 완료되는 순서(시작 순서)대로 받는다.
    리밋/용량 문구가 감지되면 limit_exc(reset_in)을 발생시켜 오케스트레이터가 대기하게 한다."""
    prompts = parse_prompts(os.path.join(work, "veo-prompts.md"))
    todo = [n for n in cuts if not os.path.exists(os.path.join(work, "clips", f"cut{n:02d}.mp4"))]
    if not todo:
        return f"모든 컷이 이미 있음 ({len(cuts)}개)"
    missing = [n for n in todo if n not in prompts or not os.path.exists(os.path.join(work, "frames", prompts[n]["frame"]))]
    if missing:
        raise FlowError(f"프롬프트/프레임 없음: cut {missing}")
    sp = os.path.join(work, ".flow_state.json")

    def _st():
        return json.load(open(sp)) if os.path.exists(sp) else {}

    def _put(n, url):
        st = _st(); st.setdefault("cuts", {})[str(n)] = url; json.dump(st, open(sp, "w"))

    def _drop(*ns):
        st = _st()
        for n in ns:
            st.get("cuts", {}).pop(str(n), None)
        json.dump(st, open(sp, "w"))

    done = []
    with sync_playwright() as p:
        ctx = launch(p)
        try:
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            ensure_login(pg)
            proj = ensure_project(pg, sp, project_title)

            def guarded(n, fn):
                try:
                    return fn()
                except FlowCreditError:
                    raise
                except FlowError as e:
                    if limit_exc and LIMIT_TEXT.search(str(e)):
                        from steps_merge import parse_reset
                        raise limit_exc(parse_reset(str(e)))
                    raise

            def start(n):
                c = prompts[n]
                log(f"  cut{n:02d}: 업로드 + 생성 시작")
                r = guarded(n, lambda: generate_cut(pg, proj, os.path.join(work, "frames", c["frame"]), c["prompt"],
                                                    os.path.join(work, "clips", c["out"]), shots=shots, dry_run=dry_run,
                                                    max_credits=max_credits, on_started=lambda u: _put(n, u), start_only=True,
                                                    on_rejected=lambda: _drop(n)))
                if dry_run:
                    log(f"  cut{n:02d}: 드라이런 OK ({r['credits']} 크레딧)"); done.append(n)
                return r

            def collect(n):
                c = prompts[n]
                log(f"  cut{n:02d}: 완료 대기/다운로드")
                r = guarded(n, lambda: generate_cut(pg, proj, os.path.join(work, "frames", c["frame"]), c["prompt"],
                                                    os.path.join(work, "clips", c["out"]), shots=shots, resume_url=proj))
                download_clip(pg, r["url"], os.path.join(work, "clips", c["out"]))
                st = _st(); st.get("cuts", {}).pop(str(n), None); json.dump(st, open(sp, "w"))
                log(f"  cut{n:02d}: 완료"); done.append(n)

            def try_collect(n):
                """한 번만 확인해서 끝났으면 받는다. 반환: 받았으면 True."""
                c = prompts[n]
                url = guarded(n, lambda: _find_ready(pg, proj, shots, c["prompt"]))
                if not url:
                    return False
                download_clip(pg, url, os.path.join(work, "clips", c["out"]))
                st = _st(); st.get("cuts", {}).pop(str(n), None); json.dump(st, open(sp, "w"))
                log(f"  cut{n:02d}: 다운로드 완료"); done.append(n)
                return True

            def sweep(inflight):
                for n in list(inflight):
                    if try_collect(n):
                        inflight.remove(n)

            inflight = []
            for n in todo:
                if str(n) in _st().get("cuts", {}):          # 이미 시작된 컷: 수집만
                    log(f"  cut{n:02d}: 이전에 시작됨 -> 수집 대기"); inflight.append(n); continue
                sweep(inflight)                              # 끝난 컷은 바로 받는다
                t0 = time.time()
                last_beat = 0
                while not dry_run and len(inflight) >= parallel:
                    time.sleep(15); sweep(inflight)
                    if inflight and time.time() - last_beat > 60:
                        last_beat = time.time()
                        log(f"  ... 생성 대기 중: cut {inflight} ({int((time.time() - t0) / 60)}분 경과)")
                    if time.time() - t0 > 1500:
                        _drop(*inflight)     # 이만큼 안 나오면 등록되지 않은 것으로 보고 다음 실행에서 다시 만든다
                        raise FlowError("진행 중인 컷이 끝나지 않습니다 (대기 시간 초과)")
                start(n)
                if not dry_run:
                    inflight.append(n)
            t0 = time.time()
            last_beat = 0
            while inflight:
                sweep(inflight)
                if inflight and time.time() - last_beat > 60:
                    last_beat = time.time()
                    log(f"  ... 생성 대기 중: cut {inflight} ({int((time.time() - t0) / 60)}분 경과)")
                if inflight:
                    if time.time() - t0 > 2400:
                        _drop(*inflight)
                        raise FlowError("생성 대기 시간 초과: cut " + str(inflight))
                    time.sleep(20)
        finally:
            ctx.close()
    return f"flow {'드라이런' if dry_run else '생성'} {len(done)}개: cut {done}"

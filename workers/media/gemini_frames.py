#!/usr/bin/env python3
"""키프레임 문서(keyframes.md) -> Gemini 웹에서 프레임 이미지 생성 -> <에피소드>/frames/cutNN.png

- 에피소드 하나당 Gemini 채팅 하나를 계속 쓴다 (채팅 URL을 .produce_state.json 에 저장해 이어간다).
- 컷 하나의 실패는 CutFailed(cut) 로 알린다. 재시도 횟수는 호출한 쪽(produce.py)이 센다.
- 한도/용량 오류는 LimitError: 재시도해도 소용없으므로 바로 종료해야 한다.
"""
import os, re, json, time, hashlib, subprocess
import paths
from ui import label

PROFILE = os.path.expanduser("~/.media-worker/flow-profile")
# 키프레임 문서에서 이 토큰이 쓰이면 해당 캐릭터 시트를 레퍼런스로 올린다
ERROR_PATTERNS = ("encountering an error", "encountered an error", "hard time fulfilling", "can't generate that image", "image generation isn't available", "help you with something else", "wasn't able to generate", "unable to generate the image", "tool call limit", "오류가 발생했", "문제가 발생했")


class LimitError(Exception):
    pass


class CutFailed(Exception):
    def __init__(self, cut, reason):
        super().__init__(f"컷 {cut}: {reason}")
        self.cut, self.reason = cut, reason


def parse_keyframes(path):
    """{컷번호: {"prompt": 영문 프롬프트, "ref": 레퍼런스 파일 또는 None}}"""
    t = open(path, encoding="utf-8").read()
    out = {}
    refs = paths.settings()["characters"]        # token name -> file in characters/
    m = re.search(r"```\n(STYLE.*?)```", t, re.S)
    if m:                                    # 형식 A (M02-1): 공통 토큰 블록 + '## Cut N.' + **Keyframe** 코드블록
        tok = {}
        for line in m.group(1).split("\n"):
            if "=" in line and line.strip():
                k, v = line.split("=", 1)
                tok[k.strip()] = v.strip().rstrip(",")
        if "FRACTION_TOKENS" in tok:
            tok.setdefault("FRACTION_SOLDIERS", tok["FRACTION_TOKENS"])
        for mm in re.finditer(r"## (?:Cut|컷) (\d+)\..*?\*\*Keyframe\*\*\n```\n(.*?)\n```", t, re.S):
            p, ref = mm.group(2), None
            for k, sheet in refs.items():
                if "{" + k + "}" in p and k in tok:
                    ref = sheet
            for k, v in tok.items():
                p = p.replace("{" + k + "}", v)
            out[int(mm.group(1))] = {"prompt": p, "ref": ref}
    else:                                    # 형식 B (M01-4): '### cutNN.png (Reference: x.png)' + 한 줄 프롬프트
        for mm in re.finditer(r"### cut(\d+)\.png(?: \(([^)]*)\))?\n([^\n]+)", t):
            note = mm.group(2) or ""
            ref = note.split("Reference:", 1)[1].strip() if "Reference:" in note else None
            out[int(mm.group(1))] = {"prompt": mm.group(3), "ref": ref}
    if not out:
        raise RuntimeError(f"키프레임 프롬프트를 찾지 못했습니다: {path} (지원 형식: '## Cut N.' + Keyframe 블록, 또는 '### cutNN.png' + 한 줄)")
    suffix = " Vertical 9:16 portrait image, leave the top third of the frame calm and uncluttered."
    for v in out.values():
        if "9:16" not in v["prompt"][-120:]:
            v["prompt"] += suffix
    return out


def png_size(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    w, h = r.stdout.strip().split(",")[:2]
    return int(w), int(h)


def validate_frame(path, others):
    """9:16 세로, 충분한 해상도, 다른 컷과 동일한 파일이 아닐 것. 실패 시 이유 문자열, 통과 시 None."""
    if not os.path.exists(path) or os.path.getsize(path) < 50_000:
        return "파일이 없거나 너무 작음"
    try:
        w, h = png_size(path)
    except Exception as e:
        return f"이미지를 읽지 못함: {e}"
    if w < 720 or abs(h / w - 16 / 9) > 0.04:
        return f"비율/해상도 불량 {w}x{h}"
    d = hashlib.md5(open(path, "rb").read()).hexdigest()
    for o in others:
        if o != path and os.path.exists(o) and hashlib.md5(open(o, "rb").read()).hexdigest() == d:
            return f"{os.path.basename(o)} 와 동일한 파일"
    return None


def _big(pg):
    out = []
    for i in pg.locator("img").all():
        b = i.bounding_box() or {}
        if b.get("width", 0) > 300 and b.get("height", 0) > 300:
            out.append(i)
    return out


def _body(pg):
    try:
        return pg.inner_text("body")
    except Exception:
        return ""


def _error_count(pg):
    """화면의 오류 응답 문구 수. 같은 채팅에 남은 이전 오류를 새 오류로 보지 않도록, 전송 전보다 늘었는지로 판정한다."""
    txt = _body(pg).lower()
    return sum(txt.count(p) for p in ERROR_PATTERNS)


def _image_mode(pg):
    """이미지 만들기 모드를 켠다. 이미 켜져 있으면 손대지 않는다 (메뉴를 다시 누르면 꺼진다). 켜지지 않으면 오류."""
    on = pg.get_by_role("button", name=label("image_deselect"))
    if on.count():
        return
    pg.get_by_role("button", name=label("upload_tools")).first.click(); pg.wait_for_timeout(900)
    pg.locator(f"text={label('create_image')} >> visible=true").first.click(); pg.wait_for_timeout(1200)
    on.first.wait_for(timeout=15000)


def _one(pg, ep, cut, spec, dest, log, new_chat=False):
    prompt, ref = spec["prompt"], spec["ref"]
    if new_chat or not ep.get("chat_url"):
        pg.goto("https://gemini.google.com/app", wait_until="domcontentloaded"); pg.wait_for_timeout(4500)
        _image_mode(pg)
        first = True
    else:
        pg.goto(ep["chat_url"], wait_until="domcontentloaded"); pg.wait_for_timeout(6000)
        first = False
    tb = pg.get_by_role("textbox").first; tb.click(); pg.keyboard.press("Meta+a"); pg.keyboard.press("Backspace")
    n0 = len(_big(pg))
    if ref:
        refp = ref if os.path.isabs(ref) else paths.flow_root() + "characters/" + ref
        pg.get_by_role("button", name=label("upload_tools")).first.click(); pg.wait_for_timeout(900)
        with pg.expect_file_chooser() as fc:
            pg.locator(f"text={label('upload_files')} >> visible=true").first.click()
        fc.value.set_files(refp); pg.wait_for_timeout(4000)
    _image_mode(pg)     # 업로드/이어 보내기 뒤에도 켜져 있는지 전송 직전에 확인
    pre = "" if first else "Next image in this same chat, same art style. "
    if ref:
        pre += "Use the attached character sheet as the exact reference for the character's face, costume and proportions. "
    tb = pg.get_by_role("textbox").first; tb.click(); pg.keyboard.insert_text(pre + prompt); pg.wait_for_timeout(700)
    n_err = 0 if first else _error_count(pg)
    pg.keyboard.press("Enter")
    t0 = time.time()
    if first:       # 새 채팅: 이미지 모드 갤러리(큰 이미지 다수)가 있으므로, 대화 화면(URL 변경)으로 넘어간 뒤부터 센다
        for _ in range(30):
            pg.wait_for_timeout(2000)
            if re.search(r"/app/[0-9a-f]{8,}", pg.url):
                break
        else:
            raise CutFailed(cut, "프롬프트 전송 후 대화 화면으로 넘어가지 않음")
        ep["chat_url"] = pg.url
        if pg.url not in ep.setdefault("chats", []):
            ep["chats"].append(pg.url)          # 삭제 대상: 파이프라인이 만든 채팅만
        n0 = 0
    while time.time() - t0 < 600:   # 느린 날에는 4분을 넘겨 나온다
        pg.wait_for_timeout(5000)
        if len(_big(pg)) > n0:
            break
        txt = _body(pg).lower()[-900:]      # 사이드바(앞쪽)가 아니라 응답/입력창 쪽 텍스트만 본다
        if any(p in txt for p in ("한도에 도달", "이미지 생성 한도", "image generation limit", "reached your limit", "quota")):
            raise LimitError("Gemini 이미지 생성 한도에 도달한 것으로 보입니다")
        if _error_count(pg) > n_err:
            raise CutFailed(cut, "Gemini가 오류 응답을 반환")
    else:
        raise CutFailed(cut, "600초 안에 이미지가 생성되지 않음")
    pg.wait_for_timeout(4000)
    ep["chat_url"] = pg.url
    im = _big(pg)[-1]; im.scroll_into_view_if_needed(); im.hover(); pg.wait_for_timeout(600)
    b = im.bounding_box(); pg.mouse.click(b["x"] + b["width"] - 18, b["y"] + 18); pg.wait_for_timeout(1000)
    with pg.expect_download(timeout=60000) as d:
        pg.locator(f"text={label('download')} >> visible=true").first.click()
    d.value.save_as(dest)


def generate_frames(ep_dir, cuts, ep_state, log, new_chat_cuts=()):
    """cuts 중 frames/cutNN.png 가 없거나 검증에 실패하는 컷만 생성. 실패하면 CutFailed / LimitError."""
    from playwright.sync_api import sync_playwright
    specs = parse_keyframes(os.path.join(ep_dir, "keyframes.md"))
    fdir = os.path.join(ep_dir, "frames"); os.makedirs(fdir, exist_ok=True)
    allp = [os.path.join(fdir, f"cut{n:02d}.png") for n in sorted(specs)]
    todo = []
    for n in cuts:
        if n not in specs:
            raise CutFailed(n, "keyframes.md 에 이 컷의 프롬프트가 없음")
        p = os.path.join(fdir, f"cut{n:02d}.png")
        if os.path.exists(p) and validate_frame(p, allp) is None:
            continue
        todo.append(n)
    if not todo:
        log("frames: 생성할 컷 없음 (모두 존재/검증 통과)"); return []
    log(f"frames: 생성 대상 컷 {todo}")
    made = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE, channel="chrome", headless=False,
                                                   viewport={"width": 1280, "height": 900}, accept_downloads=True)
        try:
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            for n in todo:
                dest = os.path.join(fdir, f"cut{n:02d}.png")
                tmp = dest + ".part"
                try:
                    _one(pg, ep_state, n, specs[n], tmp, log, new_chat=(n in new_chat_cuts))
                except Exception as e:
                    try:        # 원인을 볼 수 있게 실패한 순간의 화면을 남긴다
                        pg.screenshot(path=os.path.join(ep_dir, f"fail_cut{n:02d}.png"))
                    except Exception:
                        pass
                    if isinstance(e, (LimitError, CutFailed)):
                        raise
                    raise CutFailed(n, f"{type(e).__name__}: {str(e)[:120]}")
                bad = validate_frame(tmp, [x for x in allp if x != dest])
                if bad:
                    os.remove(tmp); raise CutFailed(n, bad)
                os.replace(tmp, dest); made.append(n); log(f"frames: cut{n:02d}.png 저장 ({os.path.getsize(dest)//1024}KB)")
                url = ep_state.get("chat_url")
                if url and url not in ep_state.setdefault("ok_chats", []):
                    ep_state["ok_chats"].append(url)     # 그림을 정상적으로 받은 채팅
            _delete_done(pg, ep_state, log)
        finally:
            ctx.close()
    return made


def delete_chat(pg, url):
    """Gemini 채팅 하나를 삭제한다. 성공 True. (파이프라인이 만든 채팅 URL만 넘길 것)"""
    if not re.search(r"gemini\.google\.com/app/[0-9a-f]{8,}$", url):
        return False
    pg.goto(url, wait_until="domcontentloaded"); pg.wait_for_timeout(6000)
    pg.get_by_role("button", name=label("chat_menu")).first.click(); pg.wait_for_timeout(900)
    pg.locator(f"text={label('delete')} >> visible=true").first.click(); pg.wait_for_timeout(1500)
    # 확인 대화상자의 삭제 버튼
    dlg = pg.locator("mat-dialog-container, [role=dialog]")
    if dlg.count():
        dlg.locator(f"button:has-text('{label('delete')}')").last.click()
    pg.wait_for_timeout(3000)
    pg.goto(url, wait_until="domcontentloaded"); pg.wait_for_timeout(5000)   # 삭제됐다면 첫 화면으로 돌아온다
    return url.rsplit("/", 1)[1] not in pg.url


def _delete_done(pg, ep_state, log):
    """그림을 받은 채팅을 지운다. 삭제에 실패해도 생성 결과는 그대로 두고, 목록에 남겨 다음에 다시 지운다."""
    for u in list(ep_state.get("ok_chats", [])):
        try:
            gone = delete_chat(pg, u)
        except Exception as e:
            gone = False; log(f"frames: 채팅 삭제 오류 {type(e).__name__}: {str(e)[:100]}")
        if not gone:
            log(f"frames: 채팅 삭제 실패 ({u.rsplit('/',1)[1]})"); continue
        log(f"frames: Gemini 채팅 삭제 완료 ({u.rsplit('/',1)[1]})")
        ep_state["ok_chats"].remove(u)
        if u in ep_state.get("chats", []):
            ep_state["chats"].remove(u)
        if ep_state.get("chat_url") == u:
            ep_state.pop("chat_url")


def delete_chats(urls, log):
    from playwright.sync_api import sync_playwright
    done = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE, channel="chrome", headless=False,
                                                   viewport={"width": 1280, "height": 900})
        try:
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            for u in urls:
                try:
                    if delete_chat(pg, u):
                        done.append(u); log(f"frames: Gemini 채팅 삭제 완료 ({u.rsplit('/',1)[1]})")
                    else:
                        log(f"frames: 채팅 삭제 확인 실패 ({u.rsplit('/',1)[1]}) — 수동 삭제 필요")
                except Exception as e:
                    log(f"frames: 채팅 삭제 오류 {type(e).__name__}: {str(e)[:100]}")
        finally:
            ctx.close()
    return done

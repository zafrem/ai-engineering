"""download 단계 실제 구현: 다운로드 폴더를 감시해 새 영상을 work/videos/에 모은다.

- 단계를 처음 시작한 시각(baseline)을 work/.download_baseline에 기록하고, 그 이후에 생긴 영상만 대상으로 한다.
  (이전에 받아 둔 영상이 섞이지 않고, 재시작/리밋 후 재실행해도 기준이 유지된다.)
- 크기가 안정된 파일만 가져온다(.crdownload 등 진행 중 파일 제외).
- 가져온 파일은 work/videos/NN.<ext>로 순번을 붙여 '이동'한다. 이미 모은 개수는 건너뛰고 이어서 센다.
"""
import glob, os, shutil, time

VIDEO_EXT = {".mp4", ".mov", ".webm"}
PARTIAL_EXT = {".crdownload", ".download", ".part", ".tmp", ".opdownload"}
STABLE_SECS = 3          # 크기가 이 시간 동안 변하지 않으면 다운로드 완료로 본다


def _candidates(dl_dir, baseline):
    out = []
    for p in glob.glob(os.path.join(dl_dir, "*")):
        ext = os.path.splitext(p)[1].lower()
        if ext in VIDEO_EXT and os.path.isfile(p) and os.path.getmtime(p) >= baseline:
            out.append(p)
    return sorted(out, key=os.path.getmtime)


def _existing(vdir):
    return sorted(f for f in glob.glob(os.path.join(vdir, "*")) if os.path.splitext(f)[1].lower() in VIDEO_EXT)


def run_download(work, dl_dir, expect, timeout=1800, poll=1.0, log=print):
    vdir = os.path.join(work, "videos"); os.makedirs(vdir, exist_ok=True)
    bfile = os.path.join(work, ".download_baseline")
    if os.path.exists(bfile):
        baseline = float(open(bfile).read())
    else:
        baseline = time.time()
        open(bfile, "w").write(str(baseline))
    sizes, deadline = {}, time.time() + timeout
    while True:
        have = len(_existing(vdir))
        if have >= expect:
            os.remove(bfile)             # 다음 파이프라인 실행을 위해 기준 초기화
            return f"영상 {have}개 모음 -> {vdir}"
        pending = [p for p in _candidates(dl_dir, baseline)]
        now = time.time()
        for p in pending:
            size = os.path.getsize(p)
            prev = sizes.get(p)
            if prev is None or prev[0] != size:
                sizes[p] = (size, now)       # 크기가 바뀌는 중
            elif now - prev[1] >= STABLE_SECS and have < expect:
                dest = os.path.join(vdir, f"{have + 1:02d}{os.path.splitext(p)[1].lower()}")
                shutil.move(p, dest); sizes.pop(p, None); have += 1
                log(f"  [{have}/{expect}] {os.path.basename(p)} -> {os.path.basename(dest)}")
        if now > deadline:
            raise TimeoutError(f"다운로드 대기 시간 초과: {have}/{expect}개 ({dl_dir})")
        print(f"\r[download] 대기 중... {have}/{expect} ", end="", flush=True)
        time.sleep(poll)

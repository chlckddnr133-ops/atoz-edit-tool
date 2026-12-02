# -*- coding: utf-8 -*-
"""아토즈 편집도구 — ① 영상 받기 ② 라이트 만들기 ③ 굽기 ④ 캡컷 빨간색 복구 + 올리기 전 검사 · 용량 진단 · 백업 되살리기"""
import os, sys, json, time, glob, queue, shutil, threading, subprocess, traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import re, hashlib, zipfile, urllib.request

VERSION = "3.9"
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
UPDATE_URL = os.environ.get("ATOZ_UPDATE_URL") or "https://raw.githubusercontent.com/chlckddnr133-ops/atoz-edit-tool/main/"
BACKUP_DIR = os.path.join(HERE, "백업")

if os.name == "nt":      # 검은 창(콘솔)이 번쩍이지 않게
    _Popen = subprocess.Popen
    class _QuietPopen(_Popen):
        def __init__(self, *a, **k):
            k.setdefault("creationflags", 0x08000000); super().__init__(*a, **k)
    subprocess.Popen = _QuietPopen


def _ver(v):
    try: return tuple(int(x) for x in str(v).split("."))
    except Exception: return (0,)


def _sha(b): return hashlib.sha256(b).hexdigest()


def _get(url, timeout=6):
    req = urllib.request.Request(url + ("&" if "?" in url else "?") + "t=" + str(int(time.time())) if url.startswith("http") else url, headers={"Cache-Control": "no-cache", "User-Agent": "atoz-tool"})
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.read()


def self_update():
    """새 버전이 있으면 받아서 바꿔 끼움. 반환: (바뀌었나, 안내 글)"""
    info = json.loads(_get(UPDATE_URL + "version.json").decode("utf-8"))
    if _ver(info.get("version")) <= _ver(VERSION): return False, ""
    new = {}
    for name, sha in info.get("files", {}).items():
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(py|json|txt|bat)", name): raise RuntimeError("이상한 파일 이름: " + name)
        dst = os.path.join(HERE, name)
        if os.path.exists(dst) and _sha(open(dst, "rb").read()) == sha: continue
        b = _get(UPDATE_URL + name, timeout=30)
        if _sha(b) != sha: raise RuntimeError("받은 파일이 깨졌어요: " + name)
        if name.endswith(".py"): compile(b.decode("utf-8"), name, "exec")
        new[name] = b
    if not new: return False, ""
    bdir = os.path.join(BACKUP_DIR, "도구_v" + VERSION); os.makedirs(bdir, exist_ok=True)
    for name, b in new.items():
        dst = os.path.join(HERE, name)
        if os.path.exists(dst): shutil.copy2(dst, os.path.join(bdir, name))
    for name, b in new.items():
        dst = os.path.join(HERE, name); tmp = dst + ".new"
        with open(tmp, "wb") as f: f.write(b)
        os.replace(tmp, dst)
    shutil.rmtree(os.path.join(HERE, "__pycache__"), ignore_errors=True)
    return True, f"v{info['version']} 로 업데이트됐어요. " + str(info.get("notes", ""))
HOME = os.path.expanduser("~")
SEND_DIR = os.path.join(HERE, "클로드에게_보낼것")
PLAN_DIR = os.path.join(HERE, "클로드가_준것")
SET_P = os.path.join(HERE, "settings.json")
NOWIN = dict(creationflags=0x08000000) if os.name == "nt" else {}
PLAN_GLOB = "굽기데이터*.json"
_LOCK = None


def load_set():
    try: return json.load(open(SET_P, encoding="utf-8"))
    except Exception: return {}


def save_set(s):
    try: json.dump(s, open(SET_P, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception: pass


def desktop():
    for d in (os.path.join(HOME, "Desktop"), os.path.join(HOME, "OneDrive", "Desktop"), os.path.join(HOME, "바탕 화면"), os.path.join(HOME, "OneDrive", "바탕 화면")):
        if os.path.isdir(d): return d
    return HOME


SUB_OUT, SUB_SEND, SUB_GOT, SUB_BAKE = "1_캡컷에서_내보낸것", "2_클로드에게_보낼것", "3_클로드가_준것", "4_구운것"


def proj_root(): return os.path.join(desktop(), "포커프로젝트")


def clean_name(name):
    name = (name or "").strip()
    for ch in '\\/:*?"<>|': name = name.replace(ch, "_")
    return name.strip(" .")


def proj_list():
    """작업 폴더 이름들, 최근에 만진 것부터"""
    r = proj_root()
    try: ds = [d for d in os.listdir(r) if os.path.isdir(os.path.join(r, d)) and not d.startswith((".", "_"))]
    except OSError: return []
    return sorted(ds, key=lambda d: -os.path.getmtime(os.path.join(r, d)))


def proj_dirs(name, make=True):
    """작업 폴더와 그 안 칸들. 반환: dict(root, out, send, got, bake)"""
    root = os.path.join(proj_root(), name)
    d = dict(root=root, out=os.path.join(root, SUB_OUT), send=os.path.join(root, SUB_SEND), got=os.path.join(root, SUB_GOT), bake=os.path.join(root, SUB_BAKE))
    if make:
        for p in d.values(): os.makedirs(p, exist_ok=True)
    return d


def move_into(src, dst_dir):
    """파일을 폴더로 옮김 (같은 이름이 있으면 덮어씀). 실패하면 그대로 두고 원래 경로 반환"""
    try:
        os.makedirs(dst_dir, exist_ok=True); dst = os.path.join(dst_dir, os.path.basename(src))
        if os.path.abspath(src) == os.path.abspath(dst): return dst
        if os.path.exists(dst): os.remove(dst)
        shutil.move(src, dst); return dst
    except Exception: return src


GOT_PATTERNS = ("굽기데이터*.json", "*.srt", "*미리보기*.mp4")


def gather_got(dst_dir, days=14):
    """다운로드 폴더에 있는, 클로드가 준 파일(굽기 데이터·자막·미리보기)을 작업 폴더로 옮김. 캡컷에 올려 쓰는 파일은 건드리지 않음"""
    dl = os.path.join(HOME, "Downloads"); moved = []; now = time.time()
    for pat in GOT_PATTERNS:
        for p in glob.glob(os.path.join(dl, pat)):
            try:
                if os.path.isfile(p) and now - os.path.getmtime(p) < days * 86400:
                    q = move_into(p, dst_dir)
                    if q != p: moved.append(q)
            except OSError: pass
    return moved


def mmss(t):
    t = int(t); return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def probe_dur(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        return float(r.stdout.strip())
    except Exception: return 0.0


def probe_vid(p):
    """(가로, 세로, 초당 프레임) — 못 읽으면 (0, 0, 0.0)"""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,avg_frame_rate", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        w, h, fr = r.stdout.strip().split(",")[:3]; a, b = (fr.split("/") + ["1"])[:2]
        return int(w), int(h), (float(a) / float(b) if float(b) else 0.0)
    except Exception: return 0, 0, 0.0


def low_quality(p):
    """라이트·미리보기처럼 굽기에 쓰면 안 되는 저화질 영상인지 (초당 20장 미만이거나 세로 700 미만)"""
    w, h, fps = probe_vid(p)
    return (0 < fps < 20) or (0 < h < 700)


def has_audio(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        return bool(r.stdout.strip())
    except Exception: return True


def light_name(src):
    """원본.mp4 처럼 흔한 이름이면 폴더 이름을 앞에 붙임"""
    stem = os.path.splitext(os.path.basename(src))[0]
    if stem in ("원본", "video", "stream"): stem = os.path.basename(os.path.dirname(os.path.abspath(src))) + "_" + stem
    return stem + "_light.mp4"


def make_light(src, log, status=lambda m: None, out_dir=None):
    """나한테(클로드) 보낼 작은 영상. 반환: 만든 파일 경로"""
    out_dir = out_dir or SEND_DIR; os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, light_name(src)); dur = probe_dur(src)
    if dur <= 0: raise RuntimeError("영상을 못 읽었어요. 파일이 맞는지 확인해 주세요.")
    if not has_audio(src): log("※ 주의: 이 영상엔 소리가 없어요. 컷한 영상이면 게임 소리를 켜고 다시 내보내야 도장 시점을 찾을 수 있어요.")
    log(f"라이트 만드는 중: {os.path.basename(src)}  ({mmss(dur)})"); t = time.time()
    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error", "-hwaccel", "auto", "-i", src, "-vf", "fps=5,scale=1280:-2", "-crf", "30", "-preset", "veryfast",
           "-c:a", "aac", "-b:a", "48k", "-ac", "1", "-progress", "pipe:1", "-nostats", dst]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **NOWIN); err = []
    for line in p.stdout:
        line = line.strip()
        if line.startswith("out_time_ms="):
            try: status(f"라이트 만드는 중  {mmss(int(line.split('=')[1]) / 1e6)} / {mmss(dur)}")
            except ValueError: pass
        elif "=" not in line and line: err.append(line)
    p.wait(); status("")
    if p.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) < 10000:
        raise RuntimeError("라이트 만들기 실패.\n" + "\n".join(err[-5:]))
    log(f"✔ 라이트 완성 ({os.path.getsize(dst) / 1e6:.0f}MB, {int(time.time() - t)}초): {os.path.basename(dst)}")
    check_export(src, dst, log)
    return dst


def video_info(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        w, h, fr = r.stdout.strip().split(",")[:3]; a, b = fr.split("/"); return int(w), int(h), float(a) / max(1.0, float(b))
    except Exception: return 0, 0, 0.0


def check_export(src, light, log):
    """컷한 영상(40분 이하)을 보내기 전에 흔한 실수 검사. 반환: 문제 개수"""
    dur = probe_dur(src)
    if dur > 2400: return 0
    bad = 0; w, h, fps = video_info(src)
    if (w, h) != (2342, 1080): log(f"  ⚠ 화면 크기가 {w}×{h} 예요. 우리 기준은 2342×1080."); bad += 1
    if fps and abs(fps - 30) > 0.6: log(f"  ⚠ 프레임이 {fps:.0f} 예요. 우리 기준은 30."); bad += 1
    if not has_audio(src): log("  ⚠ 소리가 없어요. 게임 소리를 켜고 다시 내보내야 도장 시점을 찾을 수 있어요."); bad += 1
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-i", light, "-vf", "blackdetect=d=0.6:pix_th=0.06", "-an", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", **NOWIN)
        for a, b in re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", r.stderr):
            log(f"  ⚠ 검은 화면 {mmss(float(a))} ~ {mmss(float(b))} — 캡컷에서 미디어 분실(빨간 클립)이나 빈 구간이 있는지 확인하세요."); bad += 1
    except Exception: pass
    log("  검사 통과: 크기 2342×1080 · 30프레임 · 소리 있음 · 검은 화면 없음" if not bad else f"  → 확인할 점 {bad}개. 고친 뒤 다시 내보내서 라이트를 만드는 게 좋아요.")
    return bad


def backup_capcut(log, quiet=False):
    """캡컷 프로젝트(컷·자막 정보)를 zip 으로 백업. 영상 파일은 안 들어감. 반환: 만든 zip 경로 또는 None"""
    import capcut_fix
    roots = []
    for r in capcut_fix.draft_roots():
        rp = os.path.realpath(r)
        if not any(rp.startswith(x + os.sep) or rp == x for x in roots): roots.append(rp)
    roots = roots[:1] if roots else []
    if not roots:
        if not quiet: log("캡컷 프로젝트 폴더를 못 찾았어요.")
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True); dst = os.path.join(BACKUP_DIR, "캡컷프로젝트_" + time.strftime("%Y%m%d_%H%M%S") + ".zip"); n = 0; names = set()
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for root in roots:
            for dp, dns, fs in os.walk(root):
                for f in fs:
                    q = os.path.join(dp, f)
                    try:
                        sz = os.path.getsize(q)
                        if sz > (200_000_000 if f.lower().endswith(".json") else 3_000_000): continue
                        z.write(q, os.path.relpath(q, root)); n += 1; names.add(os.path.relpath(q, root).split(os.sep)[0])
                    except OSError: pass
    if not n:
        os.remove(dst)
        if not quiet: log("백업할 프로젝트가 없어요.")
        return None
    olds = sorted(glob.glob(os.path.join(BACKUP_DIR, "캡컷프로젝트_*.zip")))
    for o in olds[:-14]:
        try: os.remove(o)
        except OSError: pass
    log(f"캡컷 프로젝트 백업 완료 (프로젝트 {len(names)}개, {os.path.getsize(dst) / 1e6:.1f}MB) — 컷·자막 정보만, 영상 파일은 제외")
    return dst


def restore_capcut(zpath, project, log):
    """백업 zip 에서 프로젝트 하나를 되살림. 지금 상태를 먼저 백업해 두므로 이것도 되돌릴 수 있음. 반환: 되살린 파일 수"""
    import capcut_fix
    roots = [os.path.realpath(r) for r in capcut_fix.draft_roots()]
    if not roots: raise RuntimeError("캡컷 프로젝트 폴더를 못 찾았어요.")
    root = roots[0]
    snap = backup_capcut(log, quiet=True)
    if snap: log(f"  (되살리기 전 지금 상태도 백업해 뒀어요: {os.path.basename(snap)})")
    n = 0; base = os.path.join(root, project)
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            name = m.filename.replace("\\", "/")
            if m.is_dir() or not name.startswith(project + "/"): continue
            dst = os.path.normpath(os.path.join(root, *name.split("/")))
            if not (dst.startswith(base + os.sep)): continue          # 폴더 밖으로 나가는 이름은 무시
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(m) as fi, open(dst + ".되살리는중", "wb") as fo: shutil.copyfileobj(fi, fo)
            os.replace(dst + ".되살리는중", dst); n += 1
    if not n: raise RuntimeError("그 백업 안에 이 프로젝트가 없어요.")
    log(f"✔ '{project}' 프로젝트를 {os.path.basename(zpath)[7:22]} 백업 상태로 되살렸어요 (파일 {n}개). 캡컷을 켜서 확인하세요.")
    return n


def backup_list():
    """[(zip 경로, '11/29 21:30', [프로젝트 이름들])] 새것부터"""
    out = []
    for zp in sorted(glob.glob(os.path.join(BACKUP_DIR, "캡컷프로젝트_*.zip")), reverse=True):
        try:
            with zipfile.ZipFile(zp) as z: names = sorted({n.replace("\\", "/").split("/")[0] for n in z.namelist() if "/" in n.replace("\\", "/")})
            st = os.path.basename(zp)[7:22]; out.append((zp, f"{st[4:6]}/{st[6:8]} {st[9:11]}:{st[11:13]}", names))
        except Exception: pass
    return out


def keep_awake(on):
    """긴 작업 중에 컴퓨터가 절전으로 들어가지 않게 (윈도우만)"""
    if os.name != "nt": return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))
    except Exception: pass


def single_instance():
    """이미 켜져 있으면 False. (업데이트 직후 다시 켜질 때는 앞의 것이 꺼질 때까지 잠깐 기다림)
    확인이 안 되는 상황이면 그냥 켬 — 이것 때문에 프로그램이 안 켜지는 일은 없게"""
    global _LOCK
    tries = 40 if os.environ.get("ATOZ_UPDATED") else 1
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateMutexW.restype = ctypes.c_void_p; k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]; k.CloseHandle.argtypes = [ctypes.c_void_p]
            for i in range(tries):
                ctypes.set_last_error(0); h = k.CreateMutexW(None, 0, "AtozEditTool_SingleInstance"); err = ctypes.get_last_error()
                if not h: return True
                if err != 183: _LOCK = h; return True          # 183 = 이미 같은 이름이 있음 = 이미 켜져 있음
                k.CloseHandle(h); time.sleep(0.2)
            return False
        except Exception: return True
    import socket
    for i in range(tries):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try: s.bind(("127.0.0.1", 47631)); s.listen(1); _LOCK = s; return True
        except OSError: s.close(); time.sleep(0.2)
    return False


WORKFLOW = """[작업 순서]

1. 방송이 끝나면
   · ① 영상 받기 → 라이트가 자동으로 만들어짐 → 클로드에게 보내기
   · 클로드가 판마다 금액·큰 팟·금고·방 이동·미리보기 후보를 정리해 줌

2. 캡컷에서 컷 편집
   · 원본 통파일을 올리고 안 쓰는 부분을 지우면서 나가기
   · 슬로우·확대까지 끝내기 (도장 찍히는 순간엔 확대·슬로우 풀어두기)

3. 클로드에게 보낼 영상 내보내기
   · 메인 트랙만 켜기 (자막·그림·효과음 트랙은 눈 끄기) · 게임 소리 켜기
   · 2342×1080 · 30프레임
   · ② 라이트 만들기 → 클로드에게 보내기
   · 보낸 뒤에는 컷을 건드리지 않기 (건드렸으면 다시 보내기)

4. 클로드가 준 파일 받기
   · 굽기데이터_○○.json (다운로드 폴더에 그대로 두면 됨) · 말 자막 .srt

5. ③ 굽기 → 캡컷에 올리기
   · 구운 영상을 메인 트랙 바로 위 0초에 · 메인 트랙 소리 끄기
   · 자막·그림 트랙 다시 켜기 · 말 자막(.srt) 넣기

6. 최종 내보내기 → '올리기 전 검사' → 아래 대표님 기준 확인 → 보내기


"""


RULES = """[대표님 기준 — 내보내기 전에 확인]

컷
 · 말이 끝난 뒤에 전환 (말하는 중에 넘어가지 않기)
 · 결과(왜 이겼는지/졌는지)는 충분히 보여주고 넘어가기
 · 전환 직전에 질질 끄는 화면은 자르기
 · 전환 뒤 앞부분에 잡소리가 들리면 살짝 자르기
 · 맨 앞에는 재밌는 장면 미리보기 (큰 팟, 리버 가리고 넘어가기) — 별도 오프닝은 안 씀

자막
 · 유저를 깎아내리거나 기분 나쁠 수 있는 표현 금지
 · 말 자막은 한 줄만

전환·도장 (굽기에서 처리)
 · 오른쪽→왼쪽 '물러나며 덮음' 전환 금지
 · 도장 찍히는 순간엔 확대·슬로우 풀어두기

클로드에게 보낼 영상 내보내기
 · 메인 트랙만 켜기 (자막·그림·효과음 트랙 눈 끄기)
 · 게임 소리 켜기
 · 2342×1080 · 30프레임
 · 보낸 뒤에는 컷 건드리지 않기 (건드리면 다시 보내기)
"""


def find_plans(extra=()):
    """굽기 데이터 후보 (작업 폴더 + 도구 폴더 + 다운로드 폴더), 새것부터"""
    os.makedirs(PLAN_DIR, exist_ok=True); out = []
    for d in [x for x in extra if x and os.path.isdir(x)] + [PLAN_DIR, os.path.join(HOME, "Downloads")]:
        for p in glob.glob(os.path.join(d, PLAN_GLOB)):
            try:
                j = json.load(open(p, encoding="utf-8"))
                if all(k in j for k in ("dur", "stamps", "pieces", "trans")): out.append((os.path.getmtime(p), p, j))
            except Exception: pass
    out.sort(key=lambda x: -x[0]); return out


def first_run(log):
    """처음 켤 때: 예전 포커에디터에서 쿠키 가져오기 + 바탕화면 바로가기"""
    st = load_set()
    if not any("cookies" in f.lower() and f.lower().endswith(".txt") for f in os.listdir(HERE)):
        cands = []
        for root in (os.path.join(desktop(), "포커에디터"), desktop(), os.path.join(HOME, "Downloads")):
            if not os.path.isdir(root): continue
            base = root.rstrip(os.sep).count(os.sep)
            for dp, dns, fs in os.walk(root):
                if dp.count(os.sep) - base >= 3: dns[:] = []
                if os.path.abspath(dp) == HERE: continue
                cands += [os.path.join(dp, f) for f in fs if "cookies" in f.lower() and f.lower().endswith(".txt")]
        if cands:
            src = max(cands, key=os.path.getmtime)
            try: shutil.copy2(src, os.path.join(HERE, "youtube_cookies.txt")); log(f"쿠키 파일을 가져왔어요: {src}")
            except Exception: pass


def find_video(dur, extra_dirs=()):
    """굽기 데이터와 길이가 같은, 가장 최근에 내보낸 영상 (없으면 None)"""
    roots = [d for d in list(extra_dirs) + [desktop(), os.path.join(HOME, "Videos"), os.path.join(HOME, "Downloads"), os.path.join(HOME, "Documents")] if d and os.path.isdir(d)]
    seen = set(); cands = []; now = time.time()
    for root in roots:
        base = root.rstrip(os.sep).count(os.sep)
        for dp, dns, fs in os.walk(root):
            if dp.count(os.sep) - base >= 3: dns[:] = []
            dns[:] = [x for x in dns if not x.startswith(".") and not x.endswith("_클립") and x.lower() not in ("appdata", "node_modules")]
            for f in fs:
                fl = f.lower(); q = os.path.join(dp, f)
                if not fl.endswith((".mp4", ".mov")) or q in seen: continue
                stem = os.path.splitext(f)[0]
                if stem.endswith("_light") or "_도장완료" in stem or "_샘플1분" in stem or "_도장만" in stem or "_투명" in stem or "미리보기" in stem or stem == "원본": continue
                seen.add(q)
                try:
                    mt = os.path.getmtime(q)
                    if now - mt < 30 * 86400 and os.path.getsize(q) > 1_000_000: cands.append((mt, q))
                except OSError: pass
    low = None
    for mt, q in sorted(cands, reverse=True)[:60]:
        if abs(probe_dur(q) - dur) <= 1.0:
            if not low_quality(q): return q                 # 길이가 같아도 저화질(라이트·확인용)은 건너뛰고 원래 화질을 찾음
            low = low or q
    return None if low else None


class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(f"아토즈 편집도구  v{VERSION}"); self.geometry("900x860"); self.minsize(780, 720)
        self.s = load_set(); self.q = queue.Queue(); self.busy = False; self.plans = []
        for d in (SEND_DIR, PLAN_DIR): os.makedirs(d, exist_ok=True)
        pad = dict(padx=10, pady=5)
        # ① 받기
        f1 = ttk.LabelFrame(self, text=" ① 영상 받기 (유튜브) "); f1.pack(fill="x", **pad)
        r = ttk.Frame(f1); r.pack(fill="x", padx=8, pady=4)
        ttk.Label(r, text="주소", width=6).pack(side="left"); self.url = tk.StringVar(); ttk.Entry(r, textvariable=self.url).pack(side="left", fill="x", expand=True)
        r = ttk.Frame(f1); r.pack(fill="x", padx=8, pady=4)
        _pl = proj_list(); _last = self.s.get("proj") if self.s.get("proj") in _pl else (_pl[0] if _pl else time.strftime("%m%d_") + "이윤열")
        ttk.Label(r, text="작업", width=6).pack(side="left"); self.name = tk.StringVar(value=_last); self.name_cb = ttk.Combobox(r, textvariable=self.name, values=_pl, width=26); self.name_cb.pack(side="left")
        ttk.Button(r, text="폴더 열기", command=self.open_proj).pack(side="left", padx=6)
        self.auto_light = tk.BooleanVar(value=self.s.get("auto_light", True)); ttk.Checkbutton(r, text="받은 뒤 라이트도 바로 만들기", variable=self.auto_light).pack(side="left", padx=12)
        self.b_dl = ttk.Button(r, text="받기", command=self.do_download); self.b_dl.pack(side="right")
        ttk.Button(r, text="쿠키 넣기", command=self.put_cookie).pack(side="right", padx=6)
        self.ck_var = tk.StringVar(); ttk.Label(f1, textvariable=self.ck_var, foreground="gray").pack(anchor="w", padx=8, pady=(0, 4)); self.refresh_ck()
        # ② 라이트
        f2 = ttk.LabelFrame(self, text=" ② 라이트 만들기 (클로드에게 보낼 작은 영상) "); f2.pack(fill="x", **pad)
        r = ttk.Frame(f2); r.pack(fill="x", padx=8, pady=6)
        self.b_li = ttk.Button(r, text="영상 고르고 만들기", command=self.do_light); self.b_li.pack(side="left")
        ttk.Button(r, text="보낼 파일 폴더 열기", command=lambda: self.open_proj("send")).pack(side="left", padx=8)
        ttk.Label(r, text="컷한 영상은: 메인 트랙만 켜고 · 게임 소리 켜고 · 2342×1080 30프레임", foreground="gray").pack(side="left", padx=8)
        # ③ 굽기
        f3 = ttk.LabelFrame(self, text=" ③ 굽기 (도장 · 현재 금액 · 전환) "); f3.pack(fill="x", **pad)
        r = ttk.Frame(f3); r.pack(fill="x", padx=8, pady=4)
        ttk.Label(r, text="굽기 데이터", width=10).pack(side="left"); self.plan_cb = ttk.Combobox(r, state="readonly"); self.plan_cb.pack(side="left", fill="x", expand=True)
        ttk.Button(r, text="새로고침", command=self.refresh_plans).pack(side="left", padx=6)
        ttk.Button(r, text="받은 파일 모으기", command=self.do_gather).pack(side="left")
        r = ttk.Frame(f3); r.pack(fill="x", padx=8, pady=4)
        self.mode = tk.StringVar(value="clear")
        for txt, v in (("투명 전체", "clear"), ("투명 1분 샘플", "clear_sample"), ("통째로 굽기(예전 방식)", "full"), ("통째 1분 샘플", "sample")): ttk.Radiobutton(r, text=txt, variable=self.mode, value=v).pack(side="left", padx=(0, 10))
        self.b_bk = ttk.Button(r, text="굽기", command=self.do_bake); self.b_bk.pack(side="right")
        ttk.Label(f1, text="맨 위 '작업' 이름(예: 이윤열4화) 하나로 폴더가 생겨요: 바탕화면\\포커프로젝트\\작업이름  ←  원본·라이트·굽기 데이터·구운 파일이 전부 여기로 모여요. 캡컷 내보내기도 그 안 '1_캡컷에서_내보낸것'으로 하세요.", foreground="gray", wraplength=860, justify="left").pack(anchor="w", padx=8, pady=(0, 4))
        ttk.Label(f3, text="굽기 데이터(다운로드 폴더)와 내보낸 영상을 알아서 찾아요.  투명 = 도장·현재 금액·전환만 든 영상 (캡컷 맨 위 트랙에 얹고, 필요 없는 곳은 잘라냄)", foreground="gray").pack(anchor="w", padx=8, pady=(0, 4))
        # ④ 복구
        f4 = ttk.LabelFrame(self, text=" ④ 캡컷 빨간색(미디어 분실) 복구 "); f4.pack(fill="x", **pad)
        r = ttk.Frame(f4); r.pack(fill="x", padx=8, pady=6)
        self.b_fx = ttk.Button(r, text="복구 실행", command=self.do_fix); self.b_fx.pack(side="left")
        ttk.Label(r, text="캡컷을 먼저 끄고 누르세요. 같은 이름 파일을 찾아 원래 자리에 넣어줘요.", foreground="gray").pack(side="left", padx=8)
        f5 = ttk.LabelFrame(self, text=" 도우미 "); f5.pack(fill="x", **pad)
        r = ttk.Frame(f5); r.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Button(r, text="작업 순서 · 대표님 기준", command=self.show_rules).pack(side="left")
        ttk.Button(r, text="올리기 전 검사", command=self.do_check).pack(side="left", padx=8)
        ttk.Button(r, text="용량 진단", command=self.show_space).pack(side="left")
        ttk.Button(r, text="업데이트 확인", command=self.do_update).pack(side="right")
        r = ttk.Frame(f5); r.pack(fill="x", padx=8, pady=(2, 6))
        self.b_bu = ttk.Button(r, text="캡컷 프로젝트 백업", command=self.do_backup); self.b_bu.pack(side="left")
        ttk.Button(r, text="백업에서 되살리기", command=self.show_restore).pack(side="left", padx=8)
        ttk.Button(r, text="백업 폴더 열기", command=lambda: (os.makedirs(BACKUP_DIR, exist_ok=True), self.open_dir(BACKUP_DIR))).pack(side="left")
        ttk.Button(r, text="기록 복사 (클로드에게 보낼 때)", command=self.copy_log).pack(side="right")
        try:
            ico = os.path.join(HERE, "atoz.ico")
            if os.name == "nt" and os.path.exists(ico): self.iconbitmap(ico)
        except Exception: pass
        # 기록
        bar = ttk.Frame(self, relief="sunken"); bar.pack(fill="x", side="bottom")
        self.free_l = tk.Label(bar, text="", anchor="e"); self.free_l.pack(side="right", padx=6)
        self.st = tk.StringVar(); ttk.Label(bar, textvariable=self.st, anchor="w").pack(side="left", fill="x", expand=True)
        fl = ttk.Frame(self); fl.pack(fill="both", expand=True, padx=10, pady=(4, 6))
        sb = ttk.Scrollbar(fl); sb.pack(side="right", fill="y")
        self.log_w = tk.Text(fl, height=14, yscrollcommand=sb.set, wrap="word"); self.log_w.pack(fill="both", expand=True); sb.config(command=self.log_w.yview)
        self.refresh_plans(); self.after(80, self.pump)
        try: first_run(self.log); self.refresh_ck()
        except Exception: pass
        if os.environ.get("ATOZ_UPDATED"): self.log("★ " + os.environ["ATOZ_UPDATED"])
        if not shutil.which("ffmpeg"): self.log("⚠ ffmpeg 를 못 찾았어요. 설치 파일(INSTALL.bat)을 한 번 더 실행해 주세요.")
        self.log("준비 완료. 위에서 할 일을 고르세요.")
        threading.Thread(target=self.daily_backup, daemon=True).start()
        self.tick_free()

    def free_gb(self, path=None):
        try: return shutil.disk_usage(path or desktop()).free / 1e9
        except OSError: return 999.0

    def tick_free(self):
        g = self.free_gb()
        try: self.free_l.config(text=f"남은 공간 {g:.1f}GB" + ("  ← 부족! '용량 진단'을 눌러보세요" if g < 10 else ""), fg="#c00000" if g < 10 else "#555555")
        except Exception: pass
        self.after(20000, self.tick_free)

    def room_ok(self, need_gb, what, path=None):
        """작업 전에 공간 확인. 모자라면 물어봄"""
        g = self.free_gb(path)
        if g >= need_gb: return True
        return messagebox.askyesno("남은 공간 확인", f"{what}에는 {need_gb:.0f}GB 쯤 필요한데 지금 {g:.1f}GB 남았어요.\n중간에 멈출 수 있어요. ('용량 진단'으로 먼저 비우는 걸 추천)\n\n그래도 계속할까요?")

    def copy_log(self):
        txt = f"[아토즈 편집도구 v{VERSION}]\n" + self.log_w.get("1.0", "end").strip()
        try:
            ep = os.path.join(HERE, "오류.txt")
            if os.path.exists(ep): txt += "\n\n[오류.txt 마지막 부분]\n" + open(ep, encoding="utf-8", errors="replace").read()[-2500:]
        except Exception: pass
        self.clipboard_clear(); self.clipboard_append(txt); self.log("기록을 복사했어요. 클로드 채팅창에 Ctrl+V 로 붙여넣으세요.")

    # ---------- 공통
    def log(self, m): self.q.put(("log", str(m)))
    def status(self, m): self.q.put(("st", m))
    def pump(self):
        try:
            while True:
                k, m = self.q.get_nowait()
                if k == "log": self.log_w.insert("end", m.rstrip("\n") + "\n"); self.log_w.see("end")
                elif k == "st": self.st.set(m)
                elif k == "call": m()
        except queue.Empty: pass
        self.after(80, self.pump)

    def proj(self, make=True):
        """지금 고른 작업 폴더들 (이름이 비었으면 None)"""
        name = clean_name(self.name.get())
        if not name: return None
        if self.s.get("proj") != name: self.s["proj"] = name; save_set(self.s)
        d = proj_dirs(name, make)
        try: self.name_cb["values"] = proj_list()
        except Exception: pass
        return d

    def open_proj(self, key="root"):
        d = self.proj()
        if not d: messagebox.showinfo("안내", "맨 위 '작업' 칸에 이름을 적어주세요. (예: 이윤열4화)"); return
        self.open_dir(d[key])

    def do_gather(self):
        d = self.proj()
        if not d: messagebox.showinfo("안내", "맨 위 '작업' 칸에 이름을 적어주세요. (예: 이윤열4화)"); return
        got = gather_got(d["got"])
        self.log(f"다운로드 폴더에서 {len(got)}개를 '{SUB_GOT}'로 옮겼어요." + ("".join("\n  · " + os.path.basename(p) for p in got) if got else " (옮길 게 없어요)"))
        self.refresh_plans()

    def open_dir(self, d, select=None):
        try:
            if os.name == "nt":
                if select: subprocess.Popen(["explorer", "/select,", os.path.normpath(select)])
                else: os.startfile(d)
        except Exception: pass

    def run_job(self, fn):
        if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요."); return
        self.busy = True
        for b in (self.b_dl, self.b_li, self.b_bk, self.b_fx, self.b_bu): b.config(state="disabled")
        def job():
            old = sys.stdout, sys.stderr
            class W:
                buf = ""
                def write(s2, x):
                    s2.buf += str(x)
                    while "\n" in s2.buf:
                        line, s2.buf = s2.buf.split("\n", 1)
                        if "\r" in line: line = line.split("\r")[-1]
                        if line.strip(): self.log(line)
                def flush(s2): pass
            sys.stdout = sys.stderr = W(); t_job = time.time(); keep_awake(True)
            try: fn()
            except Exception as ex:
                self.log("\n✘ 문제가 생겼어요: " + str(ex))
                try:
                    with open(os.path.join(HERE, "오류.txt"), "a", encoding="utf-8") as f: f.write(time.strftime("%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
                    self.log("(자세한 내용: 도구 폴더의 오류.txt — 이 창을 캡처해서 클로드에게 보내주세요)")
                except Exception: pass
            finally:
                try:
                    if sys.stdout.buf.strip(): self.log(sys.stdout.buf)
                except Exception: pass
                sys.stdout, sys.stderr = old; self.status(""); keep_awake(False)
                long_job = time.time() - t_job > 45
                def done():
                    self.busy = False
                    if long_job: self.notify_done()
                    for b in (self.b_dl, self.b_li, self.b_bk, self.b_fx, self.b_bu): b.config(state="normal")
                self.q.put(("call", done))
        threading.Thread(target=job, daemon=True).start()

    def notify_done(self):
        """오래 걸린 작업이 끝나면 소리 + 작업표시줄 깜빡임"""
        try:
            self.bell()
            if os.name == "nt":
                import ctypes, winsound
                winsound.MessageBeep(0x40)
                class FW(ctypes.Structure): _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint), ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
                fw = FW(ctypes.sizeof(FW), hwnd, 0x3 | 0xC, 5, 0); ctypes.windll.user32.FlashWindowEx(ctypes.byref(fw))
        except Exception: pass

    # ---------- ① 받기
    def cookies(self):
        for fn in sorted(os.listdir(HERE)):
            if "cookies" in fn.lower() and fn.lower().endswith(".txt"): return os.path.join(HERE, fn)
        return None
    def deno(self):
        for p in (os.path.expandvars(r"%USERPROFILE%\.deno\bin\deno.exe"), os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\deno.exe")):
            if os.path.exists(p): return p
        return shutil.which("deno")
    def refresh_ck(self):
        ck = self.cookies(); days = int((time.time() - os.path.getmtime(ck)) / 86400) if ck else 0
        txt = "없음 (연령제한 영상을 받으려면 '쿠키 넣기'를 누르세요)" if not ck else f"OK ({days}일 전 것)" if days < 90 else f"오래됨 ({days}일 전 것 — 받기가 실패하면 새로 뽑아서 '쿠키 넣기')"
        self.ck_var.set(f"쿠키: {txt}    저장 위치: 바탕화면\\포커프로젝트\\이름\\원본.mp4")

    def put_cookie(self):
        src = filedialog.askopenfilename(title="쿠키 txt 파일 고르기 (Get cookies.txt LOCALLY 로 Export 한 파일)", initialdir=os.path.join(HOME, "Downloads"), filetypes=[("txt", "*.txt"), ("전체", "*.*")])
        if not src: return
        for fn in os.listdir(HERE):
            if "cookies" in fn.lower() and fn.lower().endswith(".txt"):
                try: os.remove(os.path.join(HERE, fn))
                except OSError: pass
        shutil.copy2(src, os.path.join(HERE, "youtube_cookies.txt")); os.utime(os.path.join(HERE, "youtube_cookies.txt"), None)
        self.refresh_ck(); self.log("쿠키를 넣었어요.")

    def do_download(self):
        url = self.url.get().strip(); name = clean_name(self.name.get())
        if "http" not in url: messagebox.showinfo("안내", "유튜브 주소를 붙여넣어 주세요."); return
        if not name: messagebox.showinfo("안내", "맨 위 '작업' 칸에 이름을 적어주세요. (예: 이윤열4화)"); return
        pd = self.proj(); proj = pd["root"]; out = os.path.join(proj, "원본.mp4")
        if os.path.exists(out) and not messagebox.askyesno("확인", f"이미 받은 영상이 있어요.\n{out}\n\n지우고 다시 받을까요?"): return
        if not self.room_ok(12, "2시간짜리 방송 받기"): return
        self.s["auto_light"] = self.auto_light.get(); save_set(self.s); self.refresh_ck()
        def job():
            os.makedirs(proj, exist_ok=True)
            if self.s.get("ytdlp_day") != time.strftime("%Y-%m-%d"):
                self.log("다운로드 도구 최신 버전 확인 중..."); self.status("다운로드 도구 업데이트 확인 중")
                r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "-q", "yt-dlp[default]"], capture_output=True, text=True, **NOWIN)
                if r.returncode == 0: self.s["ytdlp_day"] = time.strftime("%Y-%m-%d"); save_set(self.s)
                else: self.log("  (업데이트 확인 실패 — 그대로 진행해요)")
            ck, dn = self.cookies(), self.deno()
            head = [sys.executable, "-m", "yt_dlp"] + (["--cookies", ck] if ck else []) + (["--js-runtimes", f"deno:{dn}", "--remote-components", "ejs:github"] if dn else [])
            tail = ["--newline", "--merge-output-format", "mp4", "-o", out, url]
            tries = [["-S", "vcodec:h264,res:1080,ext:mp4:m4a"],
                     ["-S", "vcodec:h264,res:1080", "--extractor-args", "youtube:player_client=default,web_safari,tv_embedded"],
                     ["-f", "bv*+ba/b", "--extractor-args", "youtube:player_client=tv_embedded,web_embedded"]]
            ok = False; errs = []
            for k, extra in enumerate(tries, 1):
                self.log(f"받는 중... (시도 {k}/3)")
                if os.path.exists(out): os.remove(out)
                p = subprocess.Popen(head + extra + tail, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **NOWIN)
                for line in p.stdout:
                    line = line.strip()
                    if line.startswith("[download]") and "%" in line: self.status(line)
                    elif line.startswith("ERROR"): errs.append(line); self.log("  " + line[:300])
                p.wait()
                if os.path.exists(out) and os.path.getsize(out) > 1_000_000: ok = True; break
            self.status("")
            if not ok:
                age = any("age" in e.lower() for e in errs)
                raise RuntimeError("영상을 못 받았어요.\n" + ("→ 연령제한 영상이에요. 크롬에서 유튜브 로그인 → 'Get cookies.txt LOCALLY' 확장으로 Export → '쿠키 넣기' 버튼으로 그 txt 파일을 고른 뒤 다시 눌러주세요." if age and not ck else
                                   "→ 쿠키가 만료됐을 수 있어요. 쿠키 txt 를 새로 뽑아서 '쿠키 넣기' 버튼으로 바꾼 뒤 다시 눌러주세요." if age else "→ 방송 직후면 유튜브가 아직 처리 중일 수 있어요. 조금 뒤에 다시 해보세요."))
            self.log(f"✔ 받기 완료 ({mmss(probe_dur(out))}): {out}")
            if self.auto_light.get():
                dst = make_light(out, self.log, self.status, pd["send"]); self.after_light(dst)
        self.run_job(job)

    # ---------- ② 라이트
    def do_light(self):
        pd = self.proj()
        if not pd: messagebox.showinfo("안내", "맨 위 '작업' 칸에 이름을 적어주세요. (예: 이윤열4화)"); return
        start = pd["out"] if os.listdir(pd["out"]) else (self.s.get("last_dir") or pd["root"])
        src = filedialog.askopenfilename(title="라이트로 만들 영상 고르기", initialdir=start, filetypes=[("영상", "*.mp4 *.mov *.mkv *.webm"), ("전체", "*.*")])
        if not src: return
        self.s["last_dir"] = os.path.dirname(src); save_set(self.s)
        def job():
            dst = make_light(src, self.log, self.status, pd["send"]); self.after_light(dst)
        self.run_job(job)

    def after_light(self, dst):
        def ui():
            try: self.clipboard_clear(); self.clipboard_append(dst)
            except Exception: pass
            self.open_dir(os.path.dirname(dst), dst)
        self.q.put(("call", ui))
        self.log("→ 열린 폴더의 파일을 클로드 채팅창에 끌어다 놓으세요. (파일 선택 창에서는 Ctrl+V → Enter 로도 돼요)")

    # ---------- ③ 굽기
    def refresh_plans(self):
        pd = self.proj(make=False)
        self.plans = find_plans([pd["got"]] if pd else [])
        vals = [f"{j.get('name', os.path.basename(p))}   ·   {mmss(j['dur'])}   ·   도장 {len(j['stamps'])}개   ·   {time.strftime('%m/%d %H:%M', time.localtime(mt))}" for mt, p, j in self.plans]
        self.plan_cb["values"] = vals
        if vals: self.plan_cb.current(0)
        else: self.plan_cb.set("(아직 없음 — 클로드가 준 굽기데이터 파일을 다운로드 폴더에 받으세요)")

    def do_bake(self):
        self.refresh_plans()
        if not self.plans: messagebox.showinfo("안내", "굽기 데이터가 없어요.\n클로드가 준 '굽기데이터_○○.json' 파일을 받은 뒤 다시 눌러주세요."); return
        mt, pp, plan = self.plans[max(0, self.plan_cb.current())]
        pd = self.proj()
        if not pd: messagebox.showinfo("안내", "맨 위 '작업' 칸에 이름을 적어주세요. (예: 이윤열4화)"); return
        src = find_video(plan["dur"], [pd["out"], pd["root"], self.s.get("last_dir")])
        if src: self.log(f"구울 영상을 찾았어요: {src}")
        else:
            src = filedialog.askopenfilename(title=f"구울 영상 고르기 — 캡컷에서 내보낸 원래 화질 영상 ({mmss(plan['dur'])}짜리)", initialdir=self.s.get("last_dir") or desktop(), filetypes=[("영상", "*.mp4 *.mov"), ("전체", "*.*")])
        if not src: return
        if not src.lower().endswith("_light.mp4") and low_quality(src):
            w_, h_, f_ = probe_vid(src)
            if not messagebox.askyesno("확인", f"이 영상은 저화질 같아요 ({w_}x{h_}, 초당 {f_:.0f}장).\n이걸로 구우면 도장·전환이 뚝뚝 끊겨요.\n굽기는 캡컷에서 내보낸 원래 화질 영상으로 해야 해요.\n\n그래도 이 파일로 구울까요?"): return
        if src.lower().endswith("_light.mp4") and not messagebox.askyesno("확인", "이건 라이트(저화질) 파일 같아요.\n굽기는 캡컷에서 내보낸 원래 화질 영상으로 해야 해요.\n\n그래도 이 파일로 구울까요?"): return
        self.s["last_dir"] = os.path.dirname(src); save_set(self.s); mode = self.mode.get()
        try: need = 1 + (os.path.getsize(src) / 1e9) * (2.0 if mode == "full" else 0.3) + (2.0 if mode == "clear" else 0)
        except OSError: need = 3
        if not self.room_ok(need, "굽기", pd["bake"]): return
        def job():
            import bake
            self.log(f"굽기 시작: {os.path.basename(src)}  ←  {plan.get('name', '')}"); t = time.time()
            dst, A = bake.run(src, mode, plan=plan, out_dir=pd["bake"])
            if os.path.dirname(os.path.abspath(pp)) == os.path.abspath(os.path.join(HOME, "Downloads")): move_into(pp, pd["got"])   # 쓴 굽기 데이터는 작업 폴더로
            self.log(f"\n✔ 끝! {int((time.time() - t) // 60)}분 {int((time.time() - t) % 60)}초 걸림  ·  도장 {len(A['stamps'])}개" + ("" if mode == "overlay" else f", 전환 {len(A['cuts'])}개"))
            self.log(f"만든 파일: {dst}")
            if mode == "clear_sample":
                import re as _re
                m_ = _re.search(r"_투명샘플_(\d+)분(\d+)초부터", os.path.basename(dst)); at = f"{int(m_.group(1))}분 {int(m_.group(2))}초" if m_ else "샘플 시작 시각"
                self.log(f"→ 캡컷: 이 파일을 맨 위 트랙의 [{at}] 자리에 올리세요 (크기 100% 그대로, 메인 트랙 소리는 켠 채로).")
                self.log("   아래 영상이 비쳐 보이고 도장·현재 금액·전환이 맞으면 '투명 전체'를 고르고 한 번 더 누르세요. 검게 덮이면 클로드에게 알려주세요.")
            elif mode == "clear":
                self.log("→ 캡컷: 이 파일을 맨 위 트랙 0초에 올리세요 (크기 100% 그대로). 메인 트랙 소리는 그대로 켜두면 돼요 (이 파일엔 도장 쿵 소리만 있어요).")
                self.log("   필요 없는 도장·전환은 그 구간만 잘라서 지우면 되고, 컷을 줄일 땐 메인 트랙과 이 파일을 같은 자리에서 같이 자르세요.")
            elif mode == "sample": self.log("→ 샘플이 괜찮으면 '통째로 굽기'를 고르고 같은 영상으로 한 번 더 누르세요.")
            elif mode == "full": self.log("→ 캡컷: 이 파일을 메인 트랙 바로 위 0초에 올리고, 메인 트랙 소리를 끈 뒤, 자막·그림 트랙을 다시 켜세요.")
            else: self.log("→ 캡컷: 이 파일을 맨 위 트랙 0초에 올리세요 (크기 100% 그대로).")
            def ui():
                if mode == "sample" and os.name == "nt":
                    try: os.startfile(dst); return
                    except Exception: pass
                self.open_dir(os.path.dirname(dst), dst)
            self.q.put(("call", ui))
        self.run_job(job)

    # ---------- 올리기 전 검사
    def do_check(self):
        src = filedialog.askopenfilename(title="검사할 영상 고르기 — 캡컷에서 마지막으로 내보낸 최종 영상", initialdir=self.s.get("last_dir") or desktop(), filetypes=[("영상", "*.mp4 *.mov"), ("전체", "*.*")])
        if not src: return
        self.s["last_dir"] = os.path.dirname(src); save_set(self.s)
        def job():
            import check
            self.log(f"올리기 전 검사 시작: {os.path.basename(src)}  (영상 전체를 훑어요)"); t = time.time()
            res = check.analyze(src, self.status); self.log(check.report(src, res)); self.log(f"  ({int(time.time() - t)}초 걸림)")
        self.run_job(job)

    # ---------- 백업에서 되살리기
    def show_restore(self):
        bl = backup_list()
        if not bl: messagebox.showinfo("안내", "아직 백업이 없어요.\n('캡컷 프로젝트 백업'을 누르거나, 도구를 켤 때 하루 한 번 자동으로 만들어져요)"); return
        w = tk.Toplevel(self); w.title("백업에서 되살리기 — 캡컷 프로젝트(컷·자막)를 예전 상태로"); w.geometry("640x420"); w.transient(self)
        ttk.Label(w, text="잘못 지웠거나 망가진 프로젝트를 백업해 둔 시점으로 되돌려요.\n되살리기 직전의 지금 상태도 자동으로 백업되니, 마음에 안 들면 그걸로 다시 되살리면 돼요.\n(영상 파일이 아니라 컷·자막 정보만 되살려요)", foreground="gray", justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        r = ttk.Frame(w); r.pack(fill="x", padx=12, pady=4); ttk.Label(r, text="언제 백업", width=10).pack(side="left")
        cb1 = ttk.Combobox(r, state="readonly", values=[f"{when}   (프로젝트 {len(names)}개)" for zp, when, names in bl]); cb1.pack(side="left", fill="x", expand=True); cb1.current(0)
        r = ttk.Frame(w); r.pack(fill="x", padx=12, pady=4); ttk.Label(r, text="프로젝트", width=10).pack(side="left")
        cb2 = ttk.Combobox(r, state="readonly"); cb2.pack(side="left", fill="x", expand=True)
        def pick(*_):
            cb2["values"] = bl[cb1.current()][2]
            if bl[cb1.current()][2]: cb2.current(0)
            else: cb2.set("")
        cb1.bind("<<ComboboxSelected>>", pick); pick()
        def go():
            zp, when, names = bl[cb1.current()]; proj = cb2.get()
            if not proj: return
            import space
            if space.capcut_running(): messagebox.showinfo("안내", "캡컷이 켜져 있어요. 캡컷을 완전히 끄고 다시 눌러주세요.", parent=w); return
            if not messagebox.askyesno("확인", f"'{proj}' 프로젝트를 {when} 백업 상태로 되돌려요.\n(지금 상태는 먼저 백업해 둬요)\n\n캡컷은 껐나요? 계속할까요?", parent=w): return
            w.destroy(); self.run_job(lambda: restore_capcut(zp, proj, self.log))
        ttk.Button(w, text="되살리기", command=go).pack(side="left", padx=12, pady=12); ttk.Button(w, text="닫기", command=w.destroy).pack(side="right", padx=12, pady=12)
        self._restore_ui = (w, cb1, cb2, go)

    # ---------- ④ 복구
    def do_fix(self):
        if not messagebox.askokcancel("확인", "캡컷을 완전히 껐나요?\n(켜져 있으면 끄고 '확인'을 누르세요)"): return
        def job():
            import capcut_fix
            capcut_fix.main()
        self.run_job(job)


    # ---------- 도우미
    def show_rules(self):
        w = tk.Toplevel(self); w.title("작업 순서 · 대표님 기준"); w.geometry("620x760")
        sb = ttk.Scrollbar(w); sb.pack(side="right", fill="y")
        t = tk.Text(w, wrap="word", padx=12, pady=10, yscrollcommand=sb.set); t.pack(fill="both", expand=True); sb.config(command=t.yview)
        t.insert("1.0", WORKFLOW + RULES); t.config(state="disabled")

    def show_space(self):
        import space
        env = space.Env(tool=HERE); gb = space.gb
        w = tk.Toplevel(self); w.title("용량 진단 — 화질은 안 건드려요"); w.geometry("960x820"); w.transient(self)
        head = tk.StringVar(value="살펴보는 중... (큰 파일이 많으면 1~2분 걸려요)")
        tk.Label(w, textvariable=head, font=("", 12, "bold"), anchor="w").pack(fill="x", padx=12, pady=(10, 0))
        ttk.Label(w, text="영상은 화질을 낮추지 않으면 더 안 줄어들어요. 그래서 ① 없어도 되는 것 지우기  ② 다시 만들 수 있는 것 비우기  ③ 다른 드라이브로 옮기기, 이 세 가지만 해요.", foreground="gray", wraplength=920, justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        bot = ttk.Frame(w); bot.pack(fill="x", side="bottom", padx=12, pady=8)
        outer = ttk.Frame(w); outer.pack(fill="both", expand=True, padx=6)
        cv = tk.Canvas(outer, highlightthickness=0); vsb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview); cv.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y"); cv.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(cv); win = cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all"))); cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        def wheel(e):
            try: cv.yview_scroll(-1 if (getattr(e, "delta", 0) > 0 or getattr(e, "num", 0) == 4) else 1, "units")
            except Exception: pass
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"): w.bind(ev, wheel)
        fA = ttk.LabelFrame(body, text=" ① 없어도 되는 것 — 지워도 잃는 게 없어요 "); fA.pack(fill="x", padx=6, pady=6)
        fB = ttk.LabelFrame(body, text=" ② 추출 클립 — 원본에서 잘라낸 사본이라, 비워도 '복구'를 누르면 똑같이 다시 만들어져요 "); fB.pack(fill="x", padx=6, pady=6)
        fC = ttk.LabelFrame(body, text=" ③ 편 통째로 다른 드라이브에 보관 — 파일을 그대로 옮겨요 (외장하드·USB). '되돌려 놓기'로 원래 자리에 "); fC.pack(fill="x", padx=6, pady=6)
        rowsA, rowsB, rowsC = [], [], []; totA = tk.StringVar(value="")
        ui = dict(w=w, rowsA=rowsA, rowsB=rowsB, rowsC=rowsC, ready=False); self._space_ui = ui
        def refresh_tot(*_): totA.set("체크한 것 합계  " + gb(sum(it["size"] for it, v in rowsA if v.get())))
        def fill(items, clips, eps, moved, rb, refs_ok):
            try: du = shutil.disk_usage(env.desk); head.set(f"남은 공간 {du.free / 1e9:.1f}GB   (전체 {du.total / 1e9:.0f}GB 중 {du.used / 1e9:.0f}GB 사용)")
            except OSError: head.set("용량 진단")
            for it in items:
                v = tk.BooleanVar(value=it["default"]); fr = ttk.Frame(fA); fr.pack(fill="x", padx=8, pady=2)
                ttk.Checkbutton(fr, text=f"{it['title']}    {gb(it['size'])}", variable=v, command=refresh_tot).pack(anchor="w")
                ttk.Label(fr, text="      " + it["note"] + ("" if it["default"] else "   ※ 기본은 꺼둠"), foreground="gray").pack(anchor="w")
                rowsA.append((it, v))
            if not items: ttk.Label(fA, text="지금은 지울 게 없어요.", foreground="gray").pack(anchor="w", padx=8, pady=4)
            if not refs_ok: ttk.Label(fA, text="※ 캡컷 프로젝트를 못 찾았거나 다 읽지 못해서 '같은 파일 사본 정리'는 하지 않았어요 (캡컷이 쓰는 파일을 지울까 봐).", foreground="#a05000").pack(anchor="w", padx=8)
            b = ttk.Frame(fA); b.pack(fill="x", padx=8, pady=6)
            ui["b_clean"] = ttk.Button(b, text="체크한 것 정리", command=do_clean); ui["b_clean"].pack(side="left"); ttk.Label(b, textvariable=totA).pack(side="left", padx=10)
            if rb > 100_000_000: ui["b_rb"] = ttk.Button(b, text=f"윈도우 휴지통 비우기 ({gb(rb)})", command=do_recycle); ui["b_rb"].pack(side="right")
            refresh_tot()
            for c in clips:
                v = tk.BooleanVar(value=False); rel = f"{c['ep']} / {os.path.basename(c['d'])}"
                use = "" if c["used"] is None else ("  ·  캡컷이 쓰는 중 (비우면 빨갛게 뜨고, 복구하면 돌아옴)" if c["used"] else "  ·  캡컷에서 안 씀")
                parts = []
                if c["have"]: parts.append(f"클립 {c['have']}개 {gb(c['size'])}{use}")
                if c["gone"]: parts.append(f"비워둠 {c['gone']}개 (복구 가능)")
                if not c["src"]: parts.append("원본이 없어서 비우기·복구 불가")
                ttk.Checkbutton(fB, text=f"{rel}    " + "  /  ".join(parts or ["클립 없음"]), variable=v).pack(anchor="w", padx=8, pady=1); rowsB.append((c, v))
            if not clips: ttk.Label(fB, text="추출 클립 폴더가 없어요.", foreground="gray").pack(anchor="w", padx=8, pady=4)
            else:
                ttk.Label(fB, text="      비울 때 클립마다 '지금 원본으로 똑같이 다시 나오는지' 장면을 대조해서, 확인된 것만 지워요. 복구는 클립 수만큼 시간이 걸려요.", foreground="gray").pack(anchor="w", padx=8)
                b = ttk.Frame(fB); b.pack(fill="x", padx=8, pady=6)
                ui["b_empty"] = ttk.Button(b, text="체크한 것 비우기", command=do_empty); ui["b_empty"].pack(side="left"); ui["b_restore"] = ttk.Button(b, text="체크한 것 복구", command=do_restore); ui["b_restore"].pack(side="left", padx=8)
            for name, size in eps:
                if name in moved and not size: continue
                v = tk.BooleanVar(value=False); ttk.Checkbutton(fC, text=f"{name}    {gb(size)}" + ("   (일부는 보관 드라이브에 있음 — 옮기기를 다시 누르면 이어서 해요)" if name in moved else ""), variable=v).pack(anchor="w", padx=8, pady=1); rowsC.append((name, v, None))
            for name, dst in moved.items():
                v = tk.BooleanVar(value=False); here = os.path.isdir(dst)
                ttk.Checkbutton(fC, text=f"{name}    보관 중 → {dst}" + ("" if here else "   (지금 그 드라이브가 안 보여요)"), variable=v).pack(anchor="w", padx=8, pady=1); rowsC.append((name, v, dst))
            if not eps and not moved: ttk.Label(fC, text="바탕화면\\포커프로젝트 폴더에 편이 없어요.", foreground="gray").pack(anchor="w", padx=8, pady=4)
            else:
                b = ttk.Frame(fC); b.pack(fill="x", padx=8, pady=6)
                ui["b_out"] = ttk.Button(b, text="체크한 편 옮기기", command=do_move); ui["b_out"].pack(side="left"); ui["b_back"] = ttk.Button(b, text="체크한 편 되돌려 놓기", command=do_back); ui["b_back"].pack(side="left", padx=8)
            ui["ready"] = True
        def scan():
            try:
                items, refs = space.scan_safe(env, self.status); clips = []
                for ep, d, rec in space.clip_folders(env.proj):
                    have, gone, size = space.clip_state(d, rec)
                    clips.append(dict(ep=ep, d=d, rec=rec, have=len(have), gone=len(gone), size=size, src=bool(space.find_source(d, rec.values())), used=space.dir_used(d, refs) if refs.complete else None))
                moved = space.moved_clean(env, self.s.setdefault("moved", {}))
                eps = [(n, space.tree_size(os.path.join(env.proj, n))) for n in sorted(os.listdir(env.proj)) if os.path.isdir(os.path.join(env.proj, n))] if os.path.isdir(env.proj) else []
                rb = space.recycle_size(); ok = refs.complete
            except Exception as ex:
                self.status(""); self.q.put(("call", lambda: head.set(f"살펴보다 멈췄어요: {ex}") if w.winfo_exists() else None)); return
            self.status(""); self.q.put(("call", lambda: fill(items, clips, eps, moved, rb, ok) if w.winfo_exists() else None))
        threading.Thread(target=scan, daemon=True).start()
        def left(): self.log(f"   남은 공간 {self.free_gb():.1f}GB"); self.q.put(("call", self.tick_free_once))
        def do_clean():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            pick = [it for it, v in rowsA if v.get()]
            if not pick: messagebox.showinfo("안내", "정리할 항목을 체크해 주세요.", parent=w); return
            cc = any(it["kind"] in ("capcut_cache", "capcut_old") for it in pick)
            if cc and space.capcut_running(): messagebox.showinfo("안내", "캡컷이 켜져 있어요.\n캡컷을 완전히 끄고 다시 눌러주세요. (캡컷 관련 항목 때문에)", parent=w); return
            msg = "아래 항목을 지워요:\n\n" + "\n".join(f" · {it['title']}  {gb(it['size'])}" for it in pick)
            if any(it["kind"] == "capcut_old" for it in pick): msg += "\n\n※ '캡컷 예전 버전'은 인터넷 사례로는 문제가 없었지만 이 PC에서 직접 시험해 본 항목은 아니에요. 혹시 캡컷이 안 켜지면 캡컷을 다시 설치하면 되고, 프로젝트는 그대로 남아요."
            if not messagebox.askyesno("확인", msg + "\n\n계속할까요?", parent=w): return
            w.destroy()
            def job():
                self.log("용량 정리 시작"); freed = space.apply_safe(env, pick, self.log, self.status); self.log(f"✔ 정리 끝: {gb(freed)} 확보"); left()
            self.run_job(job)
        def do_recycle():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            if not messagebox.askyesno("확인", "윈도우 휴지통을 비워요.\n휴지통에 있던 건 다시 못 꺼내요. 계속할까요?", parent=w): return
            w.destroy()
            def job():
                self.log("휴지통을 비웠어요." if space.recycle_empty() else "휴지통 비우기 실패 — 바탕화면 휴지통을 오른쪽 클릭해서 직접 비워주세요."); left()
            self.run_job(job)
        def do_empty():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            pick = [c for c, v in rowsB if v.get() and c["have"] and c["src"]]
            if not pick: messagebox.showinfo("안내", "비울 클립 폴더를 체크해 주세요.\n(원본이 없는 편은 나중에 복구할 수 없어서 비울 수 없어요)", parent=w); return
            if not messagebox.askyesno("확인", "체크한 폴더의 추출 클립을 지워요.\n· 원본 영상은 그대로 둬요\n· '복구'를 누르면 똑같이 다시 만들어져요\n· 지금 원본으로 똑같이 안 나오는 클립은 자동으로 남겨둬요\n\n캡컷은 껐나요? 계속할까요?", parent=w): return
            w.destroy()
            def job():
                tot = 0
                for c in pick: self.log(f"비우는 중: {os.path.basename(c['d'])}"); tot += space.empty_clips(c["d"], c["rec"], self.log, self.status)
                self.log(f"✔ 클립 비우기 끝: {gb(tot)} 확보"); left()
            self.run_job(job)
        def do_restore():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            pick = [c for c, v in rowsB if v.get() and c["gone"]]
            if not pick: messagebox.showinfo("안내", "복구할(비워둔) 클립 폴더를 체크해 주세요.", parent=w); return
            w.destroy()
            def job():
                t = time.time(); bad = 0
                for c in pick:
                    self.log(f"복구 시작: {os.path.basename(c['d'])}")
                    try: bad += space.restore_clips(c["d"], self.log, self.status)[1]
                    except RuntimeError as ex: self.log(f"  ✘ {ex}"); bad += 1
                self.log(f"✔ 복구 끝 ({int((time.time() - t) // 60)}분 걸림). 캡컷을 껐다 켜면 빨간색이 풀려요." if not bad else "△ 복구를 다 못 했어요. 위에 적힌 이유를 확인하세요. (다시 누르면 못 한 것만 다시 해요)"); left()
            self.run_job(job)
        def do_move():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            pick = [n for n, v, dst in rowsC if v.get() and dst is None]
            if not pick: messagebox.showinfo("안내", "옮길 편을 체크해 주세요.", parent=w); return
            base = filedialog.askdirectory(title="보관할 곳 고르기 (외장하드·USB·다른 드라이브)", parent=w)
            if not base: return
            if os.name == "nt" and os.path.splitdrive(os.path.abspath(base))[0].lower() == os.path.splitdrive(os.path.abspath(env.proj))[0].lower():
                messagebox.showinfo("안내", "같은 드라이브로 옮기면 공간이 안 늘어요.\n다른 드라이브(외장하드·USB)를 골라주세요.", parent=w); return
            w.destroy()
            def job():
                moved = self.s.setdefault("moved", {})
                bad = 0
                for n in pick:
                    self.log(f"옮기는 중: {n}")
                    try: space.move_out(env, n, base, moved, self.log, self.status)
                    except (RuntimeError, OSError) as ex: self.log(f"  ✘ {ex}"); bad += 1
                    save_set(self.s)
                self.log("✔ 옮기기 끝. (옮긴 편은 '되돌려 놓기' 전까지 캡컷에서 빨갛게 떠요)" if not bad else "△ 다 못 옮겼어요. 위에 적힌 이유를 확인하세요. (원래 자리 파일은 그대로 있고, 다시 누르면 이어서 해요)"); left()
            self.run_job(job)
        def do_back():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            pick = [n for n, v, dst in rowsC if v.get() and dst]
            if not pick: messagebox.showinfo("안내", "되돌릴(보관 중인) 편을 체크해 주세요.", parent=w); return
            w.destroy()
            def job():
                moved = self.s.setdefault("moved", {})
                bad = 0
                for n in pick:
                    self.log(f"되돌리는 중: {n}")
                    try:
                        space.move_back(env, n, moved, self.log, self.status)
                        if n in moved: bad += 1
                    except (RuntimeError, OSError) as ex: self.log(f"  ✘ {ex}"); bad += 1
                    save_set(self.s)
                self.log("✔ 되돌리기 끝. 캡컷을 껐다 켜면 그대로 열려요." if not bad else "△ 다 못 되돌렸어요. 위에 적힌 이유를 확인하세요. (보관한 파일은 그대로 있어요)"); left()
            self.run_job(job)
        def do_overview():
            if self.busy: messagebox.showinfo("안내", "지금 다른 작업이 돌아가는 중이에요. 끝나고 눌러주세요.", parent=w); return
            root = os.environ.get("ATOZ_OVERVIEW_ROOT") or ((os.path.splitdrive(os.path.abspath(env.home))[0] + os.sep) if os.name == "nt" else env.home)
            w.destroy()
            def job():
                self.log(f"어디가 용량을 먹는지 살펴보는 중: {root}  (몇 분 걸릴 수 있어요. 아무것도 지우지 않아요)")
                td, tf, total = space.overview(root, self.status); refs = space.capcut_refs(env)
                txt = space.overview_text(root, td, tf, total, refs); self.q.put(("call", lambda: self.show_text("용량 살펴보기 결과", txt, "이 내용을 복사해서 클로드에게 붙여넣으면, 뭘 지워도 되는지 같이 봐줘요.")))
                self.log("✔ 살펴보기 끝 — 결과 창을 확인하세요.")
            self.run_job(job)
        ui.update(do_clean=do_clean, do_empty=do_empty, do_restore=do_restore, do_move=do_move, do_back=do_back, do_overview=do_overview)
        ttk.Button(bot, text="어디가 용량을 먹는지 전체 살펴보기 (보기만)", command=do_overview).pack(side="left")
        ttk.Button(bot, text="닫기", command=w.destroy).pack(side="right")

    def tick_free_once(self):
        g = self.free_gb()
        try: self.free_l.config(text=f"남은 공간 {g:.1f}GB" + ("  ← 부족! '용량 진단'을 눌러보세요" if g < 10 else ""), fg="#c00000" if g < 10 else "#555555")
        except Exception: pass

    def show_text(self, title, txt, hint=""):
        w = tk.Toplevel(self); w.title(title); w.geometry("900x640")
        b = ttk.Frame(w); b.pack(fill="x", side="bottom", padx=10, pady=8)
        def cp(): self.clipboard_clear(); self.clipboard_append(txt); btn.config(text="복사됨 ✔")
        btn = ttk.Button(b, text="전체 복사", command=cp); btn.pack(side="left"); ttk.Label(b, text=hint, foreground="gray").pack(side="left", padx=10); ttk.Button(b, text="닫기", command=w.destroy).pack(side="right")
        sb = ttk.Scrollbar(w); sb.pack(side="right", fill="y")
        t = tk.Text(w, wrap="none", padx=10, pady=8, yscrollcommand=sb.set); t.pack(fill="both", expand=True); sb.config(command=t.yview); t.insert("1.0", txt); t.config(state="disabled")
        self._text_ui = (w, txt)

    def do_backup(self):
        self.run_job(lambda: backup_capcut(self.log))

    def daily_backup(self):
        try:
            if self.s.get("backup_day") == time.strftime("%Y-%m-%d"): return
            if backup_capcut(self.log, quiet=True): self.s["backup_day"] = time.strftime("%Y-%m-%d"); save_set(self.s)
        except Exception: pass

    def do_update(self):
        def job():
            try: ch, msg = self_update()
            except Exception as ex: self.log(f"업데이트 확인 실패 (인터넷 연결 확인): {ex}"); return
            if not ch: self.log(f"지금이 최신이에요. (v{VERSION})"); return
            self.log("★ " + msg + "  → 프로그램을 다시 켤게요."); time.sleep(1.2)
            self.q.put(("call", lambda: relaunch(msg)))
        self.run_job(job)


def relaunch(msg=""):
    env = dict(os.environ); env["ATOZ_UPDATED"] = msg or "업데이트됐어요."
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.WinDLL("kernel32"); k.CloseHandle.argtypes = [ctypes.c_void_p]; k.CloseHandle(_LOCK)
        else: _LOCK.close()
    except Exception: pass
    subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=HERE, env=env); os._exit(0)


def main():
    if not single_instance():
        r = tk.Tk(); r.withdraw(); messagebox.showinfo("아토즈 편집도구", "이미 켜져 있어요.\n작업표시줄에서 '아토즈 편집도구' 창을 찾아보세요."); return
    if not os.environ.get("ATOZ_UPDATED") and not os.environ.get("ATOZ_NO_UPDATE"):
        try:
            ch, msg = self_update()
            if ch: relaunch(msg)
        except Exception: pass
    App().mainloop()


if __name__ == "__main__":
    try: main()
    except SystemExit: raise
    except Exception:
        try:
            with open(os.path.join(HERE, "오류.txt"), "a", encoding="utf-8") as f: f.write(time.strftime("%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
            r = tk.Tk(); r.withdraw(); messagebox.showerror("아토즈 편집도구", "프로그램이 켜지다 멈췄어요.\n도구 폴더의 오류.txt 를 클로드에게 보내주세요.\n\n" + traceback.format_exc()[-600:])
        except Exception: pass

# -*- coding: utf-8 -*-
"""아토즈 편집도구 — ① 영상 받기 ② 라이트 만들기 ③ 굽기 ④ 캡컷 빨간색 복구"""
import os, sys, json, time, glob, queue, shutil, threading, subprocess, traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import re, hashlib, zipfile, urllib.request

VERSION = "2.2"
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


def mmss(t):
    t = int(t); return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def probe_dur(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        return float(r.stdout.strip())
    except Exception: return 0.0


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


def make_light(src, log, status=lambda m: None):
    """나한테(클로드) 보낼 작은 영상. 반환: 만든 파일 경로"""
    os.makedirs(SEND_DIR, exist_ok=True)
    dst = os.path.join(SEND_DIR, light_name(src)); dur = probe_dur(src)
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


CUT_LOG = "_자른기록.json"       # 추출 클립 폴더에 있는 '어디를 잘랐는지' 기록
EMPTY_LOG = "_비움.json"


def folder_size(d):
    tot = 0
    for dp, dns, fs in os.walk(d):
        for f in fs:
            try: tot += os.path.getsize(os.path.join(dp, f))
            except OSError: pass
    return tot


def clip_folders(root):
    """포커프로젝트 안의 추출 클립 폴더들: [(편 이름, 폴더 경로, 기록)]"""
    out = []
    for ep in sorted(os.listdir(root)):
        epd = os.path.join(root, ep)
        if not os.path.isdir(epd): continue
        for sub in sorted(os.listdir(epd)):
            d = os.path.join(epd, sub); rec = os.path.join(d, CUT_LOG)
            if os.path.isdir(d) and os.path.isfile(rec):
                try: out.append((ep, d, json.load(open(rec, encoding="utf-8"))))
                except Exception: pass
    return out


def capcut_used_paths():
    """캡컷 프로젝트들이 쓰는 파일 경로 (소문자, / 로 통일). 못 읽으면 None"""
    try:
        import capcut_fix
        allp = set()
        for r in capcut_fix.draft_roots():
            for ps in capcut_fix.project_paths(r).values(): allp |= ps
        return {q.replace("\\", "/").lower() for q in allp} if allp else None
    except Exception: return None


def recut(src, out, key):
    """기록(key)대로 원본에서 클립 하나를 다시 자름 — 처음 자를 때와 같은 설정"""
    parts = key.split("|"); span = parts[0]; vf = None
    if len(parts) >= 3:
        ow, oh = parts[1].split("x"); top = float(parts[2])
        vf = (f"crop=iw:2*trunc(iw*{oh}/{ow}/2):0:min(ih-2*trunc(iw*{oh}/{ow}/2)\\,trunc(ih*{top}/1080)),scale={ow}:{oh}:flags=lanczos,setsar=1")
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    tmp = out + ".작업중.mp4"
    if span.startswith("P"):
        pcs = [tuple(float(v) for v in x.rsplit("-", 1)) for x in span[1:].split(",")]
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error"]
        for x, y in pcs: cmd += ["-ss", f"{x:.3f}", "-t", f"{y - x:.3f}", "-i", src]
        fc = "".join(f"[{k}:v:0]setpts=PTS-STARTPTS[v{k}];[{k}:a:0]asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.04,afade=t=out:st={max(0.0, y - x - 0.06):.3f}:d=0.06[a{k}];" for k, (x, y) in enumerate(pcs))
        fc += "".join(f"[v{k}][a{k}]" for k in range(len(pcs))) + f"concat=n={len(pcs)}:v=1:a=1[vc][ac]"
        if vf: fc += f";[vc]{vf}[vo]"
        cmd += ["-filter_complex", fc, "-map", "[vo]" if vf else "[vc]", "-map", "[ac]"] + enc + [tmp]
    else:
        x, y = (float(v) for v in span.rsplit("-", 1))
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{x:.3f}", "-t", f"{y - x:.3f}", "-i", src] + (["-vf", vf] if vf else []) + enc + [tmp]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **NOWIN)
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 1000:
        try: os.remove(tmp)
        except OSError: pass
        raise RuntimeError((r.stderr or "").strip()[-200:] or "ffmpeg 실패")
    os.replace(tmp, out)


def _need_len(keys):
    """기록에 적힌 시각 중 가장 뒤 (초) — 원본이 이보다 짧으면 다른 영상임"""
    m = 0.0
    for key in keys:
        span = str(key).split("|")[0]
        for x in (span[1:].split(",") if span.startswith("P") else [span]):
            try: m = max(m, float(x.rsplit("-", 1)[1]))
            except Exception: pass
    return m


def find_source(d, keys=()):
    """클립 폴더 d 의 원본 영상: 같은 편 폴더의 원본.mp4, 없으면 길이가 맞는 가장 큰 영상"""
    ep = os.path.dirname(d); need = _need_len(keys)
    def fits(q):
        if not need: return True
        dur = probe_dur(q)
        return bool(dur) and dur >= need - 2
    q = os.path.join(ep, "원본.mp4")
    if os.path.isfile(q) and fits(q): return q
    c = [os.path.join(ep, f) for f in os.listdir(ep) if f.lower().endswith((".mp4", ".mkv", ".webm")) and os.path.isfile(os.path.join(ep, f))]
    for x in sorted(c, key=os.path.getsize, reverse=True):
        if fits(x): return x
    return None


def empty_clips(d, rec, log):
    """추출 클립 지우기 (기록은 남김 → 나중에 원본에서 똑같이 다시 만들 수 있음). 반환: 확보한 바이트"""
    src = find_source(d, rec.values())
    if not src: log(f"  건너뜀: 이 편의 원본 영상이 없어서 나중에 복구할 수 없어요 → 지우지 않음 ({os.path.basename(d)})"); return 0
    try: emp = json.load(open(os.path.join(d, EMPTY_LOG), encoding="utf-8"))
    except Exception: emp = {}
    freed = 0; n = 0
    for nm, key in rec.items():
        q = os.path.join(d, nm + ".mp4")
        if not os.path.isfile(q): continue
        sz = os.path.getsize(q)
        try: os.remove(q)
        except OSError: log(f"  못 지움 (캡컷이 쓰는 중? 캡컷을 끄고 다시): {nm}"); continue
        emp[nm] = key; freed += sz; n += 1
        json.dump(emp, open(os.path.join(d, EMPTY_LOG), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    log(f"  ✔ 비움: {os.path.basename(d)}  클립 {n}개, {freed / 1e9:.2f}GB")
    return freed


def restore_clips(d, log, status=lambda m: None):
    """비운 클립을 원본에서 다시 만들기. 반환: (만든 개수, 실패 개수)"""
    try: emp = json.load(open(os.path.join(d, EMPTY_LOG), encoding="utf-8"))
    except Exception: emp = {}
    src = find_source(d, emp.values())
    if not src: raise RuntimeError("원본 영상이 없어요. ① 영상 받기로 같은 이름으로 다시 받은 뒤 복구를 누르세요.")
    ok = fail = 0; names = list(emp.items())
    for k, (nm, key) in enumerate(names, 1):
        status(f"클립 복구 중 {k}/{len(names)}  {nm}")
        try: recut(src, os.path.join(d, nm + ".mp4"), key); ok += 1; del emp[nm]
        except Exception as ex: fail += 1; log(f"  실패: {nm}  {ex}")
        json.dump(emp, open(os.path.join(d, EMPTY_LOG), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    if not emp:
        try: os.remove(os.path.join(d, EMPTY_LOG))
        except OSError: pass
    status(""); log(f"  ✔ 복구: {os.path.basename(d)}  클립 {ok}개" + (f", 실패 {fail}개" if fail else ""))
    return ok, fail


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


def find_plans():
    """굽기 데이터 후보 (도구 폴더 + 다운로드 폴더), 새것부터"""
    os.makedirs(PLAN_DIR, exist_ok=True); out = []
    for d in (PLAN_DIR, os.path.join(HOME, "Downloads")):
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
                if stem.endswith("_light") or "_도장완료" in stem or "_샘플1분" in stem or "_도장만" in stem or stem == "원본": continue
                seen.add(q)
                try:
                    mt = os.path.getmtime(q)
                    if now - mt < 30 * 86400 and os.path.getsize(q) > 1_000_000: cands.append((mt, q))
                except OSError: pass
    for mt, q in sorted(cands, reverse=True)[:60]:
        if abs(probe_dur(q) - dur) <= 1.0: return q
    return None


class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(f"아토즈 편집도구  v{VERSION}"); self.geometry("900x820"); self.minsize(780, 700)
        self.s = load_set(); self.q = queue.Queue(); self.busy = False; self.plans = []
        for d in (SEND_DIR, PLAN_DIR): os.makedirs(d, exist_ok=True)
        pad = dict(padx=10, pady=5)
        # ① 받기
        f1 = ttk.LabelFrame(self, text=" ① 영상 받기 (유튜브) "); f1.pack(fill="x", **pad)
        r = ttk.Frame(f1); r.pack(fill="x", padx=8, pady=4)
        ttk.Label(r, text="주소", width=6).pack(side="left"); self.url = tk.StringVar(); ttk.Entry(r, textvariable=self.url).pack(side="left", fill="x", expand=True)
        r = ttk.Frame(f1); r.pack(fill="x", padx=8, pady=4)
        ttk.Label(r, text="이름", width=6).pack(side="left"); self.name = tk.StringVar(value=time.strftime("%m%d_") + "이윤열"); ttk.Entry(r, textvariable=self.name, width=28).pack(side="left")
        self.auto_light = tk.BooleanVar(value=self.s.get("auto_light", True)); ttk.Checkbutton(r, text="받은 뒤 라이트도 바로 만들기", variable=self.auto_light).pack(side="left", padx=12)
        self.b_dl = ttk.Button(r, text="받기", command=self.do_download); self.b_dl.pack(side="right")
        ttk.Button(r, text="쿠키 넣기", command=self.put_cookie).pack(side="right", padx=6)
        self.ck_var = tk.StringVar(); ttk.Label(f1, textvariable=self.ck_var, foreground="gray").pack(anchor="w", padx=8, pady=(0, 4)); self.refresh_ck()
        # ② 라이트
        f2 = ttk.LabelFrame(self, text=" ② 라이트 만들기 (클로드에게 보낼 작은 영상) "); f2.pack(fill="x", **pad)
        r = ttk.Frame(f2); r.pack(fill="x", padx=8, pady=6)
        self.b_li = ttk.Button(r, text="영상 고르고 만들기", command=self.do_light); self.b_li.pack(side="left")
        ttk.Button(r, text="보낼 파일 폴더 열기", command=lambda: self.open_dir(SEND_DIR)).pack(side="left", padx=8)
        ttk.Label(r, text="컷한 영상은: 메인 트랙만 켜고 · 게임 소리 켜고 · 2342×1080 30프레임", foreground="gray").pack(side="left", padx=8)
        # ③ 굽기
        f3 = ttk.LabelFrame(self, text=" ③ 굽기 (도장 · 현재 금액 · 전환) "); f3.pack(fill="x", **pad)
        r = ttk.Frame(f3); r.pack(fill="x", padx=8, pady=4)
        ttk.Label(r, text="굽기 데이터", width=10).pack(side="left"); self.plan_cb = ttk.Combobox(r, state="readonly"); self.plan_cb.pack(side="left", fill="x", expand=True)
        ttk.Button(r, text="새로고침", command=self.refresh_plans).pack(side="left", padx=6)
        r = ttk.Frame(f3); r.pack(fill="x", padx=8, pady=4)
        self.mode = tk.StringVar(value="full")
        for txt, v in (("전체 굽기", "full"), ("1분 샘플만", "sample"), ("도장만 투명 영상", "overlay")): ttk.Radiobutton(r, text=txt, variable=self.mode, value=v).pack(side="left", padx=(0, 12))
        self.b_bk = ttk.Button(r, text="굽기", command=self.do_bake); self.b_bk.pack(side="right")
        ttk.Label(f3, text="굽기 데이터(다운로드 폴더)와 내보낸 영상을 알아서 찾아요. 못 찾을 때만 영상을 물어봐요.", foreground="gray").pack(anchor="w", padx=8, pady=(0, 4))
        # ④ 복구
        f4 = ttk.LabelFrame(self, text=" ④ 캡컷 빨간색(미디어 분실) 복구 "); f4.pack(fill="x", **pad)
        r = ttk.Frame(f4); r.pack(fill="x", padx=8, pady=6)
        self.b_fx = ttk.Button(r, text="복구 실행", command=self.do_fix); self.b_fx.pack(side="left")
        ttk.Label(r, text="캡컷을 먼저 끄고 누르세요. 같은 이름 파일을 찾아 원래 자리에 넣어줘요.", foreground="gray").pack(side="left", padx=8)
        f5 = ttk.LabelFrame(self, text=" 도우미 "); f5.pack(fill="x", **pad)
        r = ttk.Frame(f5); r.pack(fill="x", padx=8, pady=6)
        ttk.Button(r, text="대표님 기준 체크리스트", command=self.show_rules).pack(side="left")
        self.b_bu = ttk.Button(r, text="캡컷 프로젝트 백업", command=self.do_backup); self.b_bu.pack(side="left", padx=8)
        ttk.Button(r, text="백업 폴더 열기", command=lambda: (os.makedirs(BACKUP_DIR, exist_ok=True), self.open_dir(BACKUP_DIR))).pack(side="left")
        ttk.Button(r, text="용량 정리", command=self.show_archive).pack(side="left", padx=8)
        ttk.Button(r, text="업데이트 확인", command=self.do_update).pack(side="right")
        try:
            ico = os.path.join(HERE, "atoz.ico")
            if os.name == "nt" and os.path.exists(ico): self.iconbitmap(ico)
        except Exception: pass
        # 기록
        self.st = tk.StringVar(); ttk.Label(self, textvariable=self.st, anchor="w", relief="sunken").pack(fill="x", side="bottom")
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
            sys.stdout = sys.stderr = W()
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
                sys.stdout, sys.stderr = old; self.status("")
                def done():
                    self.busy = False
                    for b in (self.b_dl, self.b_li, self.b_bk, self.b_fx, self.b_bu): b.config(state="normal")
                self.q.put(("call", done))
        threading.Thread(target=job, daemon=True).start()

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
        url = self.url.get().strip(); name = self.name.get().strip()
        if "http" not in url: messagebox.showinfo("안내", "유튜브 주소를 붙여넣어 주세요."); return
        for ch in '\\/:*?"<>|': name = name.replace(ch, "_")
        if not name: messagebox.showinfo("안내", "이름을 적어주세요. (예: 1129_이윤열3화)"); return
        proj = os.path.join(desktop(), "포커프로젝트", name); out = os.path.join(proj, "원본.mp4")
        if os.path.exists(out) and not messagebox.askyesno("확인", f"이미 받은 영상이 있어요.\n{out}\n\n지우고 다시 받을까요?"): return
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
                dst = make_light(out, self.log, self.status); self.after_light(dst)
        self.run_job(job)

    # ---------- ② 라이트
    def do_light(self):
        src = filedialog.askopenfilename(title="라이트로 만들 영상 고르기", initialdir=self.s.get("last_dir") or desktop(), filetypes=[("영상", "*.mp4 *.mov *.mkv *.webm"), ("전체", "*.*")])
        if not src: return
        self.s["last_dir"] = os.path.dirname(src); save_set(self.s)
        def job():
            dst = make_light(src, self.log, self.status); self.after_light(dst)
        self.run_job(job)

    def after_light(self, dst):
        def ui():
            try: self.clipboard_clear(); self.clipboard_append(dst)
            except Exception: pass
            self.open_dir(SEND_DIR, dst)
        self.q.put(("call", ui))
        self.log("→ 열린 폴더의 파일을 클로드 채팅창에 끌어다 놓으세요. (파일 선택 창에서는 Ctrl+V → Enter 로도 돼요)")

    # ---------- ③ 굽기
    def refresh_plans(self):
        self.plans = find_plans()
        vals = [f"{j.get('name', os.path.basename(p))}   ·   {mmss(j['dur'])}   ·   도장 {len(j['stamps'])}개   ·   {time.strftime('%m/%d %H:%M', time.localtime(mt))}" for mt, p, j in self.plans]
        self.plan_cb["values"] = vals
        if vals: self.plan_cb.current(0)
        else: self.plan_cb.set("(아직 없음 — 클로드가 준 굽기데이터 파일을 다운로드 폴더에 받으세요)")

    def do_bake(self):
        self.refresh_plans()
        if not self.plans: messagebox.showinfo("안내", "굽기 데이터가 없어요.\n클로드가 준 '굽기데이터_○○.json' 파일을 받은 뒤 다시 눌러주세요."); return
        mt, pp, plan = self.plans[max(0, self.plan_cb.current())]
        src = find_video(plan["dur"], [self.s.get("last_dir")])
        if src: self.log(f"구울 영상을 찾았어요: {src}")
        else:
            src = filedialog.askopenfilename(title=f"구울 영상 고르기 — 캡컷에서 내보낸 원래 화질 영상 ({mmss(plan['dur'])}짜리)", initialdir=self.s.get("last_dir") or desktop(), filetypes=[("영상", "*.mp4 *.mov"), ("전체", "*.*")])
        if not src: return
        if src.lower().endswith("_light.mp4") and not messagebox.askyesno("확인", "이건 라이트(저화질) 파일 같아요.\n굽기는 캡컷에서 내보낸 원래 화질 영상으로 해야 해요.\n\n그래도 이 파일로 구울까요?"): return
        self.s["last_dir"] = os.path.dirname(src); save_set(self.s); mode = self.mode.get()
        def job():
            import bake
            self.log(f"굽기 시작: {os.path.basename(src)}  ←  {plan.get('name', '')}"); t = time.time()
            dst, A = bake.run(src, mode, plan=plan)
            self.log(f"\n✔ 끝! {int((time.time() - t) // 60)}분 {int((time.time() - t) % 60)}초 걸림  ·  도장 {len(A['stamps'])}개" + ("" if mode == "overlay" else f", 전환 {len(A['cuts'])}개"))
            self.log(f"만든 파일: {dst}")
            if mode == "sample": self.log("→ 샘플이 괜찮으면 '전체 굽기'를 고르고 같은 영상으로 한 번 더 누르세요.")
            elif mode == "full": self.log("→ 캡컷: 이 파일을 메인 트랙 바로 위 0초에 올리고, 메인 트랙 소리를 끈 뒤, 자막·그림 트랙을 다시 켜세요.")
            else: self.log("→ 캡컷: 이 파일을 맨 위 트랙 0초에 올리세요 (크기 100% 그대로).")
            def ui():
                if mode == "sample" and os.name == "nt":
                    try: os.startfile(dst); return
                    except Exception: pass
                self.open_dir(os.path.dirname(dst), dst)
            self.q.put(("call", ui))
        self.run_job(job)

    # ---------- ④ 복구
    def do_fix(self):
        if not messagebox.askokcancel("확인", "캡컷을 완전히 껐나요?\n(켜져 있으면 끄고 '확인'을 누르세요)"): return
        def job():
            import capcut_fix
            capcut_fix.main()
        self.run_job(job)


    # ---------- 도우미
    def show_rules(self):
        w = tk.Toplevel(self); w.title("대표님 기준 체크리스트"); w.geometry("560x560")
        t = tk.Text(w, wrap="word", padx=12, pady=10); t.pack(fill="both", expand=True); t.insert("1.0", RULES); t.config(state="disabled")

    def show_archive(self):
        root = os.path.join(desktop(), "포커프로젝트")
        if not os.path.isdir(root): messagebox.showinfo("안내", "바탕화면에 '포커프로젝트' 폴더가 없어요."); return
        w = tk.Toplevel(self); w.title("용량 정리 — 화질 그대로, 언제든 되돌리기"); w.geometry("860x640"); w.transient(self)
        info = tk.StringVar(value="용량 계산 중..."); ttk.Label(w, textvariable=info, foreground="gray").pack(anchor="w", padx=12, pady=(10, 2))
        f1 = ttk.LabelFrame(w, text=" 1. 추출 클립 비우기 — 원본에서 잘라낸 사본이라, 지워도 '복구'를 누르면 똑같이 다시 만들어져요 "); f1.pack(fill="both", expand=True, padx=12, pady=6)
        box1 = ttk.Frame(f1); box1.pack(fill="both", expand=True, padx=8, pady=4)
        f2 = ttk.LabelFrame(w, text=" 2. 편 통째로 다른 드라이브에 보관 — 파일을 그대로 옮겨요 (외장하드·USB·D드라이브). '되돌려 놓기'로 원래 자리에 "); f2.pack(fill="both", expand=True, padx=12, pady=6)
        box2 = ttk.Frame(f2); box2.pack(fill="both", expand=True, padx=8, pady=4)
        rows1 = []; rows2 = []
        def fill(clips, eps, used):
            moved = self.s.get("moved", {})
            for ep, d, rec, size, n_emp, n_have in clips:
                v = tk.BooleanVar(value=False); rel = f"{ep} / {os.path.basename(d)}"
                key = d.replace("\\", "/").lower()
                use = "" if used is None else ("  ·  캡컷이 쓰는 중 (비우면 빨갛게 뜨고, 복구하면 돌아옴)" if any(q.startswith(key + "/") for q in used) else "  ·  캡컷에서 안 씀 (비워도 영향 없음)")
                txt = f"{rel}    클립 {n_have}개 {size / 1e9:.2f}GB{use}" if n_have else f"{rel}    비워둠 (클립 {n_emp}개 복구 가능)"
                ttk.Checkbutton(box1, text=txt, variable=v).pack(anchor="w", pady=1); rows1.append((d, rec, v, n_have, n_emp))
            if not clips: ttk.Label(box1, text="추출 클립 폴더가 없어요.", foreground="gray").pack(anchor="w")
            for name, size in eps:
                v = tk.BooleanVar(value=False)
                ttk.Checkbutton(box2, text=f"{name}    {size / 1e9:.2f}GB", variable=v).pack(anchor="w", pady=1); rows2.append((name, v, None))
            for name, dst in moved.items():
                v = tk.BooleanVar(value=False); here = os.path.isdir(dst)
                ttk.Checkbutton(box2, text=f"{name}    보관 중 → {dst}" + ("" if here else "   (지금 그 드라이브가 안 보여요)"), variable=v).pack(anchor="w", pady=1); rows2.append((name, v, dst))
            info.set(f"남은 디스크 공간 {shutil.disk_usage(root).free / 1e9:.1f}GB   ·   영상은 화질을 낮추지 않고는 더 못 줄여서, '다시 만들 수 있는 것 지우기'와 '옮기기'만 넣었어요.")
        def scan():
            clips = []
            for ep, d, rec in clip_folders(root):
                have = [nm for nm in rec if os.path.isfile(os.path.join(d, nm + ".mp4"))]
                try: emp = json.load(open(os.path.join(d, EMPTY_LOG), encoding="utf-8"))
                except Exception: emp = {}
                clips.append((ep, d, rec, sum(os.path.getsize(os.path.join(d, nm + ".mp4")) for nm in have), len(emp), len(have)))
            eps = [(n, folder_size(os.path.join(root, n))) for n in sorted(os.listdir(root)) if os.path.isdir(os.path.join(root, n))]
            used = capcut_used_paths()
            self.q.put(("call", lambda: fill(clips, eps, used) if w.winfo_exists() else None))
        threading.Thread(target=scan, daemon=True).start()
        def do_empty():
            pick = [(d, rec) for d, rec, v, nh, ne in rows1 if v.get() and nh]
            if not pick: messagebox.showinfo("안내", "비울 클립 폴더를 체크해 주세요.", parent=w); return
            if not messagebox.askyesno("확인", "체크한 폴더의 추출 클립을 지워요.\n(원본 영상은 그대로 두고, '복구'를 누르면 똑같이 다시 만들어져요)\n\n캡컷은 껐나요? 계속할까요?", parent=w): return
            w.destroy()
            def job():
                tot = sum(empty_clips(d, rec, self.log) for d, rec in pick)
                self.log(f"✔ 용량 정리 끝: {tot / 1e9:.2f}GB 확보  ·  남은 공간 {shutil.disk_usage(root).free / 1e9:.1f}GB")
            self.run_job(job)
        def do_restore():
            pick = [d for d, rec, v, nh, ne in rows1 if v.get() and ne]
            if not pick: messagebox.showinfo("안내", "복구할(비워둔) 클립 폴더를 체크해 주세요.", parent=w); return
            w.destroy()
            def job():
                t = time.time()
                for d in pick: self.log(f"복구 시작: {os.path.basename(d)}"); restore_clips(d, self.log, self.status)
                self.log(f"✔ 복구 끝 ({int((time.time() - t) // 60)}분 걸림). 캡컷을 껐다 켜면 빨간색이 풀려요.")
            self.run_job(job)
        def do_move():
            pick = [n for n, v, dst in rows2 if v.get() and dst is None]
            if not pick: messagebox.showinfo("안내", "옮길 편을 체크해 주세요.", parent=w); return
            base = filedialog.askdirectory(title="보관할 곳 고르기 (외장하드·USB·다른 드라이브의 폴더)", parent=w)
            if not base: return
            if os.path.splitdrive(os.path.abspath(base))[0].lower() == os.path.splitdrive(os.path.abspath(root))[0].lower() and os.name == "nt":
                messagebox.showinfo("안내", "같은 드라이브로 옮기면 공간이 안 늘어요.\n다른 드라이브(외장하드·USB)를 골라주세요.", parent=w); return
            w.destroy()
            def job():
                for n in pick:
                    src = os.path.join(root, n); dst = os.path.join(base, "포커프로젝트_보관", n); sz = folder_size(src)
                    if os.path.exists(dst): self.log(f"  건너뜀: 그 자리에 이미 같은 이름이 있어요 ({dst})"); continue
                    if shutil.disk_usage(base).free < sz + 200_000_000: self.log(f"  건너뜀: 보관할 곳에 공간이 부족해요 ({n}, {sz / 1e9:.1f}GB 필요)"); continue
                    self.status(f"옮기는 중: {n} ({sz / 1e9:.1f}GB)"); os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copytree(src, dst)
                    if folder_size(dst) != sz: shutil.rmtree(dst, ignore_errors=True); self.log(f"  실패: 복사가 덜 됐어요 → 원래 자리 그대로 둠 ({n})"); continue
                    shutil.rmtree(src); self.s.setdefault("moved", {})[n] = dst; save_set(self.s)
                    self.log(f"  ✔ 옮김: {n}  {sz / 1e9:.2f}GB → {dst}")
                self.log(f"✔ 끝  ·  남은 공간 {shutil.disk_usage(root).free / 1e9:.1f}GB  (옮긴 편은 '되돌려 놓기' 전까지 캡컷에서 빨갛게 떠요)")
            self.run_job(job)
        def do_back():
            pick = [(n, dst) for n, v, dst in rows2 if v.get() and dst]
            if not pick: messagebox.showinfo("안내", "되돌릴(보관 중인) 편을 체크해 주세요.", parent=w); return
            w.destroy()
            def job():
                for n, dst in pick:
                    src = os.path.join(root, n)
                    if not os.path.isdir(dst): self.log(f"  건너뜀: 보관한 드라이브가 안 보여요. 연결하고 다시 ({dst})"); continue
                    if os.path.exists(src): self.log(f"  건너뜀: 원래 자리에 같은 이름 폴더가 이미 있어요 ({n})"); continue
                    sz = folder_size(dst)
                    if shutil.disk_usage(root).free < sz + 200_000_000: self.log(f"  건너뜀: 이 컴퓨터에 공간이 부족해요 ({n}, {sz / 1e9:.1f}GB 필요)"); continue
                    self.status(f"되돌리는 중: {n} ({sz / 1e9:.1f}GB)"); shutil.copytree(dst, src)
                    if folder_size(src) != sz: shutil.rmtree(src, ignore_errors=True); self.log(f"  실패: 복사가 덜 됐어요 → 보관본 그대로 둠 ({n})"); continue
                    shutil.rmtree(dst); self.s.get("moved", {}).pop(n, None); save_set(self.s)
                    self.log(f"  ✔ 되돌림: {n}  {sz / 1e9:.2f}GB")
                self.log("✔ 끝. 캡컷을 껐다 켜면 그대로 열려요.")
            self.run_job(job)
        b1 = ttk.Frame(f1); b1.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Button(b1, text="체크한 것 비우기", command=do_empty).pack(side="left"); ttk.Button(b1, text="체크한 것 복구", command=do_restore).pack(side="left", padx=8)
        b2 = ttk.Frame(f2); b2.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Button(b2, text="체크한 편 옮기기", command=do_move).pack(side="left"); ttk.Button(b2, text="체크한 편 되돌려 놓기", command=do_back).pack(side="left", padx=8)
        ttk.Button(w, text="닫기", command=w.destroy).pack(side="right", padx=12, pady=8)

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
    subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=HERE, env=env); os._exit(0)


def main():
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

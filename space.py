# -*- coding: utf-8 -*-
"""용량 진단·정리 — 화질은 절대 안 건드림.
규칙: (1) 지우는 건 전부 Guard 한 곳을 지나가고, 허락된 폴더 밖은 못 지움
      (2) 다시 못 만드는 파일은 '완전히 같은 사본이 남아 있을 때'만 지움
      (3) 중간에 꺼져도 어떤 파일이든 최소 한 곳에는 남아 있게 순서를 잡음"""
import os, sys, json, time, re, shutil, hashlib, subprocess

VIDEO = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
BIG_MEDIA = VIDEO + (".mp3", ".wav", ".m4a", ".zip")
CUT_LOG, EMPTY_LOG = "_자른기록.json", "_비움.json"
MOVING = ".옮기는중"
NOWIN = dict(creationflags=0x08000000) if os.name == "nt" else {}
DAY = 86400


def key(p):
    """경로 비교용 (대소문자·역슬래시 차이 무시)"""
    return os.path.abspath(p).replace("\\", "/").rstrip("/").lower()


def under(p, root):
    return key(p).startswith(key(root) + "/")


def gb(n): return f"{n / 1e9:.2f}GB" if n >= 1e8 else f"{n / 1e6:.0f}MB"


def free_bytes(path):
    p = path
    while p and not os.path.exists(p): p = os.path.dirname(p)
    try: return shutil.disk_usage(p or ".").free
    except OSError: return 0


def tree_size(d):
    tot = 0
    try:
        with os.scandir(d) as it:
            for e in it:
                try:
                    if e.is_symlink(): continue
                    if e.is_dir(follow_symlinks=False): tot += tree_size(e.path)
                    else: tot += e.stat(follow_symlinks=False).st_size
                except OSError: pass
    except OSError: pass
    return tot


def is_cloud_only(st):
    """원드라이브 '온라인 전용' 파일 — 읽으면 통째로 내려받으니 건드리지 않음"""
    a = getattr(st, "st_file_attributes", 0)
    return bool(a & 0x1000 or a & 0x400000 or a & 0x40000)


class Env:
    """경로 묶음. 시뮬에서는 가짜 폴더를 넣어 씀"""
    def __init__(self, home=None, la=None, tool=None, desk=None, temp=None):
        self.home = home or os.path.expanduser("~")
        self.la = la or os.environ.get("LOCALAPPDATA") or os.path.join(self.home, "AppData", "Local")
        self.tool = tool or os.path.dirname(os.path.abspath(__file__))
        if desk: self.desk = desk
        else:
            self.desk = self.home
            for d in (os.path.join(self.home, "Desktop"), os.path.join(self.home, "OneDrive", "Desktop"), os.path.join(self.home, "바탕 화면"), os.path.join(self.home, "OneDrive", "바탕 화면")):
                if os.path.isdir(d): self.desk = d; break
        self.temp = temp or os.environ.get("TEMP") or os.path.join(self.la, "Temp")
        self.proj = os.path.join(self.desk, "포커프로젝트")
        self.send = os.path.join(self.tool, "클로드에게_보낼것")
        self.backup = os.path.join(self.tool, "백업")
        self.cc_apps = os.path.join(self.la, "CapCut", "Apps")
        self.cc_cache = os.path.join(self.la, "CapCut", "User Data", "Cache")
        self.cc_drafts = os.path.join(self.la, "CapCut", "User Data", "Projects", "com.lveditor.draft")

    def draft_roots(self):
        c = [self.cc_drafts, os.path.join(self.la, "CapCut Drafts"), os.path.join(self.home, "Documents", "CapCut"), os.path.join(self.home, "Videos", "CapCut")]
        x = os.environ.get("CAPCUT_DRAFTS")
        if x: c.insert(0, x)
        out = []
        for d in c:
            if os.path.isdir(d) and key(d) not in [key(o) for o in out]: out.append(d)
        return out

    def temp_ok(self):
        """임시 폴더가 진짜 임시 폴더처럼 생겼을 때만 건드림 (환경변수가 이상하게 잡힌 PC 대비)"""
        k = key(self.temp); last = k.rsplit("/", 1)[-1]
        return ("temp" in last or "tmp" in last) and k.count("/") >= 2 and not under(self.proj, self.temp) and not under(self.tool, self.temp) and not under(self.desk, self.temp)


class Guard:
    """지우기는 전부 여기로. 허락된 폴더 '안쪽'만, 폴더 자체는 못 지움"""
    def __init__(self, roots):
        self.roots = [r for r in roots if r]; self.freed = 0; self.failed = []

    def ok(self, p):
        return any(under(p, r) for r in self.roots)

    def rm(self, p):
        """파일 하나. 성공하면 True"""
        if not self.ok(p): raise RuntimeError("허락되지 않은 위치는 지우지 않아요: " + p)
        try:
            sz = os.lstat(p).st_size
            try: os.remove(p)
            except PermissionError:
                os.chmod(p, 0o666); os.remove(p)
            self.freed += sz; return True
        except FileNotFoundError: return True
        except OSError: self.failed.append(p); return False

    def rmtree(self, d):
        """폴더 통째. 못 지운 파일(사용 중)은 남기고 넘어감"""
        if not self.ok(d): raise RuntimeError("허락되지 않은 위치는 지우지 않아요: " + d)
        if os.path.islink(d) or not os.path.isdir(d): return self.rm(d)
        allok = True
        for dp, dns, fs in os.walk(d, topdown=False):
            for f in fs:
                if not self.rm(os.path.join(dp, f)): allok = False
            for x in dns:
                q = os.path.join(dp, x)
                try:
                    if os.path.islink(q): os.unlink(q)
                    else: os.rmdir(q)
                except OSError: allok = False
        try: os.rmdir(d)
        except OSError: allok = False
        return allok


def capcut_running():
    if os.name != "nt": return False
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CapCut.exe", "/NH"], capture_output=True, text=True, errors="replace", **NOWIN)
        return "capcut.exe" in r.stdout.lower()
    except Exception: return False


# ───────────── 캡컷 프로젝트가 쓰는 것 읽기 ─────────────
def _strings(o, out):
    if isinstance(o, dict):
        for v in o.values(): _strings(v, out)
    elif isinstance(o, list):
        for v in o: _strings(v, out)
    elif isinstance(o, str) and 4 < len(o) < 400: out.append(o)


_PATH_RE = re.compile(r'[A-Za-z]:[\\/]{1,2}[^"\n\r<>|*?]{3,300}')


def _is_id(tok):
    """ID처럼 생긴 조각: 8자 이상이고 숫자가 섞여 있음 (data.bin·SmartCrop 같은 흔한 이름은 제외)"""
    return len(tok) >= 8 and any(c.isdigit() for c in tok)


class Refs:
    """캡컷 프로젝트가 가리키는 것. paths=경로(소문자, /), tokens=경로 조각·ID(8자 이상), complete=모든 프로젝트 내용을 읽었나"""
    def __init__(self, paths=None, tokens=None, complete=False):
        self.paths = set(paths or ()); self.tokens = set(tokens or ()); self.complete = complete
    def __contains__(self, k): return k in self.paths
    def __iter__(self): return iter(self.paths)


def capcut_refs(env):
    """complete 가 False 면 어떤 프로젝트의 내용 파일을 못 읽은 것 → 캐시·중복 정리를 하지 않음"""
    R = Refs(); complete = True; n_proj = 0
    for root in env.draft_roots():
        for d in os.listdir(root):
            pd = os.path.join(root, d)
            if not os.path.isdir(pd) or d.startswith("."): continue
            main = [f for f in ("draft_content.json", "draft_info.json") if os.path.isfile(os.path.join(pd, f))]
            if not main: continue        # 프로젝트가 아닌 폴더
            n_proj += 1; main_ok = False
            for dp, dns, fs in os.walk(pd):
                for f in fs:
                    if not f.lower().endswith((".json", ".bak", ".tmp")): continue
                    p = os.path.join(dp, f); strs = []
                    try:
                        if os.path.getsize(p) > 300_000_000: raise ValueError
                        txt = open(p, encoding="utf-8", errors="ignore").read()
                    except Exception:
                        if f in main and dp == pd: complete = False
                        continue
                    try:
                        j = json.loads(txt); _strings(j, strs)
                        if f in main and dp == pd and isinstance(j, dict) and ("materials" in j or "tracks" in j): main_ok = True
                    except Exception:
                        strs = [m.group(0) for m in _PATH_RE.finditer(txt.replace("\\\\", "/"))]
                    for s_ in strs:
                        s_ = s_.strip(); low = s_.replace("\\", "/").rstrip("/").lower()
                        if re.match(r"^[a-z]:/", low) or low.startswith("/"): R.paths.add(low)
                        for tok in low.split("/"):
                            if _is_id(tok): R.tokens.add(tok); R.tokens.add(tok.rsplit(".", 1)[0])
            if not main_ok: complete = False
    R.complete = complete and n_proj > 0
    return R


def is_used(p, refs):
    return key(p) in refs


def dir_used(d, refs):
    k = key(d) + "/"
    return any(r.startswith(k) for r in refs)


# ───────────── 1. 잃는 것 없이 지울 수 있는 것 찾기 ─────────────
def _item(kind, title, note, targets, default=True):
    return dict(kind=kind, title=title, note=note, targets=targets, size=sum(s for _, s in targets), default=default)


def _ver_tuple(n):
    try: return tuple(int(x) for x in n.split("."))
    except ValueError: return ()


def scan_capcut_old(env):
    """캡컷이 업데이트하면서 남긴 예전 버전 프로그램 폴더. 최신 2개는 남김"""
    d = env.cc_apps
    if not os.path.isdir(d): return None
    vers = sorted([n for n in os.listdir(d) if re.fullmatch(r"\d+\.\d+\.\d+(\.\d+)?", n) and os.path.isdir(os.path.join(d, n))], key=_ver_tuple)
    old = vers[:-2]
    if not old: return None
    t = [(os.path.join(d, n), tree_size(os.path.join(d, n))) for n in old]
    return _item("capcut_old", f"캡컷 예전 버전 프로그램 {len(old)}개", f"업데이트하면서 쌓인 것. 최신 2개({', '.join(vers[-2:])})는 남겨요. 프로젝트는 안 건드려요", t, default=False)


def scan_capcut_cache(env, refs):
    """캡컷 캐시 중 '어떤 프로젝트도 안 쓰는 것'만. 경로가 일치하거나, 폴더·파일 이름(8자 이상)이 프로젝트 안에 한 번이라도 나오면 남김"""
    d = env.cc_cache
    if not os.path.isdir(d): return None
    t = []; base = key(d)
    def kept(p):
        k = key(p)
        if k in refs.paths: return True
        if k[len(base) + 1:].count("/") < 1: return False          # 캐시 바로 아래 큰 분류 폴더는 이름만으로 남기지 않음
        nm = k.rsplit("/", 1)[-1]
        return _is_id(nm) and (nm in refs.tokens or nm.rsplit(".", 1)[0] in refs.tokens)
    for dp, dns, fs in os.walk(d):
        if key(dp) != base and kept(dp): dns[:] = []; continue      # 프로젝트가 이 폴더를 씀 → 통째로 남김
        dns[:] = [x for x in dns if not os.path.islink(os.path.join(dp, x))]
        for f in fs:
            p = os.path.join(dp, f)
            if kept(p): continue
            try: t.append((p, os.lstat(p).st_size))
            except OSError: pass
    if not t: return None
    note = "프로젝트가 쓰는 효과·글꼴은 남기고 나머지만. 지우면 캡컷이 필요할 때 다시 만들어요 (처음 열 때 조금 느려짐)" if refs.complete else \
           "프로젝트 내용을 다 못 읽어서 어떤 캐시를 쓰는지 확실치 않아요 → 기본은 꺼둠 (캡컷 설정의 '캐시 삭제'와 같은 동작)"
    return _item("capcut_cache", "캡컷 캐시 (프로젝트가 안 쓰는 것)", note, t, default=refs.complete)


_LEFT_RE = re.compile(r"(\.part(-Frag\d+)?$|\.ytdl$|\.작업중\.mp4$|^_작업중_.*\.mp4$|\.옮기는중$|\.temp\.(mp4|mkv|webm|m4a)$|\.f\d{2,4}\.(mp4|m4a|webm)$|\.py\.new$)", re.I)


def scan_leftovers(env, now=None):
    """받다 만 조각·만들다 만 파일 (1시간 넘은 것만)"""
    now = now or time.time(); t = []
    for root in (env.proj, env.tool):
        if not os.path.isdir(root): continue
        for dp, dns, fs in os.walk(root):
            dns[:] = [x for x in dns if x not in ("fonts", "sounds", "__pycache__")]
            cand = []; newest = 0
            for f in fs:
                p = os.path.join(dp, f)
                try: st = os.lstat(p)
                except OSError: continue
                newest = max(newest, st.st_mtime)
                if _LEFT_RE.search(f): cand.append((p, st.st_size))
            if cand and now - newest > 3600: t += cand        # 그 폴더에서 지금 뭔가 받는 중이면 손대지 않음
    return _item("leftover", f"작업하다 남은 찌꺼기 {len(t)}개", "받다 만 조각, 만들다 멈춘 임시 파일", t) if t else None


def scan_samples(env, now=None):
    now = now or time.time(); t = []
    for root in (env.desk, os.path.join(env.home, "Videos"), os.path.join(env.home, "Downloads")):
        if not os.path.isdir(root): continue
        base = root.rstrip(os.sep).count(os.sep)
        for dp, dns, fs in os.walk(root):
            if dp.count(os.sep) - base >= 4: dns[:] = []
            dns[:] = [x for x in dns if not x.startswith(".") and x.lower() not in ("appdata", "node_modules")]
            for f in fs:
                if "_샘플1분" in f and f.lower().endswith(VIDEO):
                    p = os.path.join(dp, f)
                    try:
                        st = os.lstat(p)
                        if now - st.st_mtime > DAY: t.append((p, st.st_size))
                    except OSError: pass
    return _item("samples", f"굽기 1분 샘플 {len(t)}개", "확인용으로 잠깐 본 샘플 (하루 넘은 것)", t) if t else None


def scan_tool_backups(env):
    d = env.backup
    if not os.path.isdir(d): return None
    olds = sorted([n for n in os.listdir(d) if n.startswith("도구_v") and os.path.isdir(os.path.join(d, n))], key=lambda n: _ver_tuple(n[4:]))[:-2]
    t = [(os.path.join(d, n), tree_size(os.path.join(d, n))) for n in olds]
    return _item("tool_backup", f"도구 예전 버전 백업 {len(t)}개", "최근 2개는 남겨요", t) if t else None


def scan_temp(env, now=None):
    now = now or time.time(); d = env.temp; t = []
    if not os.path.isdir(d) or not env.temp_ok(): return None
    try: names = os.listdir(d)
    except OSError: return None
    for n in names:
        p = os.path.join(d, n)
        try:
            st = os.lstat(p)
            if now - st.st_mtime < 2 * DAY: continue
            t.append((p, tree_size(p) if os.path.isdir(p) and not os.path.islink(p) else st.st_size))
        except OSError: pass
    tot = sum(s for _, s in t)
    return _item("temp", "윈도우 임시 파일", "프로그램들이 쓰고 버린 것 (이틀 넘은 것만, 사용 중인 건 자동으로 건너뜀)", t) if tot > MIN_TEMP else None


def scan_lights(env, now=None):
    now = now or time.time(); d = env.send; t = []
    if not os.path.isdir(d): return None
    for n in os.listdir(d):
        p = os.path.join(d, n)
        try:
            st = os.lstat(p)
            if n.lower().endswith("_light.mp4") and now - st.st_mtime > 7 * DAY: t.append((p, st.st_size))
        except OSError: pass
    return _item("lights", f"클로드에게 이미 보낸 라이트 {len(t)}개", "일주일 넘은 것. 다시 필요하면 ②로 다시 만들면 돼요", t, default=False) if t else None


def _quick_hash(p, size):
    h = hashlib.sha256(); n = 1 << 20
    with open(p, "rb") as f:
        h.update(f.read(n))
        if size > 2 * n: f.seek(size - n); h.update(f.read(n))
    return h.hexdigest()


_HCACHE = {}


def _full_hash(p, tick=None):
    try: st = os.stat(p); ck = (key(p), st.st_size, st.st_mtime_ns)
    except OSError: ck = None
    if ck and ck in _HCACHE: return _HCACHE[ck]
    v = _full_hash_raw(p, tick)
    if ck: _HCACHE[ck] = v
    return v


def _full_hash_raw(p, tick=None):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(8 << 20)
            if not b: break
            h.update(b)
            if tick: tick(len(b))
    return h.hexdigest()


def dup_roots(env):
    return [(env.proj, 9), (env.desk, 4), (os.path.join(env.home, "Downloads"), 2), (os.path.join(env.home, "Videos"), 3), (env.send, 1)]


MIN_DUP = 5_000_000
MIN_TEMP = 50_000_000
MIN_SHOW = 1_000_000          # 이보다 작은 항목은 목록에 안 보임 (정리해 봐야 티가 안 남)


def scan_dupes(env, refs, status=lambda m: None, min_size=None):
    """내용이 100% 같은 파일 묶음에서 '남는 사본'. 캡컷이 쓰는 사본은 전부 남김.
    반환: (item 또는 None, 묶음 목록[(남기는 것들, 지울 것들)])"""
    if not refs.complete: return None, []
    min_size = MIN_DUP if min_size is None else min_size
    protect = set()            # 클립을 다시 만들 때 쓰는 원본은 사본이 있어도 그 자리에 남김
    for ep, d, rec in clip_folders(env.proj):
        src = find_source(d, rec.values())
        if src: protect.add(key(src))
    by_size = {}; seen = set()
    for root, depth in dup_roots(env):
        if not os.path.isdir(root): continue
        base = os.path.abspath(root).rstrip(os.sep).count(os.sep)
        for dp, dns, fs in os.walk(root):
            if os.path.abspath(dp).count(os.sep) - base >= depth: dns[:] = []
            dns[:] = [x for x in dns if not x.startswith((".", "$")) and x.lower() not in ("appdata", "node_modules") and not os.path.islink(os.path.join(dp, x))]
            for f in fs:
                if not f.lower().endswith(BIG_MEDIA) or _LEFT_RE.search(f): continue
                p = os.path.join(dp, f); k = key(p)
                if k in seen: continue
                seen.add(k)
                try:
                    st = os.stat(p, follow_symlinks=False)
                    if os.path.islink(p) or st.st_size < min_size or is_cloud_only(st) or getattr(st, "st_nlink", 1) > 1: continue      # 하드링크(한 실체에 이름 여러 개)는 지워도 용량이 안 늘어서 제외
                    by_size.setdefault(st.st_size, []).append((p, (st.st_dev, st.st_ino) if st.st_ino else None))
                except OSError: pass
    groups = []
    cands = [(sz, ps) for sz, ps in by_size.items() if len(ps) > 1]
    for i, (sz, ps) in enumerate(sorted(cands)):
        status(f"같은 파일 찾는 중 {i + 1}/{len(cands)}")
        inodes = set(); uniq = []
        for p, ino in ps:            # 하드링크(같은 실체)는 사본이 아님
            if ino and ino in inodes: continue
            if ino: inodes.add(ino)
            uniq.append(p)
        if len(uniq) < 2: continue
        q = {}
        for p in uniq:
            try: q.setdefault(_quick_hash(p, sz), []).append(p)
            except OSError: pass
        for same in q.values():
            if len(same) < 2: continue
            fh = {}
            for p in same:
                try: fh.setdefault(_full_hash(p), []).append(p)
                except OSError: pass
            for grp in fh.values():
                if len(grp) < 2: continue
                # 남기는 것: 캡컷이 쓰는 사본 전부 + 클립 복구용 원본 + '제자리'(포커프로젝트 안, 경로가 짧은 것) 하나
                best = sorted(grp, key=lambda p: (not under(p, env.proj), len(p), p))[0]
                keep = [p for p in grp if is_used(p, refs) or key(p) in protect or p == best]
                drop = [p for p in grp if p not in keep]
                if drop: groups.append((keep, drop, sz))
    status("")
    t = [(p, sz) for keep, drop, sz in groups for p in drop]
    if not t: return None, []
    return _item("dupes", f"완전히 같은 파일의 남는 사본 {len(t)}개", "내용이 100% 같은 파일이 여러 곳에 있을 때, 캡컷이 쓰는 것·하나는 남기고 나머지만", t), groups


def scan_safe(env, status=lambda m: None, now=None):
    """한 번에: (목록, refs)"""
    status("캡컷 프로젝트 읽는 중"); refs = capcut_refs(env)
    items = []
    for fn in (lambda: scan_capcut_cache(env, refs), lambda: scan_leftovers(env, now), lambda: scan_samples(env, now),
               lambda: scan_tool_backups(env), lambda: scan_temp(env, now), lambda: scan_dupes(env, refs, status)[0],
               lambda: scan_lights(env, now), lambda: scan_capcut_old(env)):
        try:
            it = fn()
            if it and it["size"] >= MIN_SHOW: items.append(it)
        except Exception: pass
    status("")
    return items, refs


def guard_for(env):
    return Guard([env.proj, env.tool, env.temp if env.temp_ok() else None, env.cc_cache, env.cc_apps, env.desk, os.path.join(env.home, "Downloads"), os.path.join(env.home, "Videos")])


def apply_safe(env, items, log, status=lambda m: None):
    """고른 항목 지우기. 지우기 직전에 캡컷 프로젝트를 다시 읽고 한 번 더 확인(그 사이 바뀌었으면 건너뜀). 반환: 확보한 바이트"""
    g = guard_for(env)
    if any(it["kind"] in ("capcut_cache", "capcut_old") for it in items) and capcut_running():
        log("  ※ 캡컷이 켜져 있어서 캡컷 캐시·예전 버전은 건너뛰었어요. 캡컷을 끄고 다시 눌러주세요.")
        items = [it for it in items if it["kind"] not in ("capcut_cache", "capcut_old")]
    refs = capcut_refs(env) if any(it["kind"] in ("capcut_cache", "dupes") for it in items) else Refs()
    for it in items:
        before = g.freed; nfail = len(g.failed); kind = it["kind"]
        status(f"정리 중: {it['title']}")
        if kind == "dupes":
            _, groups = scan_dupes(env, refs, status)          # 지금 상태로 다시 계산
            for keep, drop, sz in groups:
                for p in drop:
                    if is_used(p, refs): continue
                    if any(os.path.isfile(k) and os.path.getsize(k) == sz for k in keep): g.rm(p)
        elif kind == "capcut_cache":
            fresh = scan_capcut_cache(env, refs)               # 지금 프로젝트 기준으로 다시 계산
            if not refs.complete and it.get("default"): fresh = None      # 아까는 다 읽혔는데 지금은 못 읽음 → 손대지 않음
            for p, sz in (fresh["targets"] if fresh else []): g.rm(p)
        elif kind == "capcut_old":
            fresh = scan_capcut_old(env)
            for p, sz in (fresh["targets"] if fresh else []): g.rmtree(p)
        else:
            for p, sz in it["targets"]:
                if os.path.isdir(p) and not os.path.islink(p): g.rmtree(p)
                elif os.path.lexists(p): g.rm(p)
        skipped = len(g.failed) - nfail
        log(f"  ✔ {it['title']}: {gb(g.freed - before)}" + (f"  (사용 중이라 건너뜀 {skipped}개)" if skipped else ""))
    status("")
    return g.freed


def recycle_size():
    """휴지통에 든 용량 (윈도우만). 모르면 0"""
    if os.name != "nt": return 0
    try:
        import ctypes
        class Q(ctypes.Structure):
            _pack_ = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 1
            _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
        q = Q(); q.cbSize = ctypes.sizeof(Q)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(q)) != 0: return 0
        return int(q.i64Size)
    except Exception: return 0


def recycle_empty():
    if os.name != "nt": return False
    try:
        import ctypes
        return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4) in (0, -2147418113)
    except Exception: return False


# ───────────── 2. 추출 클립 비우기 / 복구 ─────────────
def probe_dur(p):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True, **NOWIN)
        return float(r.stdout.strip())
    except Exception: return 0.0


def _load(p):
    try:
        j = json.load(open(p, encoding="utf-8"))
        return j if isinstance(j, dict) else {}
    except Exception: return {}


def _save(p, j):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(j, f, ensure_ascii=False, indent=0)
    os.replace(tmp, p)


def _spans(k):
    span = str(k).split("|")[0]
    out = []
    for x in (span[1:].split(",") if span.startswith("P") else [span]):
        a, b = x.rsplit("-", 1); out.append((float(a), float(b)))
    return out


def _key_ok(k):
    try: return isinstance(k, str) and all(b > a >= 0 for a, b in _spans(k))
    except Exception: return False


def _vf(k):
    parts = k.split("|")
    if len(parts) < 3: return None
    ow, oh = parts[1].split("x"); top = float(parts[2])
    return f"crop=iw:2*trunc(iw*{int(oh)}/{int(ow)}/2):0:min(ih-2*trunc(iw*{int(oh)}/{int(ow)}/2)\\,trunc(ih*{top}/1080)),scale={int(ow)}:{int(oh)}:flags=lanczos,setsar=1"


def clip_folders(root):
    """포커프로젝트 안의 추출 클립 폴더: [(편 이름, 폴더, 기록)]"""
    out = []
    if not os.path.isdir(root): return out
    for ep in sorted(os.listdir(root)):
        epd = os.path.join(root, ep)
        if not os.path.isdir(epd): continue
        for sub in sorted(os.listdir(epd)):
            d = os.path.join(epd, sub); rec = os.path.join(d, CUT_LOG)
            if os.path.isdir(d) and os.path.isfile(rec):
                j = {k: v for k, v in _load(rec).items() if isinstance(k, str) and _key_ok(v) and not any(c in k for c in '\\/:*?"<>|') and k.strip(". ") == k and k}
                if j: out.append((ep, d, j))
    return out


def need_len(keys):
    m = 0.0
    for k in keys:
        try: m = max(m, max(b for a, b in _spans(k)))
        except Exception: pass
    return m


def find_source(d, keys=()):
    """클립 폴더 d 의 원본 후보: 같은 편 폴더의 원본.mp4, 없으면 길이가 맞는 가장 큰 영상.
    (후보일 뿐 — 지우기 전에는 VERIFY 로 클립마다 '진짜 이 원본에서 나온 건지' 따로 확인함)"""
    ep = os.path.dirname(os.path.abspath(d)); need = need_len(keys)
    def fits(q):
        if not need: return True
        dur = DUR(q)
        return bool(dur) and dur >= need - 2
    q = os.path.join(ep, "원본.mp4")
    if os.path.isfile(q) and fits(q): return q
    try: c = [os.path.join(ep, f) for f in os.listdir(ep) if f.lower().endswith((".mp4", ".mkv", ".webm")) and os.path.isfile(os.path.join(ep, f)) and not _LEFT_RE.search(f)]
    except OSError: c = []
    for x in sorted(c, key=os.path.getsize, reverse=True):
        if fits(x): return x
    return None


def recut(src, out, k):
    """기록대로 원본에서 클립 하나를 다시 자름 — 처음 자를 때와 같은 설정"""
    vf = _vf(k); pcs = _spans(k)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    tmp = out + ".작업중.mp4"
    if k.startswith("P"):
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error"]
        for x, y in pcs: cmd += ["-ss", f"{x:.3f}", "-t", f"{y - x:.3f}", "-i", src]
        fc = "".join(f"[{i}:v:0]setpts=PTS-STARTPTS[v{i}];[{i}:a:0]asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.04,afade=t=out:st={max(0.0, y - x - 0.06):.3f}:d=0.06[a{i}];" for i, (x, y) in enumerate(pcs))
        fc += "".join(f"[v{i}][a{i}]" for i in range(len(pcs))) + f"concat=n={len(pcs)}:v=1:a=1[vc][ac]"
        if vf: fc += f";[vc]{vf}[vo]"
        cmd += ["-filter_complex", fc, "-map", "[vo]" if vf else "[vc]", "-map", "[ac]"] + enc + [tmp]
    else:
        x, y = pcs[0]
        cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{x:.3f}", "-t", f"{y - x:.3f}", "-i", src] + (["-vf", vf] if vf else []) + enc + [tmp]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **NOWIN)
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 1000:
        try: os.remove(tmp)
        except OSError: pass
        raise RuntimeError((r.stderr or "").strip()[-200:] or "ffmpeg 실패")
    os.replace(tmp, out)


TW, TH, CW, CH = 64, 36, 8, 6


def _thumb(path, t, vf=None):
    """t초 장면을 64x36 흑백으로 (실패하면 None)"""
    chain = (vf + "," if vf else "") + f"scale={TW}:{TH}:flags=area,format=gray"
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1", "-vf", chain, "-f", "rawvideo", "-"], capture_output=True, timeout=180, **NOWIN)
        return r.stdout if len(r.stdout) == TW * TH else None
    except Exception: return None


def _worst_cell(a, b):
    """화면을 48칸으로 나눠 칸마다 밝기 차이 평균을 내고, 가장 많이 다른 칸의 값. 같은 장면이면 1 미만, 다른 순간이면 수십"""
    worst = 0.0
    for cy in range(0, TH, CH):
        for cx in range(0, TW, CW):
            sm = 0
            for y in range(cy, cy + CH):
                o = y * TW
                for x in range(cx, cx + CW): sm += abs(a[o + x] - b[o + x])
            worst = max(worst, sm / (CW * CH))
    return worst


def clip_points(k):
    """클립 안에서 확인할 시각 3곳: [(클립 기준 초, 원본 기준 초)]"""
    pcs = _spans(k); pts = []
    if len(pcs) == 1:
        a, b = pcs[0]; L = b - a
        for f in (0.2, 0.5, 0.8): pts.append((L * f, a + L * f))
    else:
        off = 0.0; mids = []
        for a, b in pcs: mids.append((off + (b - a) * 0.5, a + (b - a) * 0.5)); off += b - a
        pts = [mids[0], mids[len(mids) // 2], mids[-1]]
    return pts


def same_scene(src, clip, k):
    """이 클립이 정말 이 원본의 이 시각에서 나온 건지: 세 군데 장면을 뽑아 칸별로 비교. 세 곳 다 같을 때만 True.
    (다시 받은 원본이 몇 초 밀려 있으면 여기서 걸러짐 — 그런 원본으로는 똑같이 못 만드니 클립을 지우면 안 됨)"""
    try:
        vf = _vf(k)
        for tc, ts in clip_points(k):
            x = _thumb(clip, tc)
            if not x: return False
            ok = False
            for sh in (0.0, 0.034, -0.034, 0.017, -0.017):          # 한 프레임 어긋남까지는 허용
                y = _thumb(src, ts + sh, vf)
                if y and _worst_cell(x, y) < 6.0: ok = True; break
            if not ok: return False
        return True
    except Exception: return False


DUR, RECUT, VERIFY = probe_dur, recut, same_scene        # 시뮬에서 바꿔 끼우는 자리


def _fingerprint(p):
    try:
        sz = os.path.getsize(p); return {"name": os.path.basename(p), "size": sz, "hash": _quick_hash(p, sz)}
    except OSError: return {}


def clip_state(d, rec):
    """(있는 클립 이름들, 비워둔(복구 가능) 이름들, 있는 것 용량)"""
    emp = _load(os.path.join(d, EMPTY_LOG)); have = []; size = 0
    for nm in rec:
        q = os.path.join(d, nm + ".mp4")
        try: size += os.path.getsize(q); have.append(nm)
        except OSError: pass
    gone = [nm for nm, k in emp.items() if not nm.startswith("__") and nm not in have and _key_ok(k)]
    return have, gone, size


def empty_clips(d, rec, log, status=lambda m: None):
    """클립 지우기. 클립마다 '이 원본에서 똑같이 다시 나오는지' 장면을 비교해서 확인된 것만, 기록을 먼저 남긴 뒤 지움.
    반환: 확보한 바이트"""
    src = find_source(d, rec.values())
    if not src: log(f"  건너뜀: 이 편의 원본 영상이 없어서 나중에 복구할 수 없어요 → 지우지 않음 ({os.path.basename(d)})"); return 0
    g = Guard([os.path.dirname(os.path.abspath(d))])
    ep = os.path.join(d, EMPTY_LOG); emp = _load(ep); freed = 0; n = 0; busy = 0; nomatch = 0
    fp = _fingerprint(src)
    if emp.get("__원본") and emp["__원본"].get("hash") != fp.get("hash") and any(not x.startswith("__") for x in emp):
        log(f"  건너뜀: 전에 비울 때의 원본과 지금 원본이 달라요 → 먼저 '복구'를 한 뒤 다시 비우세요 ({os.path.basename(d)})"); return 0
    emp["__원본"] = fp
    todo = [(nm, k) for nm, k in rec.items() if os.path.isfile(os.path.join(d, nm + ".mp4")) and key(os.path.join(d, nm + ".mp4")) != key(src)]
    for i, (nm, k) in enumerate(todo, 1):
        q = os.path.join(d, nm + ".mp4"); status(f"확인하고 비우는 중 {i}/{len(todo)}  {nm}")
        if not VERIFY(src, q, k): nomatch += 1; continue
        sz = os.path.getsize(q); emp[nm] = k; _save(ep, emp)
        if g.rm(q): freed += sz; n += 1
        else: busy += 1; del emp[nm]; _save(ep, emp)
    if not any(not x.startswith("__") for x in emp):
        try: os.remove(ep)
        except OSError: pass
    status("")
    log(f"  ✔ 비움: {os.path.basename(d)}  클립 {n}개, {gb(freed)}"
        + (f"\n     남겨둠 {nomatch}개 — 지금 원본으로는 똑같이 다시 못 만드는 클립이라 안 지웠어요" if nomatch else "")
        + (f"\n     못 지움 {busy}개 — 캡컷이 쓰는 중이에요. 캡컷을 끄고 다시" if busy else ""))
    return freed


def restore_clips(d, log, status=lambda m: None):
    """비운 클립을 원본에서 다시 만들기. 반환: (만든 개수, 실패 개수)"""
    ep = os.path.join(d, EMPTY_LOG); emp = _load(ep)
    todo = [(nm, k) for nm, k in emp.items() if not nm.startswith("__") and _key_ok(k) and not os.path.isfile(os.path.join(d, nm + ".mp4"))]
    for nm in [nm for nm in emp if not nm.startswith("__") and nm not in dict(todo)]: del emp[nm]      # 이미 있는 건 기록만 정리
    ok = fail = 0
    if todo:
        fp = emp.get("__원본") or {}; src = None; epd = os.path.dirname(os.path.abspath(d))
        try: names = os.listdir(epd)
        except OSError: names = []
        for f in names:            # 비울 때 썼던 바로 그 원본 파일을 먼저 찾음 (이름이 바뀌었어도)
            q = os.path.join(epd, f)
            if fp.get("hash") and os.path.isfile(q) and _fingerprint(q).get("hash") == fp["hash"] and os.path.getsize(q) == fp.get("size"): src = q; break
        if not src:
            if fp.get("hash"):
                raise RuntimeError(f"비울 때 썼던 원본({fp.get('name')})이 이 편 폴더에 없어요.\n같은 파일을 원래 자리에 다시 넣고 복구를 누르세요. (새로 받은 영상은 길이가 달라 장면이 어긋날 수 있어서 자동으로는 안 써요)")
            src = find_source(d, [k for _, k in todo])
            if not src: raise RuntimeError("원본 영상이 없어요. 원본을 원래 자리(같은 편 폴더)에 다시 넣은 뒤 복구를 누르세요.")
        for i, (nm, k) in enumerate(todo, 1):
            status(f"클립 복구 중 {i}/{len(todo)}  {nm}")
            try: RECUT(src, os.path.join(d, nm + ".mp4"), k); ok += 1; del emp[nm]
            except Exception as ex: fail += 1; log(f"  실패: {nm}  {str(ex)[:150]}")
            _save(ep, emp)
    if not any(not x.startswith("__") for x in emp):
        try: os.remove(ep)
        except OSError: pass
    else: _save(ep, emp)
    status(""); log(f"  ✔ 복구: {os.path.basename(d)}  클립 {ok}개" + (f", 실패 {fail}개 (남은 공간이 부족하면 실패해요 — 다시 누르면 실패한 것만 다시 해요)" if fail else ""))
    return ok, fail


# ───────────── 3. 편 통째로 옮기기 / 되돌리기 ─────────────
def _same(a, b):
    try:
        sa, sb = os.path.getsize(a), os.path.getsize(b)
        return sa == sb and _quick_hash(a, sa) == _quick_hash(b, sb)
    except OSError: return False


def _files(d):
    out = []
    for dp, dns, fs in os.walk(d):
        for f in fs:
            if f.endswith(MOVING): continue
            out.append(os.path.relpath(os.path.join(dp, f), d))
    return sorted(out)


def merge_move(src, dst, log, status=lambda m: None):
    """src 폴더를 dst 로 옮김 (드라이브가 달라도). 몇 번을 끊겨도 이어서 할 수 있고, 어느 순간에도 모든 파일이 한 곳 이상에 있음.
    반환: (옮긴 바이트, 양쪽 내용이 달라서 남겨둔 파일 목록)"""
    if key(src) == key(dst) or under(dst, src) or under(src, dst): raise RuntimeError("같은 자리로는 옮길 수 없어요.")
    for root in (src, dst):            # 전에 하다 끊긴 반쪽 파일 치우기
        for dp, dns, fs in os.walk(root):
            for f in fs:
                if f.endswith(MOVING):
                    try: os.remove(os.path.join(dp, f))
                    except OSError: pass
    files = _files(src); need = 0
    for rel in files:
        if not os.path.exists(os.path.join(dst, rel)): need += os.path.getsize(os.path.join(src, rel))
    if free_bytes(dst) < need + 200_000_000: raise RuntimeError(f"옮길 곳에 공간이 부족해요. ({gb(need)} 필요, {gb(free_bytes(dst))} 남음)")
    done = []; conflict = []; moved = 0
    for i, rel in enumerate(files, 1):
        a, b = os.path.join(src, rel), os.path.join(dst, rel)
        status(f"옮기는 중 {i}/{len(files)}  {rel}")
        if os.path.exists(b):
            if _same(a, b): done.append(rel)
            else: conflict.append(rel)
            continue
        os.makedirs(os.path.dirname(b), exist_ok=True); tmp = b + MOVING
        try:
            shutil.copyfile(a, tmp)
            try: shutil.copystat(a, tmp)
            except OSError: pass
            if os.path.getsize(tmp) != os.path.getsize(a): raise OSError("복사가 덜 됨")
            os.replace(tmp, b)
        except BaseException:
            try: os.remove(tmp)
            except OSError: pass
            raise
        done.append(rel)
    for rel in done:            # 전부 건너간 걸 확인한 뒤에만 원래 자리 것을 지움
        a, b = os.path.join(src, rel), os.path.join(dst, rel)
        if _same(a, b):
            sz = os.path.getsize(a)
            try:
                try: os.remove(a)
                except PermissionError: os.chmod(a, 0o666); os.remove(a)
                moved += sz
            except OSError: conflict.append(rel)
    for dp, dns, fs in os.walk(src, topdown=False):
        for f in fs:
            if f.endswith(MOVING):
                try: os.remove(os.path.join(dp, f))
                except OSError: pass
        try: os.rmdir(dp)
        except OSError: pass
    status("")
    return moved, conflict


def archive_dst(base, name): return os.path.join(base, "포커프로젝트_보관", name)


def move_out(env, name, base, moved, log, status=lambda m: None):
    """편 폴더를 다른 드라이브로. moved = 설정에 저장되는 {이름: 보관 경로}"""
    src = os.path.join(env.proj, name); dst = archive_dst(base, name)
    if not os.path.isdir(src): log(f"  건너뜀: 폴더가 없어요 ({name})"); return 0
    moved[name] = dst
    try: n, conflict = merge_move(src, dst, log, status)
    except OSError as ex:
        big = any(os.path.getsize(os.path.join(src, r)) > 4_000_000_000 for r in _files(src))
        raise RuntimeError(f"옮기다 멈췄어요: {ex}\n(원래 자리 파일은 그대로 있어요. 다시 누르면 이어서 해요)" + ("\n※ 4GB 넘는 파일이 있어요. 외장하드가 FAT32 형식이면 4GB 넘는 파일을 못 담아요 → exFAT 나 NTFS 로 포맷된 드라이브가 필요해요." if big else ""))
    log(f"  ✔ 옮김: {name}  {gb(n)} → {dst}" + (f"\n     이름은 같은데 내용이 다른 파일 {len(conflict)}개는 양쪽에 그대로 뒀어요: {', '.join(conflict[:5])}" if conflict else ""))
    return n


def move_back(env, name, moved, log, status=lambda m: None):
    dst = moved.get(name); src = os.path.join(env.proj, name)
    if not dst or not os.path.isdir(dst): log(f"  건너뜀: 보관한 드라이브가 안 보여요. 연결하고 다시 ({dst})"); return 0
    n, conflict = merge_move(dst, src, log, status)
    if not os.path.isdir(dst): moved.pop(name, None)
    log(f"  ✔ 되돌림: {name}  {gb(n)}" + (f"\n     이름은 같은데 내용이 다른 파일 {len(conflict)}개는 보관한 곳({dst})에 그대로 뒀어요: {', '.join(conflict[:5])}" if conflict else ""))
    return n


def moved_clean(env, moved):
    """기록 정리: 보관본이 없어졌고(드라이브는 보이는데) 이 컴퓨터에 있으면 기록 삭제"""
    for name, dst in list(moved.items()):
        base = os.path.dirname(os.path.dirname(dst))
        if os.path.isdir(base) and not os.path.isdir(dst) and os.path.isdir(os.path.join(env.proj, name)): del moved[name]
    return moved


# ───────────── 4. 어디가 용량을 먹고 있나 (보기만) ─────────────
def overview(root, status=lambda m: None, depth=5, stop=lambda: False, min_size=300_000_000):
    """root 아래를 훑어서 (큰 폴더 목록, 큰 파일 목록, 훑은 전체 크기). 지우지는 않음"""
    sizes = {}; files = []; count = [0]; rk = os.path.abspath(root)
    skip = {key(os.path.join(root, x)) for x in ("Windows", "$Recycle.Bin", "System Volume Information", "Recovery", "$WinREAgent")}
    def walk(d, lvl):
        tot = 0
        try: it = list(os.scandir(d))
        except OSError: return 0
        for e in it:
            if stop(): break
            try:
                if e.is_symlink(): continue
                if e.is_dir(follow_symlinks=False):
                    if key(e.path) in skip: continue
                    if getattr(e, "is_junction", lambda: False)(): continue
                    s = walk(e.path, lvl + 1); tot += s
                    if lvl + 1 <= depth and s > min_size: sizes[e.path] = s
                else:
                    s = e.stat(follow_symlinks=False).st_size; tot += s; count[0] += 1
                    if s > min_size: files.append((s, e.path))
                    if count[0] % 20000 == 0: status(f"살펴보는 중... 파일 {count[0]:,}개")
            except OSError: pass
        return tot
    total = walk(rk, 0); status("")
    top_dirs = sorted(((s, p) for p, s in sizes.items()), reverse=True)
    return top_dirs, sorted(files, reverse=True)[:25], total


def overview_text(root, top_dirs, top_files, total, refs=None):
    """큰 폴더를 '안쪽 폴더가 대부분을 차지하면 안쪽 것만' 보이게 추려서 글로"""
    lines = [f"[용량 살펴보기] {root}   살펴본 합계 {gb(total)}   남은 공간 {gb(free_bytes(root))}", "", "■ 큰 폴더"]
    shown = []
    dset = {p: s for s, p in top_dirs}
    for s, p in top_dirs:
        kids = [(s2, p2) for p2, s2 in dset.items() if os.path.dirname(p2) == p]
        if kids and max(k[0] for k in kids) > 0.85 * s: continue       # 안쪽 폴더 하나가 거의 전부면 바깥은 생략
        shown.append((s, p))
    for s, p in shown[:25]: lines.append(f"  {gb(s):>9}  {p}")
    lines += ["", "■ 큰 파일"]
    for s, p in top_files: lines.append(f"  {gb(s):>9}  {p}" + ("   ← 캡컷이 쓰는 중" if refs and is_used(p, refs) else ""))
    return "\n".join(lines)

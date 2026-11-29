# -*- coding: utf-8 -*-
"""포커 에디터 · 전환 넣기
CapCut에서 컷 편집만 끝낸 편집본을 넣으면, 포커 에디터가 뽑은 핸드 클립들과 프레임을 맞춰서
'핸드가 바뀌는 자리'만 찾아 고른 전환(파도 / 잉크 방울 / 해안선 물결 / 젖은 붓)을 넣는다.
같은 핸드 안에서 자른 곳은 건드리지 않고, 영상 길이는 그대로라 소리·자막 타이밍이 안 어긋난다.
(핸드 클립이 없으면 CapCut '암전' 표시를 찾는 방식으로 동작)"""
import os, sys, math, json, subprocess, threading, random, time, queue
import numpy as np, cv2

# 1.1: 대표님이 6차까지 보류로 남긴 5개 (이 순서대로 번갈아 들어감)
STYLES = ["잉크 방울", "물러나며 덮음", "구름 그림자", "잉크 흘러내림", "잉크 띠"]
STYLE_DUR = {"잉크 방울": 0.9, "물러나며 덮음": 0.9, "구름 그림자": 1.1, "잉크 흘러내림": 1.5, "잉크 띠": 1.3}   # 초
NONE = "넣지 않기"
MODES = ["5개 번갈아", "랜덤"] + STYLES


def log(msg):
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "로그.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + "[전환] " + str(msg) + "\n")
    except Exception: pass


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration",
                        "-of", "json", path], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}"); s = (d.get("streams") or [{}])[0]
    num, den = (s.get("r_frame_rate") or "30/1").split("/"); fps = float(num) / float(den or 1)
    dur = float((d.get("format") or {}).get("duration") or 0)
    has_audio = bool(json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "json", path],
                                               capture_output=True, text=True).stdout or "{}").get("streams"))
    return int(s.get("width", 0)), int(s.get("height", 0)), fps, dur, has_audio


def detect_cuts(path, min_gap=3.0, progress=None):
    """컷(장면이 한 프레임에 확 바뀌는 곳) 찾기. 같은 테이블이어도 '주변보다 튀는' 변화를 잡는다."""
    cap = cv2.VideoCapture(path); fps = cap.get(cv2.CAP_PROP_FPS) or 30; total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    prev = None; diffs = []; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        g = cv2.cvtColor(cv2.resize(fr, (192, int(192 * fr.shape[0] / fr.shape[1]))), cv2.COLOR_BGR2GRAY).astype(np.float32)
        diffs.append(0.0 if prev is None else float(np.mean(np.abs(g - prev))))
        prev = g; i += 1
        if progress and total and i % 60 == 0: progress(i / total * 0.5)
    cap.release()
    d = np.array(diffs); cuts = []; gap = int(min_gap * fps); W = 12
    for k in range(1, len(d)):
        lo, hi = max(1, k - W), min(len(d), k + W + 1)
        nb = np.concatenate([d[lo:k], d[k + 1:hi]]); base = float(np.median(nb)) if len(nb) else 0
        if d[k] > max(6.0, base * 5 + 2) and (not cuts or k - cuts[-1] >= gap):
            cuts.append(k)
    return cuts, fps


def detect_dips(path, progress=None):
    """CapCut '암전' 전환 자리 찾기: 화면이 검게 떨어졌다가 돌아오는 구간 (시작 프레임, 끝 프레임)"""
    cap = cv2.VideoCapture(path); fps = cap.get(cv2.CAP_PROP_FPS) or 30; total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    lum = []; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        lum.append(float(cv2.cvtColor(cv2.resize(fr, (96, 48)), cv2.COLOR_BGR2GRAY).mean())); i += 1
        if progress and total and i % 60 == 0: progress(i / total)
    cap.release()
    L = np.array(lum); dips = []; n = len(L); k = 0
    while k < n:
        if L[k] < 8:                                  # 거의 검은 프레임 = 암전 한가운데
            j = k
            while j + 1 < n and L[j + 1] < 8: j += 1
            lo = max(0, k - int(fps * 1.5)); hi = min(n, j + int(fps * 1.5))
            base_a = float(np.median(L[lo:k])) if k > lo else 40; base_b = float(np.median(L[j + 1:hi])) if hi > j + 1 else 40
            s_ = k
            while s_ - 1 >= lo and L[s_ - 1] < base_a * 0.92: s_ -= 1          # 어두워지기 시작한 곳
            e_ = j
            while e_ + 1 < hi and L[e_ + 1] < base_b * 0.92: e_ += 1          # 다 밝아진 곳
            if s_ >= 1 and e_ + 1 < n and (e_ - s_) >= 4: dips.append((s_, e_))
            k = e_ + 1
        else: k += 1
    return dips, fps


def _fp(fr):
    """화면 지문: 자막(아래)·배지(왼쪽 위)·캠(오른쪽 아래)이 올라가는 자리는 빼고 테이블 가운데만 본다"""
    h, w = fr.shape[:2]; core = fr[int(h * 0.12):int(h * 0.72), int(w * 0.14):int(w * 0.86)]
    g = cv2.cvtColor(cv2.resize(core, (32, 15), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32).ravel()
    g -= g.mean(); n = np.linalg.norm(g) + 1e-6; return g / n


def find_hand_boundaries(export_path, clip_paths, progress=None):
    """편집본의 각 프레임이 '어느 핸드 클립'에서 왔는지 맞춰서, 핸드가 바뀌는 지점만 찾는다
    (같은 핸드 안에서 자른 곳은 무시) → [(경계 프레임 번호, 앞 핸드, 뒤 핸드)]"""
    lib = []; owner = []
    for ci, p in enumerate(clip_paths):
        cap = cv2.VideoCapture(p); j = 0
        while True:
            ok, fr = cap.read()
            if not ok: break
            if j % 2 == 0: lib.append(_fp(fr)); owner.append(ci)          # 클립은 한 장 건너 저장 (속도 2배, 경계 정확도엔 영향 없음)
            j += 1
        cap.release()
        if progress: progress(0.4 * (ci + 1) / max(1, len(clip_paths)))
    if not lib: return [], 30
    L = np.stack(lib); owner = np.array(owner)
    cap = cv2.VideoCapture(export_path); fps = cap.get(cv2.CAP_PROP_FPS) or 30; total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1)
    nclip = len(clip_paths); starts = np.flatnonzero(np.r_[True, owner[1:] != owner[:-1]]); clip_of_start = owner[starts]
    cms = []; poss = []; buf = []; chg = []; prev_fp = [None]; ends = np.r_[starts[1:], len(owner)]
    def flush():
        if not buf: return
        B_ = np.stack(buf)
        for v in B_:                                               # 바로 앞 프레임과 얼마나 다른지 (실제 컷 자리 찾기용)
            chg.append(0.0 if prev_fp[0] is None else float(1 - np.dot(v, prev_fp[0]))); prev_fp[0] = v
        S = B_ @ L.T
        cm = np.full((len(B_), nclip), -1.0, np.float32); cm[:, clip_of_start] = np.maximum.reduceat(S, starts, axis=1)      # 클립별 최고 점수
        ps = np.zeros((len(B_), nclip), np.int32)                                                       # 클립 안에서 가장 닮은 장면의 위치 (시간이 이어지는지 보려고)
        for s0, e0, ci in zip(starts, ends, clip_of_start): ps[:, ci] = S[:, s0:e0].argmax(1)
        cms.append(cm); poss.append(ps); buf.clear()
    i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        buf.append(_fp(fr)); i += 1
        if len(buf) >= 256: flush()
        if progress and i % 60 == 0: progress(0.4 + 0.6 * i / total)
    flush(); cap.release()
    if not cms: return [], fps
    CM = np.concatenate(cms); POS = np.concatenate(poss); n = len(CM); ch = np.array(chg)
    # 가장 그럴듯한 라벨 줄 찾기 (비터비): 점수 합이 크되, 라벨을 바꿀 때마다 벌점 → 앞뒤 여백이 겹치는 클립 사이에서 왔다갔다 하지 않고,
    # 진짜 다른 핸드는 점수 차가 쌓여서 넘어감. 마지막 칸 = '핸드 아님'(로비·검은 화면) 고정 점수 0.6
    SC = np.concatenate([CM, np.full((n, 1), 0.6, np.float32)], axis=1); K = SC.shape[1]; PEN = 0.3
    dp = SC[0].astype(np.float64).copy(); back = np.zeros((n, K), np.int16)
    for t in range(1, n):
        arg = int(dp.argmax()); sw = dp[arg] - PEN; stay = dp >= sw
        back[t] = np.where(stay, np.arange(K), arg); dp = np.where(stay, dp, sw) + SC[t]
    path = np.empty(n, np.int32); cur = int(dp.argmax())
    for t in range(n - 1, -1, -1):
        path[t] = cur; cur = int(back[t, cur])
    sm = np.where(path == K - 1, -1, path)
    # 바뀌는 자리를 실제 컷으로: 두 라벨 점수가 거의 같은(겹치는) 구간 안에서 화면이 가장 크게 바뀌는 프레임
    k = 1
    while k < n:
        if sm[k] != sm[k - 1]:
            a_, b_ = int(sm[k - 1]), int(sm[k]); ia = a_ if a_ >= 0 else K - 1; ib = b_ if b_ >= 0 else K - 1
            lo_ = k
            while lo_ > 1 and sm[lo_ - 1] == a_ and abs(float(SC[lo_ - 1, ia]) - float(SC[lo_ - 1, ib])) < 0.015 and k - lo_ < fps * 8: lo_ -= 1
            hi_ = k
            while hi_ < n - 1 and sm[hi_] == b_ and abs(float(SC[hi_, ia]) - float(SC[hi_, ib])) < 0.015 and hi_ - k < fps * 8: hi_ += 1
            if hi_ > lo_:
                # 진짜 컷 = 화면이 바뀌면서(ch) 동시에 '클립 안 시간'이 끊기는 프레임. 결과 배너처럼 화면만 크게 바뀌는 건 시간이 이어지므로 제외
                def cont(ci, t0, t1):
                    """ci 클립 안에서 t0~t1 프레임이 시간순으로 이어지는 비율"""
                    if ci < 0: return 0.5
                    t0, t1 = max(1, t0), min(n, t1)
                    if t1 - t0 < 2: return 0.0
                    d = np.diff(POS[t0 - 1:t1, ci].astype(np.int32)); return float((np.abs(d - 0.5) <= 2).mean())
                cand_ = [t_ for t_ in range(max(1, lo_), hi_ + 1) if ch[t_] >= 0.02]
                if cand_:      # 진짜 컷: (1) 컷 앞은 a가, 뒤는 b가 조금이라도 더 닮아야 하고 (2) 앞은 a·뒤는 b 클립에서 시간이 이어지고 (3) 화면 변화가 큰 곳
                    dz = (SC[lo_:hi_ + 1, ia].astype(np.float64) - SC[lo_:hi_ + 1, ib].astype(np.float64)); cs = np.r_[0.0, np.cumsum(dz)]
                    gain = lambda t_: float(cs[t_ - lo_] - (cs[-1] - cs[t_ - lo_]))          # t_ 앞 구간의 (a-b) 합 + 뒤 구간의 (b-a) 합
                    j = max(cand_, key=lambda t_: (round(gain(t_), 2), round(cont(a_, t_ - 14, t_) + cont(b_, t_ + 1, t_ + 15), 2), ch[t_]))
                else: j = lo_ + int(np.argmax(ch[lo_:hi_ + 1]))
                if ch[j] >= 0.02:
                    if j > k: sm[k:j] = a_
                    elif j < k: sm[j:k] = b_
                    k = max(k, j)
        k += 1
    # 구간: 같은 라벨이 이어지는 덩어리 [(라벨, 시작, 끝)] — 라벨 -1 = 핸드 클립이 아닌 것(로비·다른 화면). 너무 짧은 덩어리(0.5초 미만)는 옆에 붙임
    runs = []
    for k in range(len(sm)):
        if runs and runs[-1][0] == sm[k]: runs[-1][2] = k + 1
        else: runs.append([int(sm[k]), k, k + 1])
    merged = []
    for r_ in runs:
        if merged and (r_[2] - r_[1]) < fps * 0.5: merged[-1][2] = r_[2]           # 짧은 조각은 앞 덩어리에
        elif merged and merged[-1][0] == r_[0]: merged[-1][2] = r_[2]
        else: merged.append(r_)
    runs = [(a_, b_, c_) for a_, b_, c_ in merged]
    bounds = [(runs[i][1], runs[i - 1][0], runs[i][0]) for i in range(1, len(runs))]   # 덩어리가 바뀌는 곳 전부 (로비 앞뒤 포함)
    find_hand_boundaries.last_runs = runs
    return bounds, fps


_FX = {}
def get_fx(W, H):
    """같은 해상도면 노이즈 등을 다시 안 만들고 재사용 (미리보기 빠르게)"""
    if (W, H) not in _FX: _FX[(W, H)] = Fx(W, H)
    return _FX[(W, H)]


class Fx:
    def __init__(self, W, H):
        self.W, self.H = W, H
        self.X, self.Y = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
        self.cx, self.cy = W / 2, H / 2
        self.R = np.sqrt((self.X - self.cx) ** 2 + (self.Y - self.cy) ** 2); self.TH = np.arctan2(self.Y - self.cy, self.X - self.cx)
        self.RMAX = math.hypot(W, H) / 2
        rng = np.random.default_rng(21)
        def noise(sc, blur):
            n = cv2.GaussianBlur(rng.standard_normal((max(2, H // sc), max(2, W // sc))).astype(np.float32), (0, 0), blur)
            n = cv2.resize(n, (W, H), interpolation=cv2.INTER_CUBIC); return (n - n.min()) / (n.max() - n.min() + 1e-6)
        self.N1 = noise(16, 2.0); self.N2 = noise(6, 1.5)
        self.NL = noise(9, 1.5); self.NF = noise(4, 0.9); self.N3 = noise(30, 3.0)
        self.k = W / 1776.0                         # 해상도 비례
        self.INK = np.array([60, 38, 24], np.float32); self.NAVY = np.array([44, 29, 22], np.float32)

    def _warp(self, img, mx, my): return cv2.remap(img, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT).astype(np.float32)

    def _blend(self, a, b, m, mx, my):
        m = np.clip(m, 0, 1)[..., None]; return self._warp(b, mx, my) * m + self._warp(a, mx, my) * (1 - m)

    @staticmethod
    def _sig(z): return 1 / (1 + np.exp(np.clip(z, -60, 60)))

    def comp(self, style, a, b, p):
        X, Y, W, H, k = self.X, self.Y, self.W, self.H, self.k
        e = 0.5 - 0.5 * math.cos(math.pi * p); A_ = a.astype(np.float32); B_ = b.astype(np.float32)
        if style == "파도":
            SIG = 110 * k; xc = -2.5 * SIG + (W + 5 * SIG) * e; g = np.exp(-((X - xc) / SIG) ** 2); ph = p * 2 * math.pi * 2.5
            mx = X + 28 * k * g * np.sin(Y / (38 * k) + ph); my = Y + 14 * k * g * np.cos(X / (52 * k) - ph)
            return self._blend(A_, B_, self._sig((X - xc) / (SIG * 0.45)), mx, my)
        if style == "잉크 방울":
            wob = 1 + 0.22 * (np.sin(self.TH * 5 + p * 4) * 0.6 + np.sin(self.TH * 9 - p * 6) * 0.4) * (self.N1 * 0.8 + 0.2)
            rc = (self.RMAX * 1.15) * e; d = self.R - rc * wob; g = np.exp(-(d / (60 * k)) ** 2)
            ux, uy = (X - self.cx) / (self.R + 1), (Y - self.cy) / (self.R + 1)
            return self._blend(A_, B_, self._sig(d / (25 * k)), X + ux * 18 * k * g, Y + uy * 18 * k * g)
        if style == "해안선 물결":
            edge = W * (1.25 * e - 0.12) + 90 * k * np.sin(Y / (90 * k) + p * 5) + 40 * k * np.sin(Y / (37 * k) - p * 3)
            d = X - edge; g = np.exp(-(d / (70 * k)) ** 2)
            return self._blend(A_, B_, self._sig(d / (22 * k)), X - 26 * k * g, Y + 10 * k * g * np.sin(X / (25 * k)))
        if style == "젖은 붓":
            edge = W * (1.3 * e - 0.15) - (Y - self.cy) * 0.25 + 70 * k * (self.N2 - 0.5) * 2 + 25 * k * np.sin(Y / (9 * k))
            d = X - edge; g = np.exp(-(d / (50 * k)) ** 2)
            return self._blend(A_, B_, self._sig(d / (14 * k)), X - 14 * k * g, Y)
        if style == "물러나며 덮음":
            s_ = 1 - 0.06 * e; M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, s_)
            back = cv2.warpAffine(A_, M, (W, H), borderMode=cv2.BORDER_CONSTANT, borderValue=(44, 29, 22)) * (1 - 0.45 * e)
            x = W * (1 - e); Mb = np.float32([[1, 0, x], [0, 1, 0]]); nb = cv2.warpAffine(B_, Mb, (W, H))
            m = (X >= x)[..., None].astype(np.float32); sh = np.clip(1 + (X - x) / (56 * k), 0, 1) * (X < x) * (0 < e < 1)
            return (nb * m + back * (1 - m)) * (1 - 0.4 * sh[..., None])
        if style == "구름 그림자":
            c = -W * 0.6 + W * 2.2 * e; band = np.exp(-((X - c) / (W * 0.32)) ** 2) * (0.7 + 0.3 * self.N3)
            # 세로 경계를 가우시안으로 흐린 것 = 정규분포 누적값 → 한 줄만 계산해서 전체에 씀 (전엔 화면 전체를 흐려서 7배 느렸음)
            row = np.array([0.5 * (1 - math.erf((x_ - c) / (50 * k * 1.41421356))) for x_ in range(W)], np.float32)
            sm = row[None, :, None]
            return (B_ * sm + A_ * (1 - sm)) * (1 - 0.62 * band[..., None])
        if style == "잉크 흘러내림":
            drip = 0.16 * self.NL[0:1, :]; ee = lambda t: 0.5 - 0.5 * math.cos(math.pi * min(1, max(0, t)))
            if p < 0.5: y = (ee(p / 0.5) * 1.3 - 0.1 - drip) * H; m = np.clip((y - Y) / (24 * k) + 0.5, 0, 1); return self._cover(A_, m)
            y = (ee((p - 0.5) / 0.5) * 1.3 - 0.1 - drip) * H; m = 1 - np.clip((y - Y) / (24 * k) + 0.5, 0, 1); return self._cover(B_, m)
        if style == "잉크 띠":
            bw = W * 0.75; c = -bw / 2 + (W + bw) * e; sl = X + (Y - H / 2) * 0.35
            rag = 40 * k * (self.NL - 0.5) * 2 + 12 * k * (self.NF - 0.5) * 2
            m = self._sig((np.abs(sl - c) - bw / 2 + rag) / (10 * k)); src = np.where((sl < c)[..., None], B_, A_).astype(np.float32)
            return self._cover(src, m)
        return B_ if p >= 0.5 else A_

    def _cover(self, src, m):
        """남색 잉크로 덮기 (잉크 결 살짝, 경계에 옅은 그늘)"""
        c = self.INK * (0.85 + 0.3 * (self.NL[..., None] - 0.5)); m = np.clip(m, 0, 1)[..., None]; r = 4 * m * (1 - m)
        return (src * (1 - m) + c * m) * (1 - 0.25 * r)


def pick_styles(mode, n, seed=7):
    if mode in STYLES: return [mode] * n
    if mode in ("5개 번갈아", "4개 번갈아"): return [STYLES[i % len(STYLES)] for i in range(n)]
    rnd = random.Random(seed); out = []
    for i in range(n):
        s = rnd.choice(STYLES)
        while out and s == out[-1]: s = rnd.choice(STYLES)
        out.append(s)
    return out


def _half(style, fps, dur=None):
    return max(3, int(round((dur if dur else STYLE_DUR.get(style, 0.9)) * fps / 2)))


class Cancelled(Exception): pass


def _ffmpeg_frame(src, k, fps):
    """cv2로 못 읽을 때(한글 경로·탐색 실패 등) ffmpeg로 그 프레임 한 장 꺼내기"""
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0, k) / fps:.4f}", "-i", src, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "bmp", "-"], capture_output=True)
        if r.returncode == 0 and r.stdout:
            im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
            if im is not None: return im
        log(f"ffmpeg 프레임 추출 실패 k={k}: {r.stderr.decode(errors='ignore')[-200:]}")
    except Exception as ex: log("ffmpeg 프레임 추출 오류: " + str(ex))
    return None


def _grab_frames(src, idxs):
    """필요한 프레임만 집어오기 — 멀리 있는 건 근처로 건너뛰고(seek) 정확한 번호까지 읽음. 못 읽으면 ffmpeg로 한 번 더"""
    out = {}; cap = cv2.VideoCapture(src); pos = 0; opened = cap.isOpened(); fps = (cap.get(cv2.CAP_PROP_FPS) or 30) if opened else 30
    for k in sorted(set(int(i) for i in idxs if i is not None and i >= 0)):
        fr = None
        if opened:
            if k - pos > 90 or k < pos:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, k - 30)); pos = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
                if pos > k: cap.set(cv2.CAP_PROP_POS_FRAMES, 0); pos = 0
            while pos <= k:
                ok, fr = cap.read()
                if not ok: fr = None; break
                pos += 1
        if fr is None:
            fr = _ffmpeg_frame(src, k, fps)
            if fr is None and k > 0: fr = _ffmpeg_frame(src, k - 1, fps)      # 마지막 프레임 근처면 한 장 앞으로
        if fr is not None: out[k] = fr
    if opened: cap.release()
    return out


def apply_transitions(src, dst, cuts, styles, dur=None, progress=None, frame_range=None, cancel=None, out_w=None, stamps=None, stamp_cfg=None, banner=None, with_audio=False):
    """길이를 바꾸지 않는 방식: 컷 앞쪽 절반은 '지금 화면 → 다음 장면 첫 화면', 뒤쪽 절반은 '이전 장면 끝 화면 → 지금 화면'으로 섞는다.
    styles[i]가 '넣지 않기'면 그 자리는 그대로 둠. frame_range=(a,b)면 그 구간만 잘라서 저장(미리보기용)."""
    W, H, fps, total_dur, has_audio = probe(src)
    if W <= 0 or H <= 0: raise RuntimeError("영상을 못 읽었어요 (파일이 깨졌거나 영상이 아님)")
    if out_w and out_w < W: W, H = int(out_w) // 2 * 2, int(round(H * out_w / W)) // 2 * 2      # 미리보기용 작은 크기
    fx = get_fx(W, H)
    pairs = [(c, st) for c, st in zip(cuts, styles) if st and st != NONE and st in STYLES]
    # 전환에 쓰는 '컷 앞뒤 한 장'은 그 자리에 올 때 읽고, 지나가면 버린다 (핸드가 많아도 메모리가 안 늘어남)
    keyf = {}
    def need_key(c):
        if c in keyf and (c - 1) in keyf: return True
        for k_ in [k_ for k_ in keyf if k_ < c - 2]: keyf.pop(k_, None)
        got = _grab_frames(src, [c - 1, c])
        if (c - 1) not in got or c not in got: keyf[c] = keyf[c - 1] = None; return False
        for k_, v in got.items(): keyf[k_] = cv2.resize(v, (W, H)) if (v.shape[1], v.shape[0]) != (W, H) else v
        return True
    win = {}
    for c, st in pairs:
        if c < 1: continue
        h = _half(st, fps, dur)
        for j in range(max(0, c - h), c + h):
            if j not in win: win[j] = (c, st, h)          # 자리끼리 겹치면 앞 자리 우선
    lo, hi = frame_range if frame_range else (0, 10 ** 9)
    # 도장 계획: 프레임 번호 → 그 도장의 RGBA 프레임 생성기
    total_f = int(probe(src)[3] * fps) if stamps else 0
    if stamps:
        adj = []
        for start, won, limit in stamps:
            adj.append((start, won, limit - int(round(END_BEFORE_CUT * fps))))         # 확정: 핸드가 끝나는(컷) 0.13초 전에 사라짐
        stamps = adj
    if stamps and frame_range: stamps = [s_ for s_ in stamps if lo - int(fps * 0.5) <= s_[0] < hi]
    plan = _stamp_plan(stamps, fps, total_f, hold_sec=(stamp_cfg or {}).get("hold_sec")) if stamps else []
    gens = {}
    if plan:
        from PIL import Image
        import pe_core as C, pe_brush38 as B
        cfg = stamp_cfg or {}
        for k, pl in enumerate(plan):
            png = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기", f"stamp_{k}.png"); os.makedirs(os.path.dirname(png), exist_ok=True)
            B.make_png(pl["won"], png, scale=cfg.get("scale", 1.0), canvas_w=W, keep_small=cfg.get("keep_small", False))
            stim = Image.open(png).convert("RGBA")
            sx, sy = int(cfg.get("pos_x", 0.4167) * W), int(cfg.get("pos_y", 0.805) * H)
            pl["gen"] = C._stamp_anim_frames(stim, W, H, sx, sy, hold=pl["hold"], fps=fps, dust=cfg.get("dust", 0.4), fade=pl.get("fade", 0.0))
    # 현재 금액 표시: banner = dict(segs=[(lo, hi, before_text, after_text)], cfg=...) — after는 도장이 찍히는(쿵) 순간부터
    bsegs = []
    if banner:
        for lo_, hi_, b_txt, a_txt in banner["segs"]:
            sw = None
            for pl in plan:
                if lo_ <= pl["start"] < hi_: sw = pl["start"] + int(0.27 * fps) + int(round(AMOUNT_DELAY_FR / 30.0 * fps)); break
            bsegs.append((lo_, hi_, b_txt, a_txt, sw))
    bx, by = (int(banner["cfg"].get("x", 0.004) * W), int(banner["cfg"].get("y", 0.045) * H)) if banner else (0, 0)
    def banner_over(fr, i):
        for lo_, hi_, b_txt, a_txt, sw in bsegs:
            if lo_ <= i < hi_:
                txt = a_txt if (sw is not None and i >= sw and a_txt) else b_txt
                if not txt: return fr
                ov = banner_image(txt, W, H, banner["cfg"]); h_, w_ = ov.shape[:2]; y1, x1 = min(H, by + h_), min(W, bx + w_)
                reg = fr[by:y1, bx:x1].astype(np.float32); o = ov[:y1 - by, :x1 - bx]; a = o[..., 3:4] / 255
                fr = fr.copy(); fr[by:y1, bx:bx + (x1 - bx)] = np.clip(reg * (1 - a) + o[..., :3][..., ::-1] * a, 0, 255).astype(np.uint8)
                if AMOUNT_FX == "dust" and sw is not None and a_txt and sw <= i < sw + int(AMOUNT_FX_SEC * fps):      # ⑤ 먼지
                    q = (i - sw) / (AMOUNT_FX_SEC * fps); cx_, cy_, ah_ = _amount_center(ov, H)
                    lay = amount_fx_layer(W, H, bx + cx_, by + cy_, ah_ * 1.6, q); la = lay[..., 3:4] / 255
                    fr = np.clip(fr.astype(np.float32) * (1 - la) + lay[..., :3][..., ::-1] * la, 0, 255).astype(np.uint8)
                return fr
        return fr
    active = None
    def stamp_over(fr, i):
        nonlocal active
        if active is None:
            for pl in plan:
                if pl["start"] == i: active = pl; break
        if active is None: return fr
        try: buf = next(active["gen"])
        except StopIteration: active = None; return fr
        # 도장이 있는 네모(bbox)만 섞는다. 가만히 있는 구간은 같은 그림이 반복되니 계산해 둔 걸 다시 씀 (속도 2배)
        c_ = active.get("_cache")
        if c_ is None or c_[0] is not buf:
            ov = np.frombuffer(buf, np.uint8).reshape(H, W, 4); al = ov[..., 3]
            rows = np.flatnonzero(al.any(1)); cols = np.flatnonzero(al.any(0))
            if len(rows) == 0: active["_cache"] = (buf, None); return fr
            y0, y1, x0, x1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
            a = al[y0:y1, x0:x1, None].astype(np.float32) / 255; pre = ov[y0:y1, x0:x1, :3][..., ::-1].astype(np.float32) * a
            c_ = (buf, (y0, y1, x0, x1, 1 - a, pre)); active["_cache"] = c_
        if c_[1] is None: return fr
        y0, y1, x0, x1, inv, pre = c_[1]
        fr[y0:y1, x0:x1] = np.clip(fr[y0:y1, x0:x1].astype(np.float32) * inv + pre, 0, 255).astype(np.uint8)
        return fr
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps:.6f}", "-i", "-"]
    if has_audio and not frame_range and not plan: cmd += ["-i", src, "-map", "0:v", "-map", "1:a", "-c:a", "copy"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cap = cv2.VideoCapture(src); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1); i = 0
    if frame_range and lo > 0: cap.set(cv2.CAP_PROP_POS_FRAMES, lo); i = lo
    try:
        while i < hi:
            ok, fr = cap.read()
            if not ok: break
            if fr.shape[1] != W or fr.shape[0] != H: fr = cv2.resize(fr, (W, H))
            if plan: fr = stamp_over(fr, i)
            if i in win:
                c, st, h = win[i]; p = (i - (c - h) + 0.5) / (2 * h)
                if need_key(c) and keyf.get(c) is not None and keyf.get(c - 1) is not None:
                    if i < c: a, b = fr, keyf[c]
                    else: a, b = keyf[c - 1], fr
                    fr = np.clip(fx.comp(st, a, b, p), 0, 255).astype(np.uint8)
            if bsegs: fr = banner_over(fr, i)
            enc.stdin.write(fr.tobytes()); i += 1
            if progress and i % 30 == 0: progress(min(1, (i - lo) / max(1, min(total, hi) - lo)) * (0.97 if not frame_range else 1))
            if cancel and i % 15 == 0 and cancel(): raise Cancelled()
    except Cancelled:
        cap.release(); enc.stdin.close(); enc.wait()
        try: os.remove(dst)
        except Exception: pass
        raise
    finally:
        cap.release()
        try: enc.stdin.close()
        except Exception: pass
        enc.wait()
    if enc.returncode != 0: raise RuntimeError("영상 저장 실패 (ffmpeg)")
    if plan and (not frame_range or with_audio):
        cfg = stamp_cfg or {}; snd = cfg.get("sound") or ensure_sound()
        if not (snd and os.path.exists(snd)): raise RuntimeError("쿵 효과음 파일을 찾을 수 없어요 (app\\sounds\\stamp_kung.mp3). 압축을 다시 풀어주세요")
        tmp = dst + ".tmp.mp4"; os.replace(dst, tmp)
        onset = sound_onset(snd)
        try: mix_sounds(tmp, src, [pl["start"] / fps + 0.27 - onset for pl in plan], snd, dst, vol=cfg.get("sound_vol", 1.0), src_offset=(lo / fps if frame_range else 0.0))
        finally:
            try: os.remove(tmp)
            except Exception: pass
    return dst


def replace_dips(src, dst, dips, styles, progress=None, frame_range=None, cancel=None, out_w=None):
    """암전 구간 [s,e]를 '암전 직전 화면 → 암전 직후 화면' 전환으로 교체 (길이 그대로)"""
    W, H, fps, total_dur, has_audio = probe(src)
    if out_w and out_w < W: W, H = int(out_w) // 2 * 2, int(round(H * out_w / W)) // 2 * 2
    fx = get_fx(W, H)
    pairs = [(d, st) for d, st in zip(dips, styles) if st and st != NONE and st in STYLES]
    keyf = _grab_frames(src, sorted({k for (s_, e_), st in pairs for k in (s_ - 1, e_ + 1)}))
    keyf = {k: (cv2.resize(v, (W, H)) if (v.shape[1], v.shape[0]) != (W, H) else v) for k, v in keyf.items()}
    win = {}
    for (s_, e_), st in pairs:
        if (s_ - 1) in keyf and (e_ + 1) in keyf:
            for j in range(s_, e_ + 1): win[j] = (s_, e_, st)
    lo, hi = frame_range if frame_range else (0, 10 ** 9)
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps:.6f}", "-i", "-"]
    if has_audio and not frame_range: cmd += ["-i", src, "-map", "0:v", "-map", "1:a", "-c:a", "copy"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cap = cv2.VideoCapture(src); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1); i = 0
    if frame_range and lo > 0: cap.set(cv2.CAP_PROP_POS_FRAMES, lo); i = lo
    try:
        while i < hi:
            ok, fr = cap.read()
            if not ok: break
            if fr.shape[1] != W or fr.shape[0] != H: fr = cv2.resize(fr, (W, H))
            if i in win:
                s_, e_, st = win[i]; p = (i - s_ + 0.5) / (e_ - s_ + 1)
                fr = np.clip(fx.comp(st, keyf[s_ - 1], keyf[e_ + 1], p), 0, 255).astype(np.uint8)
            enc.stdin.write(fr.tobytes()); i += 1
            if progress and i % 30 == 0: progress(min(1, (i - lo) / max(1, min(total, hi) - lo)))
            if cancel and i % 15 == 0 and cancel(): raise Cancelled()
    except Cancelled:
        cap.release(); enc.stdin.close(); enc.wait()
        try: os.remove(dst)
        except Exception: pass
        raise
    finally:
        cap.release()
        try: enc.stdin.close()
        except Exception: pass
        enc.wait()
    if enc.returncode != 0: raise RuntimeError("영상 저장 실패 (ffmpeg)")
    return dst


# ---------------- 도장·쿵 같이 넣기 ----------------
def clip_amount(path):
    """클립 이름 'NN_누적X_HAND_결과_후누적Y.mp4'에서 결과 금액(원) 꺼내기. 없으면 None"""
    import re
    base = os.path.splitext(os.path.basename(path))[0]; parts = base.split("_")
    cands = [x for x in parts[1:] if re.match(r"^[+\-]", x) and "누적" not in x]
    if not cands: return None
    try:
        import pe_core as C
        return C.parse_money(cands[0], mode="atoz")
    except Exception: return None


def clip_bank(path):
    """클립 이름에서 (누적 전, 누적 후) 원 단위. 없으면 (None, None)"""
    import re
    base = os.path.splitext(os.path.basename(path))[0]; parts = base.split("_"); b0 = b1 = None
    try:
        import pe_core as C
        for i, x in enumerate(parts):
            val = lambda pre: (x[len(pre):] if len(x) > len(pre) else (parts[i + 1] if i + 1 < len(parts) else ""))   # '누적-500만' / '누적_67만' 둘 다
            if x.startswith("후누적"): b1 = C.parse_money(val("후누적"), mode="atoz")
            elif x.startswith("누적"): b0 = C.parse_money(val("누적"), mode="atoz")
    except Exception: pass
    return b0, b1


_BANNER_CACHE = {}
def banner_image(text_amount, W, H, cfg=None):
    """왼쪽 위 '현재 / 금액' 표시 RGBA (화면 크기 기준). 글꼴 Poor Story(사용자 CapCut과 동일), 캐시됨"""
    from PIL import Image, ImageDraw, ImageFont
    cfg = cfg or {}; key = (text_amount, W, H, json.dumps(cfg, sort_keys=True))
    if key in _BANNER_CACHE: return _BANNER_CACHE[key]
    fdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    fp = os.path.join(fdir, cfg.get("font", "PoorStory-Regular.ttf"))
    if not os.path.exists(fp): fp = os.path.join(fdir, "NotoSansKR-Black.ttf")
    s1 = int(H * cfg.get("size", 0.055)); s2 = int(s1 * 0.92)
    f1 = ImageFont.truetype(fp, s1); f2 = ImageFont.truetype(fp, s2)
    neg = text_amount.startswith("-")
    col = tuple(cfg.get("neg_color", (235, 40, 40))) if neg else (tuple(cfg.get("pos_color", (90, 220, 120))) if text_amount != "0" else (235, 235, 235))
    lay = Image.new("RGBA", (int(s1 * 8), int(s1 * 2.2)), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
    bb1 = f1.getbbox("현재"); bb2 = f2.getbbox(text_amount); w1 = bb1[2] - bb1[0]; w2 = bb2[2] - bb2[0]
    pad = s1 * 0.95; cx = pad + w1 / 2                                # '현재'는 늘 같은 자리, 금액은 '현재' 가운데에 맞춰 정렬 (짧든 길든)
    x1 = cx - w1 / 2 - bb1[0]; x2 = max(2, cx - w2 / 2 - bb2[0])
    for dx, dy in ((2, 2),):
        d.text((x1 + dx, 2 + dy), "현재", font=f1, fill=(0, 0, 0, 150)); d.text((x2 + dx, s1 * 0.95 + dy), text_amount, font=f2, fill=(0, 0, 0, 150))
    d.text((x1, 2), "현재", font=f1, fill=(255, 255, 255, 255)); d.text((x2, s1 * 0.95), text_amount, font=f2, fill=col + (255,))
    arr = np.array(lay).astype(np.float32); _BANNER_CACHE[key] = arr; return arr


AMOUNT_FX = "dust"            # 현재 금액 바뀔 때 효과 — 대표님 8차 선택: ⑤ 먼지 (확정)
AMOUNT_FX_SEC = 0.6


def _amount_center(ov, H):
    """현재 금액 그림(RGBA)에서 금액 글자 부분의 중심·높이 (그림 안 좌표)"""
    s1 = int(H * 0.055); split = int(s1 * 0.95)
    a = ov[split:, :, 3] > 30
    if not a.any(): return ov.shape[1] * 0.3, ov.shape[0] * 0.7, s1
    ys, xs = np.where(a); return float(xs.mean()), float(ys.mean() + split), float(ys.max() - ys.min() + 1)


def amount_fx_layer(W, H, cx, cy, size, q, seed=3):
    """⑤ 먼지: 금액 글자에서 작은 먼지가 퍼졌다 사라짐 (q: 0→1 진행). RGBA float32"""
    import math
    lay = np.zeros((H, W, 4), np.float32); rnd = np.random.default_rng(seed)
    for k in range(18):
        ang = rnd.uniform(0, 6.28); spd = rnd.uniform(0.5, 1); r = size * (0.2 + spd * 1.2 * (1 - (1 - q) ** 2))
        x = cx + math.cos(ang) * r; y = cy + math.sin(ang) * r * 0.6 - size * 0.3 * q
        rad = int(size * (0.08 + 0.12 * q)); c = int(170 + 40 * rnd.random()); a = int(255 * 0.8 * (1 - q) ** 1.3)
        if 0 <= int(x) < W and 0 <= int(y) < H: cv2.circle(lay, (int(x), int(y)), max(1, rad), (c - 25, c - 10, c, a), -1)
    return cv2.GaussianBlur(lay, (0, 0), max(0.5, size * 0.05))


def _cleanup_work(dst):
    """뽑다 만 작업 파일 지우기"""
    for p_ in (dst[:-4] + ".작업중.mp4", dst[:-4] + ".작업중.mp4.tmp.mp4", dst + ".tmp.mp4"):
        try:
            if os.path.isfile(p_): os.remove(p_)
        except Exception: pass


def cleanup_stale(video_path):
    """편집본 옆에 남은 옛 작업 파일(*.작업중.mp4) 정리 — 전에 뽑다가 꺼진 흔적"""
    try:
        d = os.path.dirname(os.path.abspath(video_path)); n = 0
        for f in os.listdir(d):
            if f.endswith(".작업중.mp4") or f.endswith(".작업중.mp4.tmp.mp4"):
                try: os.remove(os.path.join(d, f)); n += 1
                except Exception: pass
        return n
    except Exception: return 0


def result_refs(clip_dir):
    """프로젝트 학습로그에서 핸드별 'R 누른 순간' 화면(결과 화면) 지문 → {핸드번호: 지문}"""
    proj = os.path.dirname(os.path.abspath(clip_dir)); ld = os.path.join(proj, "학습데이터"); lp = os.path.join(ld, "학습로그.jsonl")
    out = {}
    if not os.path.exists(lp): return out
    try:
        for line in open(lp, encoding="utf-8"):
            try: r = json.loads(line)
            except Exception: continue
            if r.get("kind") == "commit" and r.get("ocr_frame") and r.get("n"):
                fp = os.path.join(ld, r["ocr_frame"])
                if os.path.exists(fp): out[int(r["n"])] = fp
    except Exception as ex: log(ex)
    res = {}
    for n, fp in out.items():
        try:
            im = cv2.imdecode(np.fromfile(fp, np.uint8), cv2.IMREAD_COLOR)
            if im is not None: res[n] = _fp(im)
        except Exception: pass
    return res


def locate_results(src, segments, refs, progress=None, step=2):
    """segments=[(핸드번호, lo, hi)] 구간 안에서 결과 화면 지문과 가장 비슷한 프레임 찾기 → {핸드번호:(프레임, 점수)}"""
    want = {n: (lo, hi) for n, lo, hi in segments if n in refs}
    if not want: return {}
    cap = cv2.VideoCapture(src); total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1); i = 0; best = {}
    hi_all = max(h for l, h in want.values())
    while i < hi_all:
        ok, fr = cap.read()
        if not ok: break
        if i % step == 0:
            f = None
            for n, (lo, hi) in want.items():
                if lo <= i < hi:
                    if f is None: f = _fp(fr)
                    sc = float(np.dot(f, refs[n]))
                    if n not in best or sc > best[n][1]: best[n] = (i, sc)
        i += 1
        if progress and i % 90 == 0: progress(min(1, i / max(1, hi_all)))
    cap.release(); return best


def _stamp_plan(stamps, fps, total, hold_sec=None):
    """[(시작프레임, 금액, 끝제한프레임)] → 겹치지 않게 정리한 목록. hold_sec가 있으면 쿵 뒤 그 초만 있다가 사라짐(0.2초 페이드)"""
    out = []
    for st in sorted(stamps, key=lambda x: x[0]):
        start, won, limit = st
        if out and start < out[-1]["end"]: start = out[-1]["end"]
        lim = min(limit, total)
        if hold_sec: lim = min(lim, int(start + (0.27 + hold_sec + 0.2) * fps))
        if lim - start < int(0.8 * fps): start = lim - int(0.8 * fps)      # 핸드가 결과 직후 바로 끝나면 도장을 조금 앞당겨서라도 0.8초는 보이게
        if start < 0 or (out and start < out[-1]["end"]): continue
        n_drop = int(0.27 * fps); fade = 0.2 if hold_sec else 0.0
        hold = max(0.4, (lim - start - n_drop - int(fade * fps)) / fps + 0.001)   # 끝 프레임까지 딱 맞게
        out.append(dict(start=int(start), won=won, hold=hold, end=int(lim), fade=fade))
    return out


def sound_onset(path):
    """효과음 파일에서 '쿵'이 실제로 터지는 시각(초). 도장 찍히는 프레임에 이 시각이 오도록 맞춘다"""
    try:
        pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True).stdout
        a = np.abs(np.frombuffer(pcm, np.int16).astype(np.float32)); n = len(a) // 160
        if n < 2: return 0.0
        env = a[:n * 160].reshape(n, 160).mean(1); th = env.max() * 0.5
        return float(np.argmax(env > th) * 0.01)
    except Exception as ex: log("효과음 분석 실패: " + str(ex)); return 0.0


DEFAULT_SOUND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", "stamp_kung.mp3")


JINGLE_TMPL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", "result_jingle.npy")
JINGLE_LAST = 1.11            # 템플릿 시작부터 마지막 띵까지 (초)
HIT_BEFORE_LAST = 0.10        # 쾅 = 마지막 띵 0.10초 전  (확정값)
END_BEFORE_CUT = 0.13         # 도장은 핸드 끝(전환 시작) 0.13초 전에 사라짐 (확정값)
AMOUNT_DELAY_FR = 2           # 현재 금액은 쾅 뒤 2프레임에 바뀜 (확정값)
SOUND_VOL = 0.22              # 쿵 소리 크기 (확정값)
FALLBACK_AFTER_RESULT = 1.0   # 징글을 못 찾으면 결과 화면 뜨고 1.0초 뒤 쾅


def _audio_spec(path, t0, t1):
    SR, HOP, N = 16000, 160, 512
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0, t0):.3f}", "-t", f"{max(0.5, t1 - t0):.3f}", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"], capture_output=True)
    a = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768
    if len(a) < N + HOP: return None
    n = (len(a) - N) // HOP + 1; win = np.hanning(N); fr = np.lib.stride_tricks.as_strided(a, (n, N), (a.strides[0] * HOP, a.strides[0]))
    S = np.abs(np.fft.rfft(fr * win, axis=1)); S = np.log1p(S * 20); S = S[:, 20:200]; S = S - S.mean(1, keepdims=True); S /= (np.linalg.norm(S, axis=1, keepdims=True) + 1e-6); return S


def find_jingle(path, t0, t1):
    """t0~t1 초 사이에서 결과 효과음(띵띠리리띵)을 찾아 (점수, 마지막 띵 시각) 반환. 못 찾으면 (0, None).
    구간 안에 여러 번 나오면(앞 핸드 결과 소리가 앞여백에 남은 경우 등) 가장 뒤의 것을 고른다 — 결과는 핸드 끝에 있으니까"""
    try:
        if not os.path.exists(JINGLE_TMPL): return 0.0, None
        T_ = np.load(JINGLE_TMPL); S = _audio_spec(path, t0, t1)
        if S is None or len(S) <= len(T_): return 0.0, None
        L = len(T_); n = len(S) - L
        scores = np.array([float((S[k:k + L] * T_).sum()) / L for k in range(0, n, 2)])
        best = float(scores.max())
        if best < 0.6: return best, None
        ok_ = np.flatnonzero(scores >= max(0.6, best - 0.15))            # 충분히 닮은 자리들
        k = int(ok_[-1]) * 2                                              # 그중 가장 뒤 덩어리의
        grp = [int(ok_[-1])]
        for q in ok_[::-1][1:]:
            if grp[-1] - int(q) <= 15: grp.append(int(q))
            else: break
        k = int(max(grp, key=lambda q: scores[q])) * 2; sc = float(scores[k // 2])   # 꼭대기
        for kk in range(max(0, k - 2), min(n, k + 3)):                    # 1프레임 단위로 정밀화
            v = float((S[kk:kk + L] * T_).sum()) / L
            if v > sc: sc, k = v, kk
        return sc, t0 + k * 0.01 + JINGLE_LAST
    except Exception as ex: log("징글 탐지 오류: " + str(ex)); return 0.0, None


CLEAR_DROP = 0.82             # 결과 화면과의 닮음이 이 아래로 떨어져 0.2초 유지되면 '판이 정리됨'


def find_table_clear(src, hit_frame, hi_frame, fps, cancel=None):
    """쾅 뒤에 결과 화면(공용 카드·결과 배너)이 사라지고 판이 깨끗해지는 첫 프레임. 핸드 끝(hi_frame)까지 안 나오면 None.
    결과가 떠 있는 0.1~0.43초의 화면을 기준으로, 그 화면과 확 달라져서 0.2초 이상 이어지는 지점을 찾는다 (말만 계속하고 화면이 그대로면 안 잡힘)"""
    try:
        hit_frame = int(hit_frame); hi_frame = int(hi_frame)
        if hi_frame - hit_frame < int(fps * 0.7): return None
        cap = cv2.VideoCapture(src)
        if not cap.isOpened(): return None
        st_ = max(0, hit_frame - 30); cap.set(cv2.CAP_PROP_POS_FRAMES, st_); pos = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
        if pos > hit_frame: cap.set(cv2.CAP_PROP_POS_FRAMES, 0); pos = 0
        while pos < hit_frame:
            if not cap.grab(): cap.release(); return None
            pos += 1
        a0, a1 = int(round(fps * 0.1)), int(round(fps * 0.43)); hold = max(3, int(round(fps * 0.2))); refs = []; ref = None; run = 0; first = None; k = 0
        while pos < hi_frame:
            ok, fr = cap.read()
            if not ok: break
            v = _fp(fr)
            if k <= a1:
                if k >= a0: refs.append(v)
                if k == a1 and refs:
                    ref = np.mean(refs, 0); ref /= (np.linalg.norm(ref) + 1e-6)
            elif ref is not None:
                if float(np.dot(v, ref)) < CLEAR_DROP:
                    if run == 0: first = pos
                    run += 1
                    if run >= hold: cap.release(); return int(first)
                else: run = 0; first = None
            pos += 1; k += 1
            if cancel and k % 30 == 0 and cancel(): break
        cap.release(); return None
    except Exception as ex: log("판 정리 시점 찾기 오류: " + str(ex)); return None


def ensure_sound():
    """쿵 효과음 경로 — 항상 하나는 돌려줌. 본인 mp3가 없으면(압축 풀다 빠짐 등) 합성 쿵이라도 만들어 씀"""
    if os.path.exists(DEFAULT_SOUND): return DEFAULT_SOUND
    log("효과음 파일이 없어요: " + DEFAULT_SOUND + " → 합성 쿵으로 대신")
    try:
        import pe_core as C
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기"); os.makedirs(d, exist_ok=True)
        if not os.path.exists(os.path.join(d, "1_쿵.wav")): C.make_stamp_sounds(d)
        return os.path.join(d, "1_쿵.wav")
    except Exception as ex: log("합성 쿵도 실패: " + str(ex)); return DEFAULT_SOUND


def mix_sounds(video_noaudio, src, times, snd, dst, vol=1.0, src_offset=0.0):
    """원본 소리 + 각 time(초)에 쿵 → 영상에 입힘 (영상은 그대로 복사). src_offset: 구간 미리보기일 때 영상이 원본의 몇 초부터인지"""
    W, H, fps, dur, has_audio = probe(src); vdur = probe(video_noaudio)[3]
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", video_noaudio]; parts = []; maps = []; n_in = 1
    if has_audio:
        cmd += (["-ss", f"{src_offset:.3f}"] if src_offset else []) + ["-t", f"{vdur + 0.05:.3f}", "-i", src]; parts.append("[1:a]anull[a0]"); maps.append("[a0]"); n_in = 2
    times = [t for t in times if t - src_offset >= -0.05]
    for k, t in enumerate(times):
        cmd += ["-i", snd]; ms = int(max(0, t - src_offset) * 1000); parts.append(f"[{n_in + k}:a]volume={vol},adelay={ms}|{ms}[s{k}]"); maps.append(f"[s{k}]")
    if not maps: cmd += ["-c", "copy", dst]
    elif len(maps) == 1: cmd += ["-filter_complex", parts[0].replace("[a0]", "[out]").replace("[s0]", "[out]"), "-map", "0:v", "-map", "[out]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", dst]
    else:
        fc = ";".join(parts) + ";" + "".join(maps) + f"amix=inputs={len(maps)}:duration=first:normalize=0[out]"
        cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[out]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0: raise RuntimeError("소리 섞기 실패: " + r.stderr[-300:])
    return dst


def make_preview(src, kind, cut, style, dst, fps=30.0, dip=None, out_w=None):
    """한 자리만 앞뒤 1초씩 붙여서 짧은 미리보기 영상 (out_w를 주면 작은 크기로 빨리)"""
    if kind == "dips" and dip:
        s_, e_ = dip; return replace_dips(src, dst, [dip], [style], frame_range=(max(0, s_ - int(fps)), e_ + int(fps)), out_w=out_w)
    h = _half(style, fps); return apply_transitions(src, dst, [cut], [style], frame_range=(max(0, cut - h - int(fps)), cut + h + int(fps)), out_w=out_w)


def make_preview_all(src, kind, items, dst, fps=30.0, dips=None, progress=None, cancel=None):
    """접합부 전부를 3초씩 이어 붙인 확인용 영상. items=[(cut, style, 라벨)]. 각 구간 왼쪽 위에 '1. 핸드 01→02 · 잉크 방울' 라벨"""
    tmpdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기"); os.makedirs(tmpdir, exist_ok=True)
    font = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "NotoSansKR-Black.ttf")
    parts = []
    for n, (c, st, label) in enumerate(items, 1):
        if cancel and cancel(): raise Cancelled()
        raw = os.path.join(tmpdir, f"p{n}_raw.mp4"); out = os.path.join(tmpdir, f"p{n}.mp4")
        make_preview(src, kind, c, st, raw, fps=fps, dip=(dips or {}).get(c))
        txt = f"{n}. {label}  ·  {st}".replace("\\", "/").replace(":", "\\:").replace("'", "")
        tf = os.path.join(tmpdir, f"t{n}.txt"); open(tf, "w", encoding="utf-8").write(txt)
        vf = f"drawbox=x=0:y=0:w=iw:h=52:color=black@0.6:t=fill,drawtext=fontfile='{font}':textfile='{tf}':fontsize=30:fontcolor=white:x=16:y=10"
        r = subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", raw, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an", out], capture_output=True, text=True)
        if r.returncode != 0:
            log("라벨 넣기 실패, 라벨 없이: " + r.stderr[-200:]); os.replace(raw, out)
        else:
            try: os.remove(raw)
            except Exception: pass
        parts.append(out)
        if progress: progress(n / max(1, len(items)))
    lst = os.path.join(tmpdir, "list.txt")
    open(lst, "w", encoding="utf-8").write("".join("file '" + p.replace("'", "'\\''") + "'\n" for p in parts))
    r = subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dst], capture_output=True, text=True)
    if r.returncode != 0: raise RuntimeError("미리보기 합치기 실패: " + r.stderr[-300:])
    return dst


def _tc(frame, fps):
    sec = frame / fps; m = int(sec // 60); s_ = sec - m * 60; fr = int(round((s_ - int(s_)) * fps))
    return f"{m:02d}분 {int(s_):02d}초 {fr:02d}프레임"


def make_clips(src, kind, out_dir, cuts, styles, what, fps=30.0, dips=None, progress=None, cancel=None, start_no=1, keep_guide=False):
    """접합부마다 전환 구간만 짧은 클립으로. 파일 이름과 '넣는 법.txt'에 시작 시각(분·초·프레임)을 적어 줌"""
    os.makedirs(out_dir, exist_ok=True); lines = ["전환 클립 넣는 법", "=" * 40,
        "CapCut에서 편집본 영상 트랙 '위'에 새 트랙을 만들고, 각 클립을 아래 시각에 시작하도록 올리세요.",
        "(재생 막대를 그 시각으로 옮긴 뒤 클립을 끌어다 놓으면 딱 맞아요. 1~2프레임 차이는 티 안 남)",
        "자막·도장 트랙은 그대로 둬도 돼요 — 클립이 영상만 덮어요.", ""]
    for n, (c, st) in enumerate(zip(cuts, styles), start_no):
        if cancel and cancel(): raise Cancelled()
        if kind == "dips" and dips and c in dips: s_, e_ = dips[c]; lo, hi = s_, e_ + 1
        else: h = _half(st, fps); lo, hi = max(0, c - h), c + h
        label = (what.get(c, "") or f"자리 {n}").replace("  ", " ").replace(" 사이", "").replace("핸드 ", "핸드").replace(" → ", "→").replace("→", "→")
        safe = "".join(ch for ch in label if ch not in '\\/:*?"<>|')
        name = f"{n:02d}_{safe}_{st}_시작 {_tc(lo, fps)}.mp4"; dst = os.path.join(out_dir, name)
        if kind == "dips" and dips and c in dips: replace_dips(src, dst, [dips[c]], [st], frame_range=(lo, hi), cancel=cancel)
        else: apply_transitions(src, dst, [c], [st], frame_range=(lo, hi), cancel=cancel)
        lines.append(f"{n:02d}. {label}  ·  {st}  →  시작 {_tc(lo, fps)}  (길이 {(hi - lo) / fps:.2f}초)   파일: {name}")
        if progress: progress((n - start_no + 1) / max(1, len(cuts)))
    if not keep_guide: open(os.path.join(out_dir, "넣는 법.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return out_dir


# ---------------- 설정 기억 ----------------
_TS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trans_settings.json")
def load_ts():
    try: return json.load(open(_TS, encoding="utf-8"))
    except Exception: return {}
def save_ts(d):
    try: json.dump(d, open(_TS, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception as ex: log(ex)


# ---------------- 화면 ----------------
def latest_clip_dir():
    """가장 최근 포커 에디터 프로젝트의 영상 폴더"""
    try:
        import pe_core as C
        root = C.load_settings().get("projects_root") or C.DEFAULTS["projects_root"]
    except Exception:
        root = os.path.join(os.path.expanduser("~"), "Desktop", "포커프로젝트")
    best = None
    try:
        for d in os.listdir(root):
            v = os.path.join(root, d, "영상")
            if os.path.isdir(v) and clip_list(v):
                t = os.path.getmtime(v)
                if best is None or t > best[0]: best = (t, v)
    except Exception: pass
    return best[1] if best else ""


def clip_list(folder):
    import re
    try: return sorted(os.path.join(folder, f) for f in os.listdir(folder) if re.match(r"^\d{2}_.*\.mp4$", f) and "_전환" not in f)
    except Exception: return []


def _open_path(p):
    try:
        if os.name == "nt": os.startfile(p)
        elif sys.platform == "darwin": subprocess.Popen(["open", p])
        else: subprocess.Popen(["xdg-open", p])
    except Exception as ex: log(ex)


class TransApp:
    """전환 넣기 — 간단 버전.
    ① 영상 열기(자동으로 접합부 찾음) → 가운데 화면에서 자리마다 전환 버튼 눌러 보고(바로 재생) → ✔ 확정 → 다음 → 뽑기"""
    def __init__(self, root, threaded=True):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        self.tk, self.ttk, self.fd, self.mb = tk, ttk, filedialog, messagebox
        self.root = root; self.threaded = threaded
        self.q = queue.Queue(); self._closing = False; self._pump_id = root.after(50, self._pump)
        try: root.protocol("WM_DELETE_WINDOW", self._on_close)
        except Exception: pass
        root.title("포커 에디터 · 전환 + 도장"); root.geometry("1120x940"); root.minsize(1000, 820); root.configure(bg="#1b2130")
        ts = load_ts()
        self.st = dict(path=None, cuts=[], fps=30.0, checks={}, kind=None, dips={}, what={}, style={}, busy=False, ok={}, total=0, thumbs={}, out=None, cancel=False, hands=[], res={}, jingle={}, clear={}, nudge={})
        self.cur = None; self.pv = dict(cache={}, frames=None, i=0, job=None, key=None)
        self.hand_i = 0; self.playing = False; self._scrub_frame = None; self.place_mode = None
        self.dir_var = tk.StringVar(value=ts.get("clip_dir") if ts.get("clip_dir") and os.path.isdir(ts.get("clip_dir")) else latest_clip_dir())
        style = ttk.Style()
        try: style.theme_use("clam")
        except Exception: pass
        style.configure("Big.TButton", font=("", 11, "bold"), padding=(10, 8)); style.configure("Sel.TButton", font=("", 11, "bold"), padding=(10, 8), foreground="#ffffff", background="#2f6fd6")
        style.map("Sel.TButton", background=[("active", "#2f6fd6")])
        style.configure("Ok.TButton", font=("", 12, "bold"), padding=(16, 9)); style.configure("Dark.TFrame", background="#1b2130"); style.configure("Dark.TLabel", background="#1b2130", foreground="#dfe6f3")
        style.configure("Dim.TLabel", background="#1b2130", foreground="#8893a8"); style.configure("TNotebook.Tab", font=("", 11, "bold"), padding=(18, 8))
        # ── 위: 영상 열기 ──
        top = ttk.Frame(root, style="Dark.TFrame", padding=(12, 10, 12, 4)); top.pack(fill="x")
        self.btn_open = ttk.Button(top, text="영상 열기", style="Big.TButton", command=self.open_file); self.btn_open.pack(side="left")
        self.path_var = tk.StringVar(value="CapCut에서 컷 편집한 영상을 열면 핸드와 결과 화면을 자동으로 찾아요")
        ttk.Label(top, textvariable=self.path_var, style="Dark.TLabel", font=("", 11)).pack(side="left", padx=12)
        self.btn_stop = ttk.Button(top, text="■ 중지", command=self.stop); self.btn_stop.pack(side="right"); self.btn_stop.pack_forget()
        ttk.Button(top, text="클립 폴더", command=self.pick_dir).pack(side="right", padx=4)
        # ── 가운데: 화면 ──
        self.title_var = tk.StringVar(value="")
        ttk.Label(root, textvariable=self.title_var, style="Dark.TLabel", font=("", 13, "bold")).pack(anchor="w", padx=14, pady=(4, 2))
        self._blank = tk.PhotoImage(width=960, height=444)                      # 픽셀 크기 고정용 빈 그림
        self.screen = tk.Label(root, bg="#000", image=self._blank, width=960, height=444); self.screen.image = None; self.screen.pack(padx=14)
        self.screen.bind("<Button-1>", self._screen_click)
        self.hint_var = tk.StringVar(value=""); ttk.Label(root, textvariable=self.hint_var, style="Dim.TLabel").pack(anchor="w", padx=14)
        # ── 아래: 탭 ──
        # 맨 아래 상태줄(진행 막대 + 안내 글)은 탭보다 먼저 자리 잡아야 탭 내용이 길어져도(핸드 많을 때) 창 밖으로 안 밀림
        self.msg = tk.StringVar(value="영상 열기부터"); ttk.Label(root, textvariable=self.msg, style="Dark.TLabel", padding=(12, 4)).pack(side="bottom", anchor="w", fill="x")
        self.prog = ttk.Progressbar(root, maximum=1.0); self.prog.pack(side="bottom", fill="x", padx=12)
        self.nb = ttk.Notebook(root); self.nb.pack(fill="both", expand=True, padx=12, pady=(6, 6))
        self.tab_stamp = ttk.Frame(self.nb, style="Dark.TFrame", padding=10); self.tab_trans = ttk.Frame(self.nb, style="Dark.TFrame", padding=10); self.tab_final = ttk.Frame(self.nb, style="Dark.TFrame", padding=10)
        self.nb.add(self.tab_stamp, text=" ① 도장 확인 "); self.nb.add(self.tab_trans, text=" ② 전환 "); self.nb.add(self.tab_final, text=" ③ 뽑기 ")
        self.TAB_STAMP, self.TAB_TRANS, self.TAB_FINAL = 0, 1, 2
        self.nb.bind("<<NotebookTabChanged>>", self._tab_changed)
        # ① 도장 (기본값 확정 — 확인만 하면 됨)
        r = ttk.Frame(self.tab_stamp, style="Dark.TFrame"); r.pack(fill="x")
        ttk.Button(r, text="◀ 이전 핸드", command=lambda: self.goto_hand(-1)).pack(side="left"); self.hand_lbl = tk.StringVar(value="핸드 — / —"); ttk.Label(r, textvariable=self.hand_lbl, style="Dark.TLabel", font=("", 12, "bold")).pack(side="left", padx=10)
        ttk.Button(r, text="다음 핸드 ▶", command=lambda: self.goto_hand(+1)).pack(side="left")
        ttk.Button(r, text="▶ 이 핸드 도장 재생해보기", style="Big.TButton", command=self.preview_stamp).pack(side="left", padx=(20, 4))
        ttk.Button(r, text="소리 파일 열기", command=lambda: self.st.get("last_pv") and _open_path(self.st["last_pv"])).pack(side="left")
        self.hand_strip = tk.Frame(self.tab_stamp, bg="#1b2130"); self.hand_strip.pack(fill="x", pady=(8, 0))       # 핸드 한눈에: 초록=효과음에 맞춤, 주황=대체 기준(확인 필요), 회색=도장 없음
        self.stamp_info = tk.StringVar(value=""); ttk.Label(self.tab_stamp, textvariable=self.stamp_info, style="Dim.TLabel").pack(anchor="w", pady=(6, 0))
        r2 = ttk.Frame(self.tab_stamp, style="Dark.TFrame"); r2.pack(fill="x", pady=(6, 0))
        ttk.Label(r2, text="이 핸드만 시점 조정:", style="Dark.TLabel").pack(side="left")
        ttk.Button(r2, text="◀ 0.3초 빨리", command=lambda: self.nudge_stamp(-0.3)).pack(side="left", padx=3); ttk.Button(r2, text="0.3초 늦게 ▶", command=lambda: self.nudge_stamp(+0.3)).pack(side="left", padx=3)
        ttk.Button(r2, text="조정 지우기", command=self.clear_nudge).pack(side="left", padx=3)
        ttk.Label(r2, text="     자리:", style="Dark.TLabel").pack(side="left")
        ttk.Button(r2, text="도장 자리 클릭으로", command=lambda: self._begin_place("stamp")).pack(side="left", padx=3); ttk.Button(r2, text="현재 금액 자리 클릭으로", command=lambda: self._begin_place("banner")).pack(side="left", padx=3)
        ttk.Button(r2, text="기본값으로", command=self.reset_places).pack(side="left", padx=3)
        ttk.Button(self.tab_stamp, text="✔ 도장 확인 끝 → ② 전환으로", style="Ok.TButton", command=lambda: self.nb.select(self.tab_trans)).pack(anchor="e", pady=(10, 0))
        self.hold_mode = tk.StringVar(value="end"); self.hold_sec = tk.StringVar(value="3.0"); self.st_off = tk.StringVar(value="0.3")
        self.with_stamp = tk.BooleanVar(value=True); self.with_banner = tk.BooleanVar(value=True); self.snd_vol = tk.DoubleVar(value=SOUND_VOL)   # 확정값 22%
        self.tscale = None; self.tscale_lbl = tk.StringVar(); self.btn_play = None
        # ②
        r = ttk.Frame(self.tab_trans, style="Dark.TFrame"); r.pack(fill="x")
        self.trans_hdr = tk.StringVar(value="접합부 — / —"); ttk.Label(r, textvariable=self.trans_hdr, style="Dark.TLabel", font=("", 12, "bold")).pack(side="left")
        self.prog_var = tk.StringVar(value=""); ttk.Label(r, textvariable=self.prog_var, style="Dim.TLabel").pack(side="left", padx=14)
        sb = ttk.Frame(self.tab_trans, style="Dark.TFrame"); sb.pack(fill="x", pady=(8, 4))
        ttk.Label(sb, text="이 자리에 넣을 전환:", style="Dark.TLabel").pack(side="left", padx=(0, 8)); self.sbtn = {}
        for stl in STYLES + [NONE]:
            b_ = ttk.Button(sb, text=stl, style="Big.TButton", command=lambda stl=stl: self.choose(stl)); b_.pack(side="left", padx=3); self.sbtn[stl] = b_
        nav = ttk.Frame(self.tab_trans, style="Dark.TFrame"); nav.pack(fill="x", pady=(4, 2))
        ttk.Button(nav, text="◀ 이전", command=lambda: self.goto(-1)).pack(side="left")
        self.btn_ok = ttk.Button(nav, text="✔ 이 자리 확정하고 다음 ▶", style="Ok.TButton", command=self.confirm_cur); self.btn_ok.pack(side="left", padx=8)
        ttk.Button(nav, text="다음 ▶", command=lambda: self.goto(+1)).pack(side="left")
        ttk.Button(nav, text="전부 기본값(5개 번갈아)", command=lambda: self.set_all("5개 번갈아")).pack(side="right")
        self.tl = tk.Canvas(self.tab_trans, height=64, bg="#111722", highlightthickness=0); self.tl.pack(fill="x", pady=(6, 0))
        self.tl.bind("<Button-1>", self._tl_click); self.tl.bind("<Configure>", lambda e: self.draw_tl())
        # ③
        ff = tk.Frame(self.tab_final, bg="#111722"); ff.pack(fill="x")
        sb_ = ttk.Scrollbar(ff, orient="vertical"); self.final_txt = tk.Text(ff, height=9, bg="#111722", fg="#dfe6f3", relief="flat", font=("", 11), yscrollcommand=sb_.set); sb_.config(command=self.final_txt.yview)
        sb_.pack(side="right", fill="y"); self.final_txt.pack(side="left", fill="x", expand=True)
        fb = ttk.Frame(self.tab_final, style="Dark.TFrame"); fb.pack(fill="x", pady=(8, 0))
        self.btn_run = ttk.Button(fb, text="최종 영상 뽑기 (전환 + 도장 + 쿵 + 현재 금액)", style="Ok.TButton", command=self.run); self.btn_run.pack(side="left")
        self.btn_openout = ttk.Button(fb, text="뽑은 폴더 열기", command=lambda: self.st.get("out") and _open_path(self.st["out"])); self.btn_openout.pack(side="left", padx=8); self.btn_openout.pack_forget()
        fb2 = ttk.Frame(self.tab_final, style="Dark.TFrame"); fb2.pack(fill="x", pady=(8, 0))
        ttk.Label(fb2, text="도장 규칙(확정): 쾅 = 결과 효과음 마지막 띵 0.1초 전 · 컷 0.13초 전에 사라짐 · 현재 금액은 쾅 직후 바뀜 (확인·조정은 ① 탭)", style="Dim.TLabel").pack(side="left")
        self.full_mode = tk.BooleanVar(value=True); self.clips_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(fb, text="접합부 클립으로만 뽑기 (도장 없이)", variable=self.clips_only, command=lambda: self.full_mode.set(not self.clips_only.get())).pack(side="right")
        root.bind("<Left>", lambda e: self.goto(-1) if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        root.bind("<Right>", lambda e: self.goto(+1) if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        root.bind("<Return>", lambda e: self.confirm_cur() if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        root.bind("<space>", lambda e: self.play_cur() if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        for i, stl in enumerate(STYLES, 1): root.bind(str(i), lambda e, stl=stl: self.choose(stl) if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        root.bind("0", lambda e: self.choose(NONE) if (self._tab() == self.TAB_TRANS and not self._typing(e)) else None)
        self.draw_tl()

    def _tab(self):
        try: return self.nb.index(self.nb.select())
        except Exception: return 0
    def _tab_changed(self, ev=None):
        t = self._tab(); self._stop_play()
        if t != self.TAB_STAMP: self.place_mode = None
        if t == self.TAB_FINAL:
            self.title_var.set("③ 뽑기 — 아래 정리를 확인하고 ‘최종 영상 뽑기’" if self.st["hands"] or self.st["cuts"] else "영상을 열면 정리가 여기 나와요")
            self.hint_var.set("뽑힌 영상은 편집본 옆에 ‘_전환.mp4’로 저장돼요 → CapCut 영상 트랙 위 0초에 깔고, 원래 영상 소리는 끄기")
        if t == self.TAB_STAMP and not self.place_mode: self.show_hand()
        elif t == self.TAB_TRANS:
            if self.st["cuts"]: self.select_cut(self.cur if self.cur in self.st["cuts"] else self.st["cuts"][0])
        else: self.render_final()

    # ----- ① 도장 탭: 핸드 보기 / 재생 / 시작·끝 -----
    def goto_hand(self, d):
        if not self.st["hands"]: return
        self.hand_i = max(0, min(len(self.st["hands"]) - 1, self.hand_i + d)); self.show_hand()
    def _cur_hand(self):
        if not self.st["hands"]: return None
        return self.st["hands"][max(0, min(len(self.st["hands"]) - 1, self.hand_i))]
    def show_hand(self):
        h = self._cur_hand()
        if not h: self.title_var.set("영상을 열면 핸드가 여기 나와요"); self.hand_lbl.set("핸드 — / —"); return
        self._stop_play(); self.hand_lbl.set(f"핸드 {h[0]:02d}  ({self.hand_i + 1} / {len(self.st['hands'])})"); self.draw_hand_strip()
        self.title_var.set(f"① 도장 확인 — 핸드 {h[0]:02d}: 쿵 찍히는 순간이에요. 자리·시점이 맞는지 보세요")
        self.show_stamp_moment()
        self.hint_var.set("맞으면 '다음 핸드 ▶' · 시점이 어긋났으면 ◀ ▶ 0.3초씩 · 자리가 어긋났으면 '자리 클릭으로' · '▶ 재생해보기'로 쿵·소리까지 확인")
    def _hand_state(self, h):
        """ok=효과음에 맞춤 / warn=대체 기준 / none=도장 없음"""
        if not self._stamp_ok(h): return "none"
        return "ok" if self._jingle_ok(h) else "warn"
    def draw_hand_strip(self):
        tk = self.tk
        for w in self.hand_strip.winfo_children(): w.destroy()
        hs = self.st["hands"]
        if not hs: return
        col = {"ok": "#2e9a55", "warn": "#d98a1f", "none": "#5a6272"}; PER = 16
        grid = tk.Frame(self.hand_strip, bg="#1b2130"); grid.pack(anchor="w")
        for i, h in enumerate(hs[:96]):
            st_ = self._hand_state(h); cur = (i == self.hand_i)
            b_ = tk.Button(grid, text=f"{h[0]:02d}" + ("" if st_ == "ok" else ("⚠" if st_ == "warn" else "–")), bg=col[st_], fg="#ffffff", activebackground=col[st_], relief="solid" if cur else "flat", bd=3 if cur else 0,
                           font=("", 9, "bold"), width=4, padx=1, pady=1, command=lambda i=i: self.jump_hand(i)); b_.grid(row=i // PER, column=i % PER, padx=1, pady=1)
        n_warn = sum(1 for h in hs if self._hand_state(h) == "warn"); n_ok = sum(1 for h in hs if self._hand_state(h) == "ok")
        line = tk.Frame(self.hand_strip, bg="#1b2130"); line.pack(anchor="w", pady=(3, 0))
        tk.Label(line, text=(f"초록 {n_ok}개 전부 효과음에 맞춰졌어요 ✓" if n_warn == 0 else f"초록 {n_ok}개는 효과음에 맞춤 · 주황 ⚠ {n_warn}개는 효과음을 못 찾아 대체 기준 — 눌러서 확인"), bg="#1b2130", fg="#9fe0b4" if n_warn == 0 else "#f0b765").pack(side="left")
        if n_warn: tk.Button(line, text="다음 ⚠ ▶", command=self.next_warn, bg="#3a4257", fg="#fff", relief="flat", padx=8).pack(side="left", padx=8)
    def jump_hand(self, i):
        if not self.st["hands"]: return
        self.hand_i = max(0, min(len(self.st["hands"]) - 1, i)); self.show_hand()
    def next_warn(self):
        hs = self.st["hands"]; n = len(hs)
        for k in range(1, n + 1):
            j = (self.hand_i + k) % n
            if self._hand_state(hs[j]) == "warn": self.jump_hand(j); return
    def clear_nudge(self):
        h = self._cur_hand()
        if not h: return
        self.st["nudge"].pop(h[0], None); self.save_state(); self.show_hand()
    def jump_result(self):
        if getattr(self, 'tscale', None) is None: return
        h = self._cur_hand()
        if not h: return
        base, _ = self._result_base(h); self._scrub_to(base)
    def _scrub_to(self, f):
        if getattr(self, 'tscale', None) is None: return
        h = self._cur_hand(); lo_, hi_ = h[1], h[2]; f = max(lo_, min(hi_ - 1, int(f)))
        self._tguard = True
        try: self.tscale.set(100 * (f - lo_) / max(1, hi_ - lo_))
        finally: self._tguard = False
        self._tscale_move(None, force=True, frame=f)
    def toggle_play(self):
        if getattr(self, 'tscale', None) is None: return
        if self.playing: self.stop_play_video(); return
        if not self._cur_hand(): return
        self.playing = True; self.btn_play.config(text="⏸ 멈춤"); self._play_tick()
    def stop_play_video(self):
        self.playing = False
        try: self.btn_play.config(text="▶ 재생")
        except Exception: pass
        if getattr(self, "_pafter", None):
            try: self.root.after_cancel(self._pafter)
            except Exception: pass
            self._pafter = None
    def _play_tick(self):
        if getattr(self, 'tscale', None) is None: return
        if not self.playing: return
        h = self._cur_hand(); f = (self._scrub_frame if self._scrub_frame is not None else h[1]) + 2
        if f >= h[2] - 1: self.stop_play_video(); self.msg.set("이 핸드 끝 — 다음 핸드 ▶ 로 넘어가거나 막대로 되돌리세요"); return
        self._scrub_to(f); self._pafter = self.root.after(int(2000 / (self.st["fps"] or 30)), self._play_tick)
    def set_stamp_end_here(self):
        if getattr(self, 'tscale', None) is None: return
        h = self._cur_hand()
        if not h or self._scrub_frame is None: return
        f, _ = self.stamp_frame(h); hit = f + int(0.27 * self.st["fps"]); sec = round((self._scrub_frame - hit) / self.st["fps"], 2)
        if sec < 0.3: self.msg.set("도장이 찍히는 순간보다 0.3초는 뒤여야 해요"); return
        self.hold_mode.set("sec"); self.hold_sec.set(str(sec)); self._hold_changed(); self.show_hand(); self.msg.set(f"도장은 쿵 뒤 {sec}초 동안 있다가 사라져요 (모든 핸드)")
    def set_stamp_end_hand(self):
        self.hold_mode.set("end"); self._hold_changed(); self.show_hand(); self.msg.set("도장은 핸드가 끝날 때(전환 시작)까지 있어요 (모든 핸드)")
    def preview_stamp(self, open_after=True):
        """이 핸드의 도장·쿵·현재 금액을 실제처럼 만들어 가운데 화면에서 재생 (소리는 파일로)"""
        h = self._cur_hand()
        if not h or self.st["busy"]: return None
        if not self._stamp_ok(h): self.msg.set("이 구간엔 도장이 안 들어가요 (금액 없음 또는 같은 핸드가 뒤에 또 나옴)"); return None
        import pe_core as C
        f, _ = self.stamp_frame(h); fps = self.st["fps"]; lo_ = max(h[1], f - int(1.0 * fps)); hi_ = h[2]
        cfg = dict(C.load_settings().get("stamp", {})); cfg["dust"] = C.load_settings().get("stamp_dust", 0.4); cfg["hold_sec"] = self.hold_cfg()
        cfg["sound"] = ensure_sound(); cfg["sound_vol"] = float(self.snd_vol.get())
        banner = dict(segs=self.banner_segs(), cfg=self.banner_cfg()) if self.with_banner.get() else None
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기", f"stamp_pv_{h[0]}.mp4"); os.makedirs(os.path.dirname(out), exist_ok=True)
        cut = next((c for c in self.st["cuts"] if c == h[2]), None); cuts = [cut] if cut else []; styles = [self.st["style"].get(cut, STYLES[0])] if cut else []
        self._busy(True); self.msg.set("도장 미리보기 만드는 중…"); res = {}
        def job():
            try:
                apply_transitions(self.st["path"], out, cuts, styles, frame_range=(lo_, min(hi_ + 10, self.st["total"])), stamps=[(f, h[3], self.stamp_limit(h))], stamp_cfg=cfg, banner=banner, out_w=960, with_audio=True)
                cap = cv2.VideoCapture(out); frames = []
                while True:
                    ok, fr = cap.read()
                    if not ok: break
                    frames.append(fr)
                cap.release(); res["out"] = out
                def done():
                    self._busy(False); self._start_play(frames); self.hint_var.set("▶ 도장 미리보기 재생 중 (반복) — 화면 클릭하면 멈춤. 소리까지 들으려면 ▶ 버튼 옆 '소리 파일 열기'")
                    self.st["last_pv"] = out
                self.ui(done)
            except Cancelled: self.ui(lambda: self._busy(False))
            except Exception as ex: log(ex); self.ui(lambda ex=ex: (self._busy(False), self.mb.showerror("오류", str(ex))))
        self._bg(job); return res

    # ----- ③ 최종 점검 -----
    def render_final(self):
        import pe_brush38 as B
        t = self.final_txt; t.config(state="normal"); t.delete("1.0", "end")
        if not self.st["cuts"] and not self.st["hands"]: t.insert("end", "영상을 열면 여기에 정리가 나와요"); t.config(state="disabled"); return
        hold = load_ts().get("hold_mode", "end"); hs_ = load_ts().get("hold_sec", 3.0)
        hs_all = self.st["hands"]; n_ok = sum(1 for h in hs_all if self._hand_state(h) == "ok"); n_w = sum(1 for h in hs_all if self._hand_state(h) == "warn")
        n_on = sum(1 for c in self.st["cuts"] if self._on(c)); n_cf = sum(1 for c in self.st["cuts"] if self._on(c) and self.st["ok"].get(c))
        t.insert("end", f"요약:  도장 {n_ok + n_w}개 (효과음에 맞춤 {n_ok}" + (f", ⚠ 대체 기준 {n_w}" if n_w else "") + f")  ·  전환 {n_on}곳 (확정 {n_cf})  ·  뽑는 데 약 {max(1, int(round(self.st['total'] / 20 / 60)))}분\n" + ("⚠ 대체 기준 핸드는 ① 탭에서 한 번 확인하세요.\n" if n_w else "") + "\n")
        t.insert("end", f"[도장]  쾅 = 결과 효과음 마지막 띵 0.1초 전 · 컷(핸드 바뀌는 지점) 0.13초 전에 사라짐 · 쿵 소리 22% · 현재 금액은 쾅 뒤 2프레임에 바뀜 (확정값)\n")
        for h in self.st["hands"]:
            if h[3] is None: t.insert("end", f"   핸드 {h[0]:02d}: 금액 없음 → 도장 없음\n"); continue
            f, found = self.stamp_frame(h); hit = f + int(0.27 * self.st["fps"])
            t.insert("end", f"   핸드 {h[0]:02d}: 쾅 {self.fmt(hit)}  {B.amount_text(h[3])}" + ("  ✓ 효과음" if self._jingle_ok(h) else ("  ⚠ 효과음 못 찾음(결과 화면 +1초)" if found else "  ⚠ 핸드 끝 기준")) + (f"  (개별 {self.st['nudge'][h[0]]:+.2f}초)" if self.st["nudge"].get(h[0]) else "") + "\n")
        lobby = [c for c in self.st["cuts"] if "로비" in self.st["what"].get(c, "")]
        if lobby: t.insert("end", f"\n[로비·기타 구간]  핸드가 아닌 구간이 있어요 → 그 구간엔 도장·현재 금액을 넣지 않아요\n")
        t.insert("end", f"\n[전환]  접합부 {len(self.st['cuts'])}곳\n")
        for n, c in enumerate(self.st["cuts"], 1):
            on = self._on(c); t.insert("end", f"   {n}. {self.st['what'].get(c, '')}  {self.fmt(c)} → " + (f"{self.st['style'].get(c, STYLES[0])}" + ("  ✔" if self.st["ok"].get(c) else "  (확정 안 함)") if on else "넣지 않음") + "\n")
        t.insert("end", f"\n[현재 금액]  왼쪽 위 표시 {'켬' if self.with_banner.get() else '끔'}\n"); t.config(state="disabled")

    # ----- 공용 -----
    def _prog_start(self, label):
        self._pt0 = time.time(); self._plabel = label; self._plast = 0.0
    def _prog(self, v):
        """진행 막대 + '무엇을 하는 중 · 몇 % · 약 몇 분 남음' (메인에서만 호출)"""
        try: self.prog.config(value=v)
        except Exception: return
        now = time.time()
        if now - getattr(self, "_plast", 0) < 0.4 and v < 1: return
        self._plast = now; el = now - getattr(self, "_pt0", now); left = (el / v - el) if v > 0.03 else None
        txt = f"{getattr(self, '_plabel', '작업 중')}… {int(v * 100)}%"
        if left is not None and left > 3: txt += (f"  ·  약 {int(left // 60)}분 {int(left % 60)}초 남음" if left >= 60 else f"  ·  약 {int(left)}초 남음")
        self.msg.set(txt)
    def ui(self, f):
        if self.threaded: self.q.put(f)
        else: f()
    def _pump(self):
        try:
            while True: self.q.get_nowait()()
        except queue.Empty: pass
        except Exception as ex: log("화면 갱신 오류: " + str(ex))
        if getattr(self, "_closing", False): return
        try: self._pump_id = self.root.after(50, self._pump)
        except Exception: pass
    def _on_close(self):
        """창 닫기: 뽑는 중이면 물어보고, 타이머·재생을 멈춘 뒤 닫음 (닫을 때 오류 안 뜨게)"""
        if self.st.get("busy"):
            try:
                if not self.mb.askyesno("확인", "지금 작업 중이에요. 멈추고 닫을까요?\n(만들던 영상은 지워져요)"): return
            except Exception: pass
            self.st["cancel"] = True
        self._closing = True
        try: self._stop_play()
        except Exception: pass
        try: self.root.after_cancel(self._pump_id)
        except Exception: pass
        try: self.save_state()
        except Exception: pass
        try: self.root.destroy()
        except Exception: pass
    def _bg(self, job):
        if self.threaded: threading.Thread(target=job, daemon=True).start()
        else: job()
    def _typing(self, ev):
        try: return ev.widget.winfo_class() in ("TEntry", "Entry", "TCombobox", "Text")
        except Exception: return False
    def fmt(self, k):
        sec = k / (self.st["fps"] or 30); m, s_ = divmod(sec, 60); return f"{int(m)}:{s_:05.2f}"
    def _busy(self, on, stoppable=True):
        self.st["busy"] = on
        if on: self.st["cancel"] = False
        for b in (self.btn_open, self.btn_run, self.btn_ok): b.config(state="disabled" if on else "normal")
        if on and stoppable: self.btn_stop.pack(side="right")
        else: self.btn_stop.pack_forget()
    def stop(self):
        if self.st["busy"]: self.st["cancel"] = True; self.msg.set("멈추는 중…")
    def _cancelled(self): return bool(self.st.get("cancel"))
    def _on(self, c): return self.st["checks"].get(c, True) and self.st["style"].get(c, STYLES[0]) != NONE
    def plan(self):
        sel = [c for c in self.st["cuts"] if self._on(c)]; return sel, [self.st["style"].get(c, STYLES[0]) for c in sel]

    # ----- ① 열기 → 자동 찾기 -----
    def open_file(self, path=None):
        if self.st["busy"]: return
        p = path or self.fd.askopenfilename(title="CapCut에서 편집한 영상", filetypes=[("영상", "*.mp4 *.mov *.mkv"), ("모두", "*.*")])
        if not p: return
        if not os.path.exists(p): self.mb.showerror("오류", "파일이 없어요: " + p); return
        self.st.update(path=p, cuts=[], checks={}, style={}, what={}, ok={}, thumbs={}, out=None); self.pv["cache"].clear(); self._stop_play()
        self.cur = None; self.path_var.set(os.path.basename(p)); self.root.title("포커 에디터 · 전환 + 도장 — " + os.path.basename(p)); self.btn_openout.pack_forget(); self.draw_tl()
        cleanup_stale(p); self.find()

    def pick_dir(self, path=None):
        d = path or self.fd.askdirectory(title="포커 에디터가 뽑은 핸드 클립 폴더 (01_….mp4 들어 있는 곳)")
        if d:
            self.dir_var.set(d); save_ts(dict(load_ts(), clip_dir=d))
            if self.st["path"] and not self.st["busy"]: self.find()

    def find(self):
        if not self.st["path"] or self.st["busy"]: return
        clip_dir = self.dir_var.get(); clips = clip_list(clip_dir)
        save_ts(dict(load_ts(), clip_dir=clip_dir))
        self.msg.set(f"핸드가 바뀌는 자리를 찾는 중… (핸드 클립 {len(clips)}개와 맞춰보는 중)" if clips else "핸드 클립 폴더가 비어서 CapCut '암전' 표시를 찾는 중…"); self._busy(True, stoppable=False)
        self.title_var.set("접합부 찾는 중…"); self.hint_var.set(""); self._blit_text("finding hands... please wait"); self._prog_start("핸드가 바뀌는 자리를 찾는 중")
        def job():
            try:
                pr = lambda v: self.ui(lambda v=v: self._prog(v))
                if clips:
                    b, fps = find_hand_boundaries(self.st["path"], clips, progress=pr); runs = getattr(find_hand_boundaries, "last_runs", [])
                    names = [os.path.basename(c).split("_")[0] for c in clips]
                    nm = lambda a: (f"핸드 {names[a]}" if a >= 0 else "로비·기타")
                    what = {k: f"{nm(a)} → {nm(c_)}" for k, a, c_ in b}; cuts = [k for k, a, c_ in b]; kind = "clips"; dips = {}
                else:
                    dl, fps = detect_dips(self.st["path"], progress=pr)
                    dips = {s_: (s_, e_) for s_, e_ in dl}; cuts = [s_ for s_, e_ in dl]; what = {k: f"암전 자리 {i + 1}" for i, k in enumerate(cuts)}; kind = "dips"
                try: total = int(probe(self.st["path"])[3] * fps)
                except Exception: total = (cuts[-1] + int(fps * 10)) if cuts else 0
                # 핸드 구간 (도장용): [(핸드번호, 시작프레임, 끝프레임, 금액)]
                hands = []; res = {}; jingle = {}; clear = {}; progress_ok = True
                if clips:
                    runs_ = runs or ([(0, 0, total)] if not b else [])
                    for lab_, lo_, hi_ in runs_:
                        if lab_ < 0: continue                                   # 로비·기타 구간: 도장도 현재 금액도 없음
                        try: n_ = int(names[lab_])
                        except Exception: n_ = lab_ + 1
                        hands.append((n_, lo_, min(hi_, total), clip_amount(clips[lab_]), clip_bank(clips[lab_])))
                    refs = result_refs(clip_dir)
                    if refs:
                        self.ui(lambda: setattr(self, "_plabel", "결과 화면을 찾는 중"))
                        refs2 = {h[1]: refs[h[0]] for h in hands if h[0] in refs}          # 구간 시작 프레임을 키로 (같은 핸드가 두 번 나와도 구분)
                        res = locate_results(self.st["path"], [(h[1], h[1], h[2]) for h in hands], refs2, progress=pr)
                        # 같은 핸드가 여러 구간에 있으면 가장 잘 맞는 구간 하나만 결과로 인정
                        best = {}
                        for h in hands:
                            r_ = res.get(h[1])
                            if r_ and (h[0] not in best or r_[1] > res[best[h[0]]][1]): best[h[0]] = h[1]
                        res = {lo_: v for lo_, v in res.items() if any(best.get(h[0]) == lo_ for h in hands if h[1] == lo_) and v[1] > 0.85}
                    # 결과 효과음(띵띠리리띵) 찾기 → 쾅 시점의 기준
                    self.ui(lambda: setattr(self, "_plabel", "결과 효과음(띵띠리리띵)을 찾는 중"))
                    jingle = {}
                    for idx_, h in enumerate(hands):
                        if h[3] is None: continue
                        r_ = res.get(h[1]); lo_s, hi_s = h[1] / fps, h[2] / fps
                        # 결과 화면(R) 위치는 참고만: 효과음은 항상 핸드 구간 전체에서 찾는다 (R 위치가 틀려도 영향 없게)
                        sc, last = find_jingle(self.st["path"], lo_s, hi_s)
                        if last is not None and sc >= 0.6 and lo_s <= last <= hi_s:
                            jingle[h[1]] = (last, sc)
                            if r_ and abs(r_[0] / fps - last) > 6.0: res.pop(h[1], None)     # 결과 화면 위치가 효과음과 6초 넘게 어긋나면 잘못 찾은 것 → 버림
                            cf = find_table_clear(self.st["path"], int(round((last - HIT_BEFORE_LAST) * fps)), h[2], fps)   # 도장이 사라질 자리: 판이 깨끗해지는 순간
                            if cf is not None: clear[h[1]] = cf
                            log(f"[도장] 핸드{h[0]:02d} 판 정리 {('%.2fs' % (cf / fps)) if cf is not None else '컷 전에 없음 → 컷 기준'}")
                        log(f"[도장] 핸드{h[0]:02d} 구간 {lo_s:.2f}~{hi_s:.2f}s | 결과화면 {('%.2fs(점수 %.2f)' % (r_[0] / fps, r_[1])) if r_ else '없음'} | 효과음 {('마지막띵 %.2fs 점수 %.2f' % (last, sc)) if last is not None else '없음'} → {'효과음 기준' if h[1] in jingle else '대체 기준'}")
                        if progress_ok: pr(0.9 + 0.1 * (idx_ + 1) / max(1, len(hands)))
                pre = {}
                try:
                    want = []
                    for h in hands:
                        if h[3] is None: continue
                        j_ = jingle.get(h[1]); r__ = res.get(h[1])
                        if j_: want.append(int(round((j_[0] - HIT_BEFORE_LAST) * fps)))
                        else:
                            base_ = r__[0] if (r__ and r__[1] > 0.6) else h[2] - int(3.0 * fps)
                            st_ = max(h[1], min(h[2] - int(fps * 0.8), int(round(base_ + FALLBACK_AFTER_RESULT * fps)))); want.append(st_ + int(0.27 * fps))
                    if want:
                        self.ui(lambda: setattr(self, "_plabel", "도장 확인 화면 준비 중"))
                        for f_, im_ in _grab_frames(self.st["path"], want).items(): pre[f_] = cv2.resize(im_, (960, int(960 * im_.shape[0] / im_.shape[1])), interpolation=cv2.INTER_AREA)
                except Exception as ex: log("미리 읽기 실패: " + str(ex))
                def done():
                    self.__dict__["_fcache"] = {(self.st["path"], f_): im_ for f_, im_ in pre.items()}
                    self.st.update(cuts=cuts, fps=fps, what=what, kind=kind, dips=dips, checks={}, ok={}, thumbs={}, total=total, hands=hands, res=res, jingle=jingle, clear=clear, nudge={})
                    self.st["style"] = dict(zip(cuts, pick_styles("5개 번갈아", len(cuts))))
                    note = self.load_state() or ""
                    self._busy(False); self.prog.config(value=0)
                    if not cuts and not hands:
                        self.title_var.set("핸드를 못 찾았어요"); self.hint_var.set("위 '클립 폴더'로 이 영상을 만든 포커 에디터 프로젝트의 영상 폴더를 골라주세요")
                        self.msg.set("못 찾았어요 — 핸드 클립 폴더가 맞는지 확인"); self.draw_tl(); return
                    self.msg.set(f"핸드 {len(hands)}개 · 접합부 {len(cuts)}곳 찾음 — ① 도장 확인 → ② 전환 → ③ 뽑기" + ("  (접합부가 없으면 ②는 건너뛰어도 돼요)" if not cuts else "") + (f"   |   {note}" if note else ""))
                    self.hand_i = 0; self.cur = cuts[0] if cuts else None; self.save_state(); self.nb.select(self.tab_stamp); self.show_hand()
                self.ui(done)
            except Exception as ex:
                log(ex); self.ui(lambda ex=ex: (self._busy(False), self.title_var.set(""), self.mb.showerror("오류", str(ex))))
        self._bg(job)

    # ----- 자리 이동 / 표시 -----
    def select_cut(self, c):
        self._stop_play(); self.cur = c; self.draw_tl(); self._update_detail()
        if self._tab() != self.TAB_TRANS: return                        # 전환 탭에서만 재생
        if self._on(c): self.play_cur()                     # 자리에 가면 지금 정해진 전환을 바로 보여줌
        else: self._show_pair()
    def goto(self, d):
        cuts = self.st["cuts"]
        if not cuts: return
        i = cuts.index(self.cur) if self.cur in cuts else -1
        self.select_cut(cuts[max(0, min(len(cuts) - 1, i + d))])
    def _update_detail(self):
        c = self.cur
        if c is None or c not in self.st["cuts"]: self.title_var.set(""); self.prog_var.set(""); return
        n = self.st["cuts"].index(c) + 1; stl = self.st["style"].get(c, STYLES[0]); on = self._on(c)
        self.title_var.set(f"접합부 {n} / {len(self.st['cuts'])}   {self.st['what'].get(c, '')}   ({self.fmt(c)})" + ("   ✔ 확정" if self.st["ok"].get(c) else ""))
        self.trans_hdr.set(f"접합부 {n} / {len(self.st['cuts'])} — {self.st['what'].get(c, '')}")
        for k, b in self.sbtn.items(): b.configure(style="Sel.TButton" if (k == stl and on) or (k == NONE and not on) else "Big.TButton")
        done = sum(1 for k in self.st["cuts"] if self.st["ok"].get(k)); need = sum(1 for k in self.st["cuts"] if self._on(k))
        self.prog_var.set(f"확정 {done} / {need}" + ("   — 전부 확정! ② 뽑기 눌러요" if need and done >= need else ""))
        self.btn_ok.config(text="확정 풀기" if self.st["ok"].get(c) else "✔ 이 자리 확정하고 다음 ▶")
    def _show_pair(self):
        """전환 안 넣는 자리: 앞 장 | 뒤 장 나란히"""
        c = self.cur
        a = self._frame(c - 1); b = self._frame(c)
        if a is None or b is None: return
        h = 444; w = int(a.shape[1] * (h / a.shape[0]))
        a = cv2.resize(a, (w, h)); b = cv2.resize(b, (w, h)); gap = np.full((h, 12, 3), 30, np.uint8)
        im = np.hstack([a, gap, b]); im = cv2.resize(im, (960, int(960 * im.shape[0] / im.shape[1])))
        self._blit(im); self.hint_var.set("이 자리는 전환 없이 그냥 넘어가요 (왼쪽: 앞 핸드 마지막 장, 오른쪽: 뒤 핸드 첫 장)")
    def _frame(self, k):
        if k in self.st["thumbs"]: return self.st["thumbs"][k]
        fr = _grab_frames(self.st["path"], [k]).get(k)
        if fr is not None: self.st["thumbs"][k] = fr
        return fr
    def _blit(self, bgr):
        if bgr is None: return
        if bgr.shape[1] != 960: bgr = cv2.resize(bgr, (960, int(960 * bgr.shape[0] / bgr.shape[1])))
        ok, buf = cv2.imencode(".ppm", bgr)
        img = self.tk.PhotoImage(data=buf.tobytes()); self.screen.configure(image=img, width=img.width(), height=img.height()); self.screen.image = img
    def _blit_text(self, text):
        """그림 대신 안내 글자를 화면에 (실패했을 때 깜깜한 화면만 남지 않게)"""
        im = np.full((444, 960, 3), 20, np.uint8); y = 200
        for line in text.split("\n"):
            cv2.putText(im, line.encode("ascii", "ignore").decode() or "...", (30, y), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (220, 220, 220), 2); y += 40
        self._blit(im)

    # ----- 전환 고르기 → 바로 재생 -----
    def choose(self, stl):
        c = self.cur
        if c is None: self.msg.set("먼저 ① 영상 열기"); return
        self.st["style"][c] = stl; self.st["checks"][c] = (stl != NONE); self.st["ok"].pop(c, None)
        self.draw_tl(); self._update_detail(); self.save_state()
        if stl == NONE: self._stop_play(); self._show_pair()
        else: self.play_cur()
    def play_cur(self):
        """지금 자리의 전환을 화면 가운데에서 바로 재생 (처음 한 번만 만들고 그다음은 바로) — 전환 탭에서만"""
        c = self.cur
        if self._tab() != self.TAB_TRANS or c is None or not self._on(c): return
        stl = self.st["style"][c]; key = (c, stl)
        if key in self.pv["cache"]: self._start_play(self.pv["cache"][key]); return
        if self.pv["job"] == key: return
        self.pv["job"] = key; self.hint_var.set(f"'{stl}' 만드는 중… 잠깐만요"); self._stop_play()
        tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기", f"pv_{c}_{abs(hash(stl)) % 10 ** 6}.mp4"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
        def job():
            try:
                make_preview(self.st["path"], self.st["kind"], c, stl, tmp, fps=self.st["fps"], dip=self.st["dips"].get(c), out_w=960)
                cap = cv2.VideoCapture(tmp); frames = []
                while True:
                    ok, fr = cap.read()
                    if not ok: break
                    frames.append(cv2.resize(fr, (960, int(960 * fr.shape[0] / fr.shape[1]))))
                cap.release()
                def done():
                    self.pv["cache"][key] = frames; self.pv["job"] = None
                    if self.cur == c and self.st["style"].get(c) == stl: self._start_play(frames)
                self.ui(done)
            except Exception as ex:
                log(ex); self.ui(lambda ex=ex: (self.pv.__setitem__("job", None), self.hint_var.set("미리보기 실패: " + str(ex))))
        self._bg(job)
    def _start_play(self, frames):
        self._stop_play(); self.pv["frames"] = frames; self.pv["i"] = 0
        self.hint_var.set("▶ 재생 중 (반복) — 화면 클릭하거나 Space로 다시 재생 · 숫자키 1~5로 전환 바꾸기 · Enter로 확정")
        self._tick()
    def _tick(self):
        fr = self.pv.get("frames")
        if not fr: return
        self._blit(fr[self.pv["i"]]); self.pv["i"] = (self.pv["i"] + 1) % len(fr)
        pause = 700 if self.pv["i"] == 0 else int(1000 / (self.st["fps"] or 30))      # 한 바퀴 돌면 잠깐 멈췄다 다시
        self.pv["after"] = self.root.after(pause, self._tick)
    def _stop_play(self):
        self.pv["frames"] = None
        if self.pv.get("after"):
            try: self.root.after_cancel(self.pv["after"])
            except Exception: pass
            self.pv["after"] = None

    # ----- 도장 자리 -----
    def _hand_of(self, c):
        """접합부 c 바로 앞 핸드 (hands 항목)"""
        for h in self.st["hands"]:
            if h[2] == c: return h
        return None
    def stamp_frame(self, h):
        """핸드 h의 도장 시작 프레임. 결과 화면을 찾았으면 그 자리, 아니면 핸드 끝 3초 전"""
        n_, lo_, hi_, won = h[0], h[1], h[2], h[3]; fps = self.st["fps"]
        try: off = float(self.st_off.get())
        except ValueError: off = 0.3
        j = self.st.get("jingle", {}).get(lo_)
        if j:                                                   # 확정 규칙: 쾅 = 마지막 띵 0.1초 전 → 도장은 그보다 0.27초 전에 떨어지기 시작
            hit = j[0] - HIT_BEFORE_LAST; f = int(round(hit * fps)) - int(0.27 * fps) + int(round(self.st["nudge"].get(n_, 0.0) * fps)); found = True
        else:
            base, found = self._result_base(h); f = int(round(base + (FALLBACK_AFTER_RESULT + self.st["nudge"].get(n_, 0.0)) * fps))
        return max(lo_, min(hi_ - int(fps * 0.8), f)), found
    def _jingle_ok(self, h): return bool(self.st.get("jingle", {}).get(h[1]))
    def _result_base(self, h):
        """결과 화면 프레임(찾았으면) 또는 핸드 끝 3초 전"""
        n_, lo_, hi_ = h[0], h[1], h[2]; fps = self.st["fps"]; r = self.st["res"].get(lo_)
        return (r[0] if (r and r[1] > 0.6) else hi_ - int(3.0 * fps)), bool(r and r[1] > 0.6)
    def _stamp_ok(self, h):
        """이 구간에 도장을 찍을지: 금액이 있고, (결과 화면을 찾았거나) 같은 핸드의 마지막 구간일 때"""
        if h[3] is None: return False
        r = self.st["res"].get(h[1])
        if r and r[1] > 0.6: return True
        same = [x for x in self.st["hands"] if x[0] == h[0]]
        return h is same[-1]
    def banner_segs(self):
        import pe_brush38 as B
        segs = []
        for h in self.st["hands"]:
            b0, b1 = h[4] if len(h) > 4 else (None, None)
            segs.append((h[1], h[2], B.amount_text(b0) if b0 is not None else "", B.amount_text(b1) if b1 is not None else ""))
        return segs
    # ----- 화면 클릭으로 자리 잡기 / 시점 슬라이더 -----
    def _begin_place(self, what):
        if not self.st["hands"]: self.msg.set("먼저 영상 열기"); return
        self._stop_play()
        if self._tab() != self.TAB_STAMP: self.nb.select(self.tab_stamp); self.root.update_idletasks()
        self.place_mode = what                       # 탭 바꾼 뒤에 켜야 함 (탭 바뀌면 자리잡기 모드가 꺼지니까)
        if self._cur_hand() is None or self._cur_hand()[3] is None: self.hand_i = next((i for i, h in enumerate(self.st["hands"]) if h[3] is not None), 0)
        self.show_stamp_moment()
        self.hint_var.set("화면에서 원하는 자리를 클릭하세요 — " + ("도장 가운데가 그 자리에 옵니다" if what == "stamp" else "'현재' 글자 왼쪽 위 모서리가 그 자리에 옵니다"))
    def _screen_click(self, ev):
        if not self.place_mode:
            if self._tab() == self.TAB_TRANS: self.play_cur()
            elif self._tab() == self.TAB_STAMP:
                if self.pv.get("frames"): self.show_hand()
            return
        img = self.screen.image
        if img is None: return
        fx, fy = ev.x / max(1, img.width()), ev.y / max(1, img.height())
        if self.place_mode == "stamp":
            import pe_core as C
            s_ = C.load_settings(); s_["stamp"]["pos_x"] = round(min(0.98, max(0.02, fx)), 4); s_["stamp"]["pos_y"] = round(min(0.98, max(0.02, fy)), 4); C.save_settings(s_)
        else:
            ts = load_ts(); ts["bn_x"] = round(min(0.95, max(0.0, fx)), 4); ts["bn_y"] = round(min(0.95, max(0.0, fy)), 4); save_ts(ts)
        self.place_mode = None; self.show_hand(); self.msg.set("자리 잡았어요 (다음에도 이 자리)")
    def _tscale_move(self, v, force=False, frame=None):
        if getattr(self, 'tscale', None) is None: return
        if getattr(self, "_tguard", False) and not force: return
        h = self._cur_hand()
        if not h: return
        lo_, hi_ = h[1], h[2]; f = frame if frame is not None else int(lo_ + (hi_ - lo_) * float(v) / 100); self._scrub_frame = f
        sf, _ = self.stamp_frame(h); mark = "  ◀ 여기서 쿵" if abs(f - sf - int(0.27 * self.st["fps"])) <= 1 else ""
        self.tscale_lbl.set(self.fmt(f) + mark); fr = _grab_frames(self.st["path"], [f]).get(f)
        if fr is not None: self._stop_play(); self._blit(cv2.resize(fr, (960, int(960 * fr.shape[0] / fr.shape[1]))))
    def set_stamp_here(self):
        if getattr(self, 'tscale', None) is None: return
        h = self._cur_hand()
        if not h or self._scrub_frame is None: self.msg.set("먼저 위 막대로 시점을 맞추세요"); return
        base, _ = self._result_base(h); fps = self.st["fps"]
        try: off = float(self.st_off.get())
        except ValueError: off = 0.3
        self.st["nudge"][h[0]] = round((self._scrub_frame - base) / fps - off, 3); self.save_state(); self.show_stamp_moment()
        self.msg.set(f"핸드 {h[0]:02d} 도장 시점을 {self.fmt(self.stamp_frame(h)[0])}로 잡았어요" + ("" if self.stamp_frame(h)[0] == self._scrub_frame else " (핸드 끝에 너무 가까워서 조금 앞당겼어요)"))
    def set_stamp_here_all(self):
        if getattr(self, 'tscale', None) is None: return
        """지금 막대 위치 = 이 핸드의 결과 화면에서 몇 초 뒤인지 재서, 그 간격을 전체 기본값으로 (핸드별 개별 조정은 지움)"""
        h = self._cur_hand()
        if not h or self._scrub_frame is None: self.msg.set("먼저 위 막대로 시점을 맞추세요"); return
        base, found = self._result_base(h); off = round((self._scrub_frame - base) / self.st["fps"], 2)
        if off < 0: self.msg.set("결과 화면보다 앞이에요 — 결과가 뜬 뒤 지점으로 맞춰주세요"); return
        self.st_off.set(str(off)); self.st["nudge"] = {}; save_ts(dict(load_ts(), stamp_off=off)); self.save_state(); self.show_hand(); self._scrub_to(self._scrub_frame)
        self.msg.set(f"모든 핸드: 결과 화면 뜨고 {off}초 뒤에 쿵 (핸드별 조정은 초기화)" + ("" if found else "  ⚠ 이 핸드는 결과 화면을 못 찾아 핸드 끝 3초 전 기준"))
    def _sync_tscale(self):
        if getattr(self, 'tscale', None) is None: return
        h = self._cur_hand()
        if not h: return
        f, _ = self.stamp_frame(h); lo_, hi_ = h[1], h[2]
        self._tguard = True
        try: self.tscale.set(100 * (f - lo_) / max(1, hi_ - lo_))
        except Exception: pass
        finally: self._tguard = False
        self.tscale_lbl.set(self.fmt(f)); self._scrub_frame = f

    def _vol_changed(self):
        v = round(float(self.snd_vol.get()), 2); self.snd_lbl.set(f"{int(v * 100)}%"); save_ts(dict(load_ts(), sound_vol=v))
    def _hold_changed(self):
        try: sec = max(0.3, float(self.hold_sec.get()))
        except ValueError: sec = 3.0
        save_ts(dict(load_ts(), hold_mode=self.hold_mode.get(), hold_sec=sec))
    def hold_cfg(self):
        self._hold_changed(); ts = load_ts()
        return None if ts.get("hold_mode", "end") == "end" else float(ts.get("hold_sec", 3.0))
    def play_sound(self):
        """효과음을 지금 크기로 들어보기 (ffplay 있으면 그걸로, 없으면 기본 플레이어)"""
        snd = load_ts().get("sound") or DEFAULT_SOUND; v = float(self.snd_vol.get())
        try:
            tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기", "sound_test.mp3"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", snd, "-filter:a", f"volume={v}", tmp], check=True)
            try: subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", tmp])
            except FileNotFoundError: _open_path(tmp)
        except Exception as ex: log(ex); self.msg.set("소리 재생 실패: " + str(ex))

    def banner_cfg(self):
        ts = load_ts(); return dict(x=float(ts.get("bn_x", 0.004)), y=float(ts.get("bn_y", 0.045)), size=float(ts.get("bn_size", 0.055)))
    def move_banner(self, k, d):
        ts = load_ts(); key = {"x": "bn_x", "y": "bn_y", "size": "bn_size"}[k]; cur = float(ts.get(key, {"bn_x": 0.004, "bn_y": 0.045, "bn_size": 0.055}[key]))
        lo, hi = (0.02, 0.2) if k == "size" else (0.0, 0.95); ts[key] = round(min(hi, max(lo, cur + d)), 4); save_ts(ts); self.show_hand()
    def move_stamp(self, k, d):
        import pe_core as C
        s_ = C.load_settings(); st = s_["stamp"]
        if k == "scale": st["scale"] = round(min(2.0, max(0.4, float(st.get("scale", 1.0)) + d)), 3)
        else: st[k] = round(min(0.98, max(0.02, float(st.get(k, 0.5)) + d)), 4)
        C.save_settings(s_); self.show_hand()
    def reset_places(self):
        import pe_core as C, pe_brush38 as B
        s_ = C.load_settings(); s_["stamp"].update(B.CONFIRMED); C.save_settings(s_)
        ts = load_ts(); [ts.pop(k, None) for k in ("bn_x", "bn_y", "bn_size")]; save_ts(ts); self.show_hand()
    def stamp_list(self):
        out = []
        for h in self.st["hands"]:
            if not self._stamp_ok(h): continue
            f, found = self.stamp_frame(h); out.append((f, h[3], self.stamp_limit(h)))
        return out
    def stamp_limit(self, h):
        """도장이 사라지는 기준 프레임: 판이 깨끗해지는 순간(찾았으면)과 컷 중 먼저 오는 쪽. 실제로는 이보다 0.13초 먼저 사라짐"""
        c = self.st.get("clear", {}).get(h[1]); f, _ = self.stamp_frame(h); fps = self.st["fps"]
        if c is not None and c > f + int(0.27 * fps) + int(0.3 * fps) and c < h[2]:
            # 판이 정리되기 한 프레임 전에 사라지게 (확정한 예시와 같은 자리). 뽑을 때 공통으로 0.13초를 빼므로 여기서 그만큼 더해 둠
            return min(int(c) - 1 + int(round(END_BEFORE_CUT * fps)), h[2])
        return h[2]
    def _clear_based(self, h):
        c = self.st.get("clear", {}).get(h[1]); return c is not None and self.stamp_limit(h) < h[2]
    def _frame_small(self, f):
        """그 프레임을 960px 폭으로 줄인 그림 (캐시). 핸드 넘길 때 바로 뜨게"""
        fc = self.__dict__.setdefault("_fcache", {}); key = (self.st["path"], int(f))
        if key in fc: return fc[key]
        fr = _grab_frames(self.st["path"], [int(f)]).get(int(f))
        if fr is None: return None
        sm = cv2.resize(fr, (960, int(960 * fr.shape[0] / fr.shape[1])), interpolation=cv2.INTER_AREA)
        if len(fc) > 80: fc.pop(next(iter(fc)))
        fc[key] = sm; return sm
    def show_stamp_moment(self):
        h = self._cur_hand()
        if not h: self.msg.set("먼저 ① 영상 열기"); return
        if not self._stamp_ok(h):
            self.stamp_info.set("이 클립 이름에 금액이 없어서 도장을 못 넣어요 (전환만 들어가요)" if h[3] is None else "같은 핸드가 뒤에 또 나와서 이 구간엔 도장을 안 찍어요 (결과는 뒤 구간에)")
            f0, _ = self.stamp_frame(h); fr = self._frame_small(f0)
            if fr is not None: self._blit(fr)
            return
        f0, found = self.stamp_frame(h); f = f0 + int(0.27 * self.st["fps"]); self._stop_play()
        fr = self._frame_small(f)
        if fr is not None: fr = fr.copy()
        if fr is None:
            log(f"프레임 {f} 못 읽음: {self.st['path']}"); self._blit_text("frame read failed"); self.stamp_info.set(f"⚠ 영상에서 {self.fmt(f)} 장면을 못 읽었어요 (로그.txt 확인)"); return
        try:
            import pe_core as C, pe_brush38 as B
            from PIL import Image
            W, H = fr.shape[1], fr.shape[0]; cfg = C.load_settings().get("stamp", {})
            png = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_미리보기", "stamp_look.png"); os.makedirs(os.path.dirname(png), exist_ok=True)
            B.make_png(h[3], png, scale=cfg.get("scale", 1.0), canvas_w=W, keep_small=cfg.get("keep_small", False))
            stim = Image.open(png).convert("RGBA"); base = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)).convert("RGBA")
            base.alpha_composite(stim, (int(cfg.get("pos_x", 0.4167) * W - stim.width / 2), int(cfg.get("pos_y", 0.805) * H - stim.height / 2)))
            im = cv2.cvtColor(np.array(base.convert("RGB")), cv2.COLOR_RGB2BGR)
            if self.with_banner.get() and len(h) > 4 and h[4][1] is not None:
                bc = self.banner_cfg(); ov = banner_image(B.amount_text(h[4][1]), W, H, bc); bx, by = int(bc["x"] * W), int(bc["y"] * H); hh, ww = ov.shape[:2]
                reg = im[by:by + hh, bx:bx + ww].astype(np.float32); o = ov[:reg.shape[0], :reg.shape[1]]; a = o[..., 3:4] / 255
                im[by:by + reg.shape[0], bx:bx + reg.shape[1]] = np.clip(reg * (1 - a) + o[..., :3][..., ::-1] * a, 0, 255).astype(np.uint8)
            im = cv2.resize(im, (960, int(960 * H / W))); self._blit(im)
            jk = self._jingle_ok(h); lim_ = self.stamp_limit(h); end_ = lim_ - int(round(END_BEFORE_CUT * self.st["fps"]))
            self.stamp_info.set(f"쿵 {self.fmt(f)} → 사라짐 {self.fmt(end_)} ({'판이 정리될 때' if self._clear_based(h) else '컷 직전'})  ·  도장 {B.amount_text(h[3])}  ·  현재 금액 {B.amount_text(h[4][0]) if len(h) > 4 and h[4][0] is not None else '—'} → {B.amount_text(h[4][1]) if len(h) > 4 and h[4][1] is not None else '—'}" + ("  ·  ✓ 결과 효과음에 맞춤" if jk else ("  ·  ⚠ 결과 효과음 못 찾음 → 결과 화면 +1초 기준" if found else "  ·  ⚠ 효과음·결과 화면 둘 다 못 찾음 → 핸드 끝 기준")) + (f"  ·  이 핸드 조정 {self.st['nudge'].get(h[0], 0):+.1f}초" if self.st["nudge"].get(h[0]) else ""))
        except Exception as ex:
            log(ex); self.stamp_info.set("⚠ 도장 그리기 실패: " + str(ex)[:80] + "  (원본 장면만 보여줘요)")
            try: self._blit(fr)
            except Exception: pass
    def nudge_stamp(self, d):
        h = self._cur_hand()
        if not h: return
        self.st["nudge"][h[0]] = round(self.st["nudge"].get(h[0], 0.0) + d, 2); self.save_state(); self.show_hand()
    def _mode_changed(self): pass

    # ----- 확정 -----
    def confirm_cur(self):
        c = self.cur
        if c is None or c not in self.st["cuts"] or self.st["busy"]: return
        if self.st["ok"].get(c): self.st["ok"].pop(c, None); self.draw_tl(); self._update_detail(); self.save_state(); return
        if not self._on(c): self.msg.set("'넣지 않기'인 자리는 확정할 게 없어요"); return
        self.st["ok"][c] = True; self.save_state()
        nxt = [k for k in self.st["cuts"] if k > c and not self.st["ok"].get(k) and self._on(k)]
        if nxt: self.select_cut(nxt[0]); self.msg.set(f"접합부 {self.st['cuts'].index(c) + 1} 확정 ({self.st['style'][c]}) → 다음 자리")
        else:
            self.draw_tl(); self._update_detail(); self.msg.set("전부 확정했어요 → ② 전환 클립 뽑기")
    def set_all(self, mode):
        if not self.st["cuts"]: return
        self.st["style"] = dict(zip(self.st["cuts"], pick_styles(mode, len(self.st["cuts"])))); self.st["checks"] = {}; self.st["ok"] = {}
        self.save_state(); self.select_cut(self.cur or self.st["cuts"][0]); self.msg.set("전부 기본값(5개 번갈아)으로 되돌렸어요")

    # ----- 타임라인 -----
    def draw_tl(self):
        tl = self.tl; tl.delete("all"); W = max(100, tl.winfo_width()); H = 64
        cuts = self.st["cuts"]; total = max(1, self.st.get("total") or (cuts[-1] + 300 if cuts else 1))
        if not cuts: tl.create_text(W / 2, H / 2, text="영상을 열면 전체 길이와 접합부가 여기 나와요", fill="#8893a8"); return
        x = lambda f: 10 + (W - 20) * min(1, f / total)
        edges = [0] + cuts + [total]; cols = ["#2d4a7a", "#365a8f"]
        first = self.st["what"].get(cuts[0], "핸드 01 →").split("→")[0].replace("핸드", "").strip()
        for i in range(len(edges) - 1):
            tl.create_rectangle(x(edges[i]), 22, x(edges[i + 1]), 44, fill=cols[i % 2], outline="")
            name = first if i == 0 else self.st["what"].get(cuts[i - 1], "").split("→")[-1].strip()
            if x(edges[i + 1]) - x(edges[i]) > 34: tl.create_text((x(edges[i]) + x(edges[i + 1])) / 2, 33, text=name, fill="#dfe6f3", font=("", 9))
        for n, c in enumerate(cuts, 1):
            col = "#9aa3b2" if not self._on(c) else ("#49c26b" if self.st["ok"].get(c) else "#e3b341")
            cx = x(c); r = 10 if c == self.cur else 7
            tl.create_polygon(cx, 33 - r, cx + r, 33, cx, 33 + r, cx - r, 33, fill=col, outline="#ffffff" if c == self.cur else "", width=2)
            tl.create_text(cx, 55, text=str(n), fill="#ffffff" if c == self.cur else "#c9d1e0", font=("", 9, "bold" if c == self.cur else "normal"))
        tl.create_text(10, 10, text="0:00", anchor="w", fill="#8893a8", font=("", 8)); tl.create_text(W - 10, 10, text=self.fmt(total), anchor="e", fill="#8893a8", font=("", 8))
    def _tl_click(self, ev):
        if not self.st["cuts"] or self.st["busy"]: return
        W = max(100, self.tl.winfo_width()); total = max(1, self.st.get("total") or 1)
        self.select_cut(min(self.st["cuts"], key=lambda c: abs(10 + (W - 20) * min(1, c / total) - ev.x)))

    # ----- ② 뽑기 -----
    def run(self, open_after=True):
        if self.st["busy"]: return None
        sel, styles = self.plan()
        has_stamp = self.full_mode.get() and self.st["kind"] == "clips" and any(self._stamp_ok(h) for h in self.st["hands"])
        if not sel and not has_stamp: self.mb.showinfo("안내", "넣을 자리가 없어요"); return None
        not_ok = [c for c in sel if not self.st["ok"].get(c)]
        if not_ok and open_after and not self.mb.askyesno("확인", f"아직 확정 안 한 자리가 {len(not_ok)}곳 있어요.\n지금 정해진 전환 그대로 뽑을까요?"): return None
        base, ext = os.path.splitext(self.st["path"]); full = self.full_mode.get()
        if full:
            dst = base + "_전환.mp4"; k = 2
            while os.path.exists(dst): dst = f"{base}_전환_{k}.mp4"; k += 1
            self.msg.set(f"통으로 만드는 중… {len(sel)}곳 (영상 길이의 1/4~1/2쯤)")
        else:
            dst = base + "_전환클립"; k = 2
            while os.path.exists(dst): dst = f"{base}_전환클립_{k}"; k += 1
            self.msg.set(f"접합부 {len(sel)}곳을 클립으로 뽑는 중…")
        # 창(tk) 값은 전부 여기(메인)서 읽어두고, 작업 스레드는 읽기만
        stamps = None; cfg = None; banner = None
        if full and self.st["kind"] == "clips":
            if self.with_stamp.get():
                import pe_core as C
                cfg = dict(C.load_settings().get("stamp", {})); cfg["dust"] = C.load_settings().get("stamp_dust", 0.4)
                cfg["sound"] = ensure_sound(); cfg["sound_vol"] = float(self.snd_vol.get()); cfg["hold_sec"] = self.hold_cfg(); stamps = self.stamp_list()
            if self.with_banner.get(): banner = dict(segs=self.banner_segs(), cfg=self.banner_cfg())
            save_ts(dict(load_ts(), with_stamp=self.with_stamp.get(), with_banner=self.with_banner.get(), stamp_off=self.st_off.get()))
        self._busy(True); self._stop_play(); res = {}; self._prog_start("최종 영상 뽑는 중" if full else "전환 클립 뽑는 중")
        def job():
            try:
                pr = lambda v: self.ui(lambda v=v: self._prog(v))
                if full:
                    work = dst[:-4] + ".작업중.mp4"                       # 다 끝나야 진짜 이름이 됨 → 도중에 꺼져도 반쪽짜리 '_전환.mp4'가 남지 않음
                    if self.st["kind"] == "clips": apply_transitions(self.st["path"], work, sel, styles, progress=pr, cancel=self._cancelled, stamps=stamps, stamp_cfg=cfg, banner=banner)
                    else: replace_dips(self.st["path"], work, [self.st["dips"][c] for c in sel], styles, progress=pr, cancel=self._cancelled)
                    chk = probe(work)                                    # 제대로 만들어졌는지 확인하고 이름 바꾸기
                    if not chk or chk[3] <= 0: raise RuntimeError("만든 영상을 읽을 수 없어요. 다시 뽑아주세요")
                    os.replace(work, dst)
                    tip = ("도장·쿵까지 들어갔어요 → " if stamps else "") + "CapCut 영상 트랙 위 0초에 깔고, 그 클립은 " + ("원래 소리 끄고 이 소리 쓰기" if stamps else "음소거")
                else:
                    make_clips(self.st["path"], self.st["kind"], dst, sel, styles, self.st["what"], fps=self.st["fps"], dips=self.st["dips"], progress=pr, cancel=self._cancelled)
                    tip = "폴더 안 '넣는 법.txt'의 시각에 맞춰 CapCut 영상 트랙 '위'에 올리기 (원래 영상은 그대로 두고)"
                res["out"] = dst
                def done():
                    self.st["out"] = dst; self._busy(False); self.prog.config(value=1); self.btn_openout.pack(side="right", padx=8); self.save_state()
                    self.msg.set("완료 → " + dst + "   " + tip)
                    if open_after: _open_path(dst if not full else os.path.dirname(dst))
                self.ui(done)
            except Cancelled: _cleanup_work(dst); self.ui(lambda: (self._busy(False), self.prog.config(value=0), self.msg.set("멈췄어요 (만들던 건 지웠어요)")))
            except Exception as ex: log(ex); _cleanup_work(dst); self.ui(lambda ex=ex: (self._busy(False), self.prog.config(value=0), self.mb.showerror("오류", str(ex))))
        self._bg(job); return res

    def redo_cur(self, open_after=True):
        """지금 자리 하나만 다시 뽑기 (뽑은 폴더가 있으면 그 번호 클립만 교체)"""
        c = self.cur
        if c is None or self.st["busy"] or not self._on(c): return None
        stl = self.st["style"][c]; base, ext = os.path.splitext(self.st["path"])
        folder = self.st.get("out") if (self.st.get("out") and os.path.isdir(self.st["out"])) else base + "_전환클립"
        os.makedirs(folder, exist_ok=True); n = self.st["cuts"].index(c) + 1
        for f in os.listdir(folder):
            if f.startswith(f"{n:02d}_") and f.endswith(".mp4"):
                try: os.remove(os.path.join(folder, f))
                except Exception: pass
        self._busy(True); self.msg.set(f"접합부 {n}만 다시 뽑는 중…"); res = {}
        def job():
            try:
                make_clips(self.st["path"], self.st["kind"], folder, [c], [stl], self.st["what"], fps=self.st["fps"], dips=self.st["dips"], cancel=self._cancelled, start_no=n, keep_guide=True)
                self._rewrite_guide(folder); res["out"] = folder
                self.ui(lambda: (self.st.__setitem__("out", folder), self._busy(False), self.btn_openout.pack(side="right", padx=8), self.msg.set(f"접합부 {n} 클립만 바꿨어요 → {folder}"), _open_path(folder) if open_after else None))
            except Cancelled: self.ui(lambda: (self._busy(False), self.msg.set("멈췄어요")))
            except Exception as ex: log(ex); self.ui(lambda ex=ex: (self._busy(False), self.mb.showerror("오류", str(ex))))
        self._bg(job); return res
    def _rewrite_guide(self, folder):
        try:
            files = sorted(f for f in os.listdir(folder) if f.endswith(".mp4"))
            lines = ["전환 클립 넣는 법", "=" * 40, "CapCut에서 편집본 영상 트랙 '위'에 새 트랙을 만들고, 각 클립을 아래 시각에 시작하도록 올리세요.",
                     "(재생 막대를 그 시각으로 옮긴 뒤 클립을 끌어다 놓으면 딱 맞아요. 1~2프레임 차이는 티 안 남)", "자막·도장 트랙은 그대로 둬도 돼요 — 클립이 영상만 덮어요.", ""]
            for f in files: lines.append(f"{f[:-4].replace('_', '  ·  ', 2)}   파일: {f}")
            open(os.path.join(folder, "넣는 법.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
        except Exception as ex: log(ex)

    # ----- 진행 상태 저장/복원 -----
    def _state_path(self): return os.path.splitext(self.st["path"])[0] + "_전환설정.json" if self.st.get("path") else None
    def _sig(self):
        try: st_ = os.stat(self.st["path"]); return [st_.st_size, int(st_.st_mtime)]
        except Exception: return None
    def save_state(self):
        p = self._state_path()
        if not p or not self.st["cuts"]: return
        try:
            json.dump(dict(sig=self._sig(), cuts=self.st["cuts"], style={str(k): v for k, v in self.st["style"].items()}, checks={str(k): v for k, v in self.st["checks"].items()},
                           ok=[k for k, v in self.st["ok"].items() if v], out=self.st.get("out"), nudge={str(k): v for k, v in self.st["nudge"].items()}), open(p, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as ex: log("상태 저장 실패: " + str(ex))
    def load_state(self):
        p = self._state_path()
        if not p or not os.path.exists(p): return
        try: d = json.load(open(p, encoding="utf-8"))
        except Exception: return
        if d.get("sig") != self._sig(): return "⚠ 편집본이 전에 작업할 때와 달라졌어요(다시 내보낸 영상) → 처음부터 다시 정해 주세요"
        if d.get("cuts") != self.st["cuts"]: return "⚠ 접합부 위치가 전과 달라서 전에 정한 건 쓰지 않았어요"
        self.st["style"] = {int(k): v for k, v in d.get("style", {}).items()} or self.st["style"]
        self.st["checks"] = {int(k): v for k, v in d.get("checks", {}).items()}
        self.st["ok"] = {int(k): True for k in d.get("ok", [])}; self.st["nudge"] = {int(k): v for k, v in d.get("nudge", {}).items()}
        if d.get("out") and os.path.isdir(d["out"]): self.st["out"] = d["out"]; self.btn_openout.pack(side="right", padx=8)
        n_ok = len(self.st["ok"]); n_nd = len([v for v in self.st["nudge"].values() if v])
        if not n_ok and not n_nd: return ""                      # 되살릴 게 없으면 아무 말도 안 함
        return f"전에 확정한 전환 {n_ok}곳" + (f"·도장 시점 조정 {n_nd}개" if n_nd else "") + "를 되살렸어요"


def gui():
    import tkinter as tk
    root = tk.Tk(); TransApp(root); root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) >= 4:      # 명령줄: python pe_trans.py 편집본.mp4 출력.mp4 클립폴더 [모드]
        clips = clip_list(sys.argv[3]); mode = sys.argv[4] if len(sys.argv) > 4 else "5개 번갈아"
        b, fps = find_hand_boundaries(sys.argv[1], clips); cuts = [k for k, a, c in b]
        print("bounds", [round(k / fps, 2) for k in cuts]); apply_transitions(sys.argv[1], sys.argv[2], cuts, pick_styles(mode, len(cuts))); print("ok")
    else: gui()

# -*- coding: utf-8 -*-
"""이윤열 1화 굽기 — 도장 25개 + 왼쪽 위 '현재 금액' + 전환을 한 번에 영상에 넣는다.
사용: 이윤열1화_굽기.bat 더블클릭 → 내보낸 영상 고르기 → 1(1분 샘플) 또는 2(전체)
영상은 ffmpeg로 처음부터 차례로 읽는다 (한글 경로·탐색 오차 문제 없음)."""
import math, os, sys, json, time, subprocess, collections, traceback
import numpy as np, cv2
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pe_trans as T, pe_core as C, pe_brush38 as B
from PIL import Image

TW, TH = 96, 44                       # 분석용 작은 화면
STAMP_POS = dict(pos_x=0.4125, pos_y=0.80, scale=0.88, dust=0.4)       # 확정 C안
BANNER_CFG = dict(x=0.004, y=0.045, size=0.055)
SNAP_MIN = 5.0                        # 이 이상 화면이 달라져야 '컷'으로 봄
VIS_DELTA = 0.43                      # 결과 화면이 가장 밝은 순간 → 마지막 띵 (징글이 약한 판에서만 씀)


def say(*a):
    print(*a, flush=True)


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def thumbs(src, t0, dur, fps):
    """영상을 작게 줄여 전부 읽어 둠 (흑백 96x44). 반환: (프레임수, 44, 96) uint8"""
    cmd = ["ffmpeg", "-nostdin", "-v", "error"] + (["-ss", f"{t0:.3f}"] if t0 > 0 else []) + (["-t", f"{dur:.3f}"] if dur else []) + \
          ["-i", src, "-an", "-vf", f"fps={fps:.6f},scale={TW}:{TH}:flags=area", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE); out = []; n = TW * TH; k = 0; t = time.time()
    while True:
        b = p.stdout.read(n)
        if len(b) < n: break
        out.append(np.frombuffer(b, np.uint8).reshape(TH, TW)); k += 1
        if k % 3000 == 0: say(f"   화면 읽는 중 {mmss(k / fps)}")
    p.wait()
    if not out: raise RuntimeError("영상을 못 읽었어요. 파일이 맞는지 확인해 주세요.")
    return np.array(out)


def fp(g):
    """pe_trans._fp 와 같은 지문 (테이블 가운데만)"""
    h, w = g.shape; core = g[int(h * 0.12):int(h * 0.72), int(w * 0.14):int(w * 0.86)]
    v = cv2.resize(core, (32, 15), interpolation=cv2.INTER_AREA).astype(np.float32).ravel(); v -= v.mean(); return v / (np.linalg.norm(v) + 1e-6)


def snap(G, D, t, fps):
    """라이트본에서 잡은 경계 시각 t(초) 근처에서 화면이 실제로 바뀌는 프레임"""
    k0 = int(round(t * fps)); lo = max(1, int(round((t - 0.28) * fps))); hi = min(len(D) - 1, int(round((t + 0.10) * fps)))
    if hi <= lo: return max(0, min(len(G), k0))
    k = lo + int(np.argmax(D[lo:hi + 1]))
    if D[k] >= SNAP_MIN: return k
    lo2 = max(1, int(round((t - 0.6) * fps))); hi2 = min(len(D) - 1, int(round((t + 0.6) * fps))); k2 = lo2 + int(np.argmax(D[lo2:hi2 + 1]))
    return k2 if D[k2] >= SNAP_MIN else k0


def table_clear(G, hf, hi, fps):
    """쾅 뒤 결과 화면이 치워지거나 다른 화면으로 넘어가는 첫 프레임 (없으면 None) — pe_trans.find_table_clear 와 같은 규칙"""
    if hi - hf < int(fps * 0.7): return None
    a0, a1 = int(round(fps * 0.1)), int(round(fps * 0.43)); hold = max(3, int(round(fps * 0.2)))
    refs = [fp(G[k]) for k in range(hf + a0, min(len(G), hf + a1 + 1))]
    if not refs: return None
    ref = np.mean(refs, 0); ref /= (np.linalg.norm(ref) + 1e-6); run = 0; first = None
    for k in range(hf + a1 + 1, min(hi, len(G))):
        if float(np.dot(fp(G[k]), ref)) < T.CLEAR_DROP:
            if run == 0: first = k
            run += 1
            if run >= hold: return first
        else: run = 0; first = None
    return None


def vis_peak(G, ct, fps):
    """결과 화면이 뜰 때 가운데가 가장 밝아지는 순간(초). 뚜렷하지 않으면 None"""
    a = max(0, int((ct - 0.6) * fps)); b = min(len(G), int((ct + 2.2) * fps))
    if b - a < 5: return None
    y0, y1, x0, x1 = int(TH * 12 / 30), int(TH * 20 / 30), int(TW * 18 / 64), int(TW * 46 / 64)
    v = G[a:b, y0:y1, x0:x1].reshape(b - a, -1).mean(1).astype(np.float32)
    k = int(np.argmax(v)); base = float(np.median(G[max(0, a - int(2 * fps)):a + 1, y0:y1, x0:x1])) if a > 0 else float(v.min())
    if v[k] - min(float(v.min()), base) < 8: return None
    return (a + k) / fps


class Reader:
    """ffmpeg로 원본 화질 프레임을 차례로 읽음 (앞으로 몇 장 미리 보기 가능)"""
    def __init__(self, src, W, H, fps, t0, dur):
        cmd = ["ffmpeg", "-nostdin", "-v", "error"] + (["-ss", f"{t0:.3f}"] if t0 > 0 else []) + (["-t", f"{dur:.3f}"] if dur else []) + \
              ["-i", src, "-an", "-vf", f"fps={fps:.6f}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 3 * 2); self.W, self.H = W, H; self.n = W * H * 3
        self.buf = collections.deque(); self.base = 0; self.eof = False

    def _fill(self, upto):
        while not self.eof and self.base + len(self.buf) <= upto:
            b = self.p.stdout.read(self.n)
            if len(b) < self.n: self.eof = True; break
            self.buf.append(np.frombuffer(b, np.uint8).reshape(self.H, self.W, 3))

    def peek(self, i):
        self._fill(i); j = i - self.base
        return self.buf[j] if 0 <= j < len(self.buf) else None

    def pop(self):
        self._fill(self.base)
        if not self.buf: return None
        self.base += 1; return self.buf.popleft().copy()

    def close(self):
        try: self.p.stdout.close()
        except Exception: pass
        try: self.p.kill()
        except Exception: pass
        self.p.wait()


def snap_amt(v):
    """9999만 몇천 원처럼 1억 단위에서 10만 원 안쪽으로 모자란 금액은 1억 단위로 올려서 보여 준다 (맥스 판이 -9999만으로 찍혀 계산 오류처럼 보인다는 지적)"""
    a = abs(int(v)); r = a % 10 ** 8
    if a >= 10 ** 8 - 10 ** 5 and r >= 10 ** 8 - 10 ** 5: a += 10 ** 8 - r
    return a if v >= 0 else -a


def analyse(src, plan, t0, dur, fps):
    """실제 파일에서 컷·쾅·도장 끝을 프레임 단위로 다시 잡는다. 시간은 전부 t0 기준 프레임 번호"""
    say("[1/3] 화면 훑어보기 (컷·판 정리 시점 찾기)")
    G = thumbs(src, t0, dur, fps); N = len(G); t1 = t0 + N / fps
    D = np.zeros(N, np.float32); D[1:] = np.abs(G[1:].astype(np.int16) - G[:-1].astype(np.int16)).reshape(N - 1, -1).mean(1)
    sn = lambda t: max(0, min(N, snap(G, D, t - t0, fps)))
    pieces = []
    for p in plan["pieces"]:
        if p["b"] <= t0 + 0.3 or p["a"] >= t1 - 0.3: continue
        a = 0 if p["a"] <= t0 else sn(p["a"]); b = N if p["b"] >= t1 else sn(p["b"])
        if pieces and abs(a - pieces[-1]["b"]) <= 2: a = pieces[-1]["b"]
        pieces.append(dict(a=a, b=b, start=p["start"], stamps=list(p["stamps"]), ev=[]))
    cuts = []
    for tr in plan["trans"]:
        if tr["t"] - 1.0 <= t0 or tr["t"] + 1.0 >= t1: continue
        c = sn(tr["t"])
        for p in pieces:                                   # 조각 경계와 같은 컷이면 같은 프레임으로
            for e in (p["a"], p["b"]):
                if abs(e - c) <= 2: c = e
        cuts.append((c, tr["style"]))
    edges = sorted(set([p["a"] for p in pieces] + [p["b"] for p in pieces] + [c for c, _ in cuts]))
    say("[2/3] 도장 찍을 순간 찾기 (결과 효과음)")
    S = {s["n"]: s for s in plan["stamps"]}; order = [n for p in pieces for n in p["stamps"]]
    found = {}
    for n in order:
        s = S[n]; ct = s["ct"]
        if s.get("fix") or s.get("at") is not None:        # fix: 결과 화면만 스치는 짧은 컷 → 그 컷이 시작되자마자 / at: 결과 화면이 금방 넘어가는 판 → 정해 준 시각에
            if t0 <= ct < t1: found[n] = dict(sc=1.0, last=None, vp=None, fix=True)
            continue
        if ct - 2.5 < t0 or ct + 3.5 > t1: continue
        sc, last = T.find_jingle(src, ct - 2.5, ct + 3.5)
        found[n] = dict(sc=sc, last=last, vp=vis_peak(G, ct - t0, fps))
    dl = [f["last"] - t0 - f["vp"] for f in found.values() if f["last"] is not None and f["sc"] >= 0.75 and f["vp"] is not None]
    delta = float(np.median(dl)) if len(dl) >= 4 else VIS_DELTA
    stamps = []; rep = []
    for p in pieces:
        keep = []
        for j, n in enumerate(p["stamps"]):
            if n not in found: continue
            s = S[n]; f = found[n]
            if s.get("at") is not None: last = s["at"] - t0 + T.HIT_BEFORE_LAST; how = "결과 화면이 금방 넘어감 → 결과가 뜨자마자"
            elif f.get("fix"): last = (p["a"] + int(round(0.27 * fps)) + 1) / fps + T.HIT_BEFORE_LAST; how = "짧은 결과 화면 → 화면 시작에 맞춤"
            elif f["last"] is not None and f["sc"] >= 0.6: last = f["last"] - t0; how = f"효과음 {f['sc']:.2f}"
            elif f["vp"] is not None: last = f["vp"] + delta; how = f"효과음 약함({f['sc']:.2f}) → 결과 화면 기준"
            else: last = s["ct"] - t0 + T.FALLBACK_AFTER_RESULT + T.HIT_BEFORE_LAST; how = f"효과음 약함({f['sc']:.2f}) → 결과 시각+1초"
            hf = int(round((last - T.HIT_BEFORE_LAST) * fps)); st = hf - int(0.27 * fps)
            nxt = [S[m]["ct"] for m in p["stamps"][j + 1:]]
            hi = min(p["b"], int(round((nxt[0] - t0 - 2.5) * fps)) if nxt else p["b"], hf + int(20 * fps), N)
            cl = None if f.get("fix") else table_clear(G, hf, hi, fps); end = cl if cl else hi
            for e in edges:
                if abs(e - end) <= 3 and e > hf: end = e
            end = min(end, p["b"])
            if st < p["a"] or end - hf < 2: rep.append(f"  도장 {n}: 자리가 없어서 뺌 (쾅 {mmss(t0 + hf / fps)})"); continue
            stamps.append(dict(n=n, start=st, hit=hf, end=end, won=snap_amt(s["amt"]))); keep.append(n)
            p["ev"].append((hf + int(round(T.AMOUNT_DELAY_FR / 30.0 * fps)), s["after"]))
            rep.append(f"  도장 {n:>2}  쾅 {mmss(t0 + hf / fps)}  끝 {mmss(t0 + end / fps)}  ({(end - hf) / fps:.1f}초)  {B.amount_text(snap_amt(s['amt']))}  현재 {B.amount_text(s['before'])} → {B.amount_text(s['after'])}   [{how}]")
        if p["stamps"] and keep and keep[0] != p["stamps"][0]: p["start"] = S[keep[0]]["before"]
        if p["stamps"] and not keep:                       # 샘플 구간이 도장 앞에서 끝나는 경우
            before = [S[m] for m in p["stamps"] if S[m]["ct"] - t0 < 0]
            if before: p["start"] = before[-1]["after"]
    for r in rep: say(r)
    return dict(N=N, pieces=pieces, cuts=cuts, stamps=stamps)


def render(src, dst, A, t0, dur, W, H, fps, has_audio):
    say("[3/3] 굽기 (도장·현재 금액·전환)")
    N = A["N"]; fx = T.get_fx(W, H); pieces = A["pieces"]
    win = {}; cutset = set(); hmax = 0
    for c, st in A["cuts"]:
        if c < 1 or c >= N: continue
        h = T._half(st, fps); hmax = max(hmax, h); cutset.add(c)
        for j in range(max(0, c - h), min(N, c + h)):
            if j not in win: win[j] = (c, st, h)
    pos_, BANNER_CFG = layout(W, H)
    cfg = dict(C.load_settings().get("stamp", {})); cfg.update(pos_)
    pdir = os.path.join(HERE, "_미리보기"); os.makedirs(pdir, exist_ok=True)
    by_start = {}
    for s in A["stamps"]:
        png = os.path.join(pdir, f"stamp_{s['n']}.png"); B.make_png(s["won"], png, scale=cfg.get("scale", 1.0), canvas_w=W, keep_small=cfg.get("keep_small", False))
        s["img"] = Image.open(png).convert("RGBA"); by_start[s["start"]] = s
    sx, sy = int(cfg["pos_x"] * W), int(cfg["pos_y"] * H)
    active = [None]

    def stamp_over(fr, i):
        a = active[0]
        if a is None and i in by_start:
            a = by_start[i]; nd = int(0.27 * fps); hold = max(1, a["end"] - a["start"] - nd) / fps + 0.001
            a["gen"] = C._stamp_anim_frames(a["img"], W, H, sx, sy, hold=hold, fps=fps, dust=cfg.get("dust", 0.4), fade=0.0); a["cache"] = None; active[0] = a
        if a is None: return fr
        if i >= a["end"]: active[0] = None; return fr
        try: buf = next(a["gen"])
        except StopIteration: active[0] = None; return fr
        c_ = a["cache"]
        if c_ is None or c_[0] is not buf:
            ov = np.frombuffer(buf, np.uint8).reshape(H, W, 4); al = ov[..., 3]; rows = np.flatnonzero(al.any(1)); cols = np.flatnonzero(al.any(0))
            if len(rows) == 0: a["cache"] = (buf, None); return fr
            y0, y1, x0, x1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
            al_ = al[y0:y1, x0:x1, None].astype(np.float32) / 255; pre = ov[y0:y1, x0:x1, :3][..., ::-1].astype(np.float32) * al_
            c_ = (buf, (y0, y1, x0, x1, 1 - al_, pre)); a["cache"] = c_
        if c_[1] is None: return fr
        y0, y1, x0, x1, inv, pre = c_[1]
        fr[y0:y1, x0:x1] = np.clip(fr[y0:y1, x0:x1].astype(np.float32) * inv + pre, 0, 255).astype(np.uint8); return fr

    bx, by = int(BANNER_CFG["x"] * W), int(BANNER_CFG["y"] * H); fxn = int(T.AMOUNT_FX_SEC * fps)

    def banner_over(fr, i):
        for p in pieces:
            if p["a"] <= i < p["b"]:
                val = p["start"]; sw = None
                for f_, v_ in p["ev"]:
                    if i >= f_: val = v_; sw = f_
                ov = T.banner_image(B.amount_text(val), W, H, BANNER_CFG); h_, w_ = ov.shape[:2]; y1, x1 = min(H, by + h_), min(W, bx + w_)
                o = ov[:y1 - by, :x1 - bx]; al = o[..., 3:4] / 255
                fr[by:y1, bx:x1] = np.clip(fr[by:y1, bx:x1].astype(np.float32) * (1 - al) + o[..., :3][..., ::-1] * al, 0, 255).astype(np.uint8)
                if sw is not None and sw <= i < sw + fxn:
                    q = (i - sw) / max(1, fxn); cx_, cy_, ah_ = T._amount_center(ov, H)
                    lay = T.amount_fx_layer(W, H, bx + cx_, by + cy_, ah_ * 1.6, q); la = lay[..., 3:4] / 255
                    fr = np.clip(fr.astype(np.float32) * (1 - la) + lay[..., :3][..., ::-1] * la, 0, 255).astype(np.uint8)
                return fr
        return fr

    tmp = dst + ".video.mp4"
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps:.6f}", "-i", "-",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp], stdin=subprocess.PIPE)
    rd = Reader(src, W, H, fps, t0, dur); prev_done = {}; nxt_key = {}; i = 0; t_ = time.time()
    try:
        while i < N:
            fr = rd.pop()
            if fr is None: break
            fr = stamp_over(fr, i); fr = banner_over(fr, i)
            if (i + 1) in cutset: prev_done[i + 1] = fr.copy()
            if i in win:
                c, st, h = win[i]; p = (i - (c - h) + 0.5) / (2 * h)
                if i < c:
                    if c not in nxt_key:
                        k = rd.peek(c); nxt_key[c] = banner_over(k.copy(), c) if k is not None else None
                    if nxt_key[c] is not None: fr = np.clip(fx.comp(st, fr, nxt_key[c], p), 0, 255).astype(np.uint8)
                else:
                    a_ = prev_done.get(c)
                    if a_ is not None: fr = np.clip(fx.comp(st, a_, fr, p), 0, 255).astype(np.uint8)
                if i == c + h - 1: prev_done.pop(c, None); nxt_key.pop(c, None)
            enc.stdin.write(fr.tobytes()); i += 1
            if i % 150 == 0:
                el = time.time() - t_; left = el / i * (N - i)
                say(f"   {i * 100 // N:3d}%  ({mmss(i / fps)} / {mmss(N / fps)})  남은 시간 약 {int(left // 60)}분 {int(left % 60)}초")
    finally:
        rd.close()
        try: enc.stdin.close()
        except Exception: pass
        enc.wait()
    if enc.returncode != 0: raise RuntimeError("영상 저장 실패 (ffmpeg). 디스크 공간을 확인해 주세요.")
    if i < N - 2: raise RuntimeError(f"영상을 끝까지 못 읽었어요 ({i}/{N} 프레임).")
    snd = T.ensure_sound(); onset = T.sound_onset(snd)
    times = [t0 + s["hit"] / fps - onset for s in A["stamps"]]
    try:
        if has_audio or times: T.mix_sounds(tmp, src, times, snd, dst, vol=T.SOUND_VOL, src_offset=t0)
        else: os.replace(tmp, dst)
    finally:
        try:
            if os.path.exists(tmp): os.remove(tmp)
        except Exception: pass
    return dst


def render_overlay(dst, A, W, H, fps):
    """도장만 들어 있는 투명 영상 (화면 전체 크기, 영상 전체 길이). CapCut 맨 위 트랙 0초에 올리면 자막보다 위에 도장이 찍힘"""
    say("[3/3] 도장만 투명 영상으로 만들기")
    N = A["N"]; cfg = dict(C.load_settings().get("stamp", {})); cfg.update(STAMP_POS)
    pdir = os.path.join(HERE, "_미리보기"); os.makedirs(pdir, exist_ok=True); by_start = {}
    for s in A["stamps"]:
        png = os.path.join(pdir, f"stamp_{s['n']}.png"); B.make_png(s["won"], png, scale=cfg.get("scale", 1.0), canvas_w=W, keep_small=cfg.get("keep_small", False))
        s["img"] = Image.open(png).convert("RGBA"); by_start[s["start"]] = s
    sx, sy = int(cfg["pos_x"] * W), int(cfg["pos_y"] * H); empty = bytes(W * H * 4)
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", f"{fps:.6f}", "-i", "-",
                            "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-qscale:v", "11", "-r", f"{fps:.6f}", dst], stdin=subprocess.PIPE)
    a = None; t_ = time.time()
    try:
        for i in range(N):
            if a is None and i in by_start:
                a = by_start[i]; nd = int(0.27 * fps); hold = max(1, a["end"] - a["start"] - nd) / fps + 0.001
                a["gen"] = C._stamp_anim_frames(a["img"], W, H, sx, sy, hold=hold, fps=fps, dust=0.0, fade=0.0)      # 먼지는 밑에 구운 영상에 이미 있음
            buf = empty
            if a is not None:
                if i >= a["end"]: a = None
                else:
                    try: buf = next(a["gen"])
                    except StopIteration: a = None
            enc.stdin.write(buf)
            if (i + 1) % 900 == 0:
                el = time.time() - t_; left = el / (i + 1) * (N - i - 1); say(f"   {(i + 1) * 100 // N:3d}%  남은 시간 약 {int(left // 60)}분 {int(left % 60)}초")
    finally:
        try: enc.stdin.close()
        except Exception: pass
        enc.wait()
    if enc.returncode != 0: raise RuntimeError("투명 영상 저장 실패 (ffmpeg). 디스크 공간을 확인해 주세요.")
    return dst


def layout(W, H):
    """화면 비율에 맞는 도장·현재 금액 자리. 기준은 2342×1080(영상 122%). 16:9로 내보낸 영상이면 같은 그림 위치가 되게 환산"""
    pos = dict(STAMP_POS); ban = dict(BANNER_CFG)
    if W / max(1, H) < 1.95:                      # 16:9 (위아래가 안 잘린 화면)
        f = 1080 / 1317.6; off = (1317.6 - 1080) / 2 / 1317.6
        pos["pos_y"] = pos["pos_y"] * f + off; ban["y"] = ban["y"] * f + off; ban["size"] = ban["size"] * f
    return pos, ban


CLEAR_SWAP = {"잉크 방울": "구름 그림자", "물러나며 덮음": "구름 그림자"}   # 대표님이 앞으로 안 쓰기로 한 전환 → 다른 것으로 바꿔 그림
CLEAR_DUR = {"잉크 띠": 0.8, "잉크 흘러내림": 0.9, "구름 그림자": 0.7}            # 전환 길이(초). 예전 1.3 / 1.5 / 1.1 은 느리다는 지적
ALPHA_PREMULT = False          # 캡컷은 투명 영상을 보통 방식(색 따로, 투명도 따로)으로 읽음. True로 구우면 먼지가 검게 나옴 (실제 확인)
CLEAR_DUST = 0.26              # 투명 영상의 도장 먼지 진하기 (통째 굽기는 0.4)
CLEAR_DUST_MAX = 0.085         # 먼지 크기 기준의 상한 (화면 가로 대비). 금액이 길어도 먼지는 이 크기까지만
CLEAR_AMT_SIZE, CLEAR_AMT_ALPHA = 1.2, 0.6   # 현재 금액 먼지: 크기(통째 굽기 1.6), 진하기 배율


def cover_mask(fx, style, p):
    """투명 영상용 전환: 잉크가 화면을 덮었다가(앞 절반) 걷힌다(뒤 절반). 1 = 잉크. 컷은 다 덮인 순간에 지나감"""
    X, Y, W, H, k = fx.X, fx.Y, fx.W, fx.H, fx.k
    ee = lambda t: 0.5 - 0.5 * math.cos(math.pi * min(1, max(0, t)))
    first = p < 0.5; a = ee(p / 0.5) if first else ee((p - 0.5) / 0.5)
    if style == "잉크 방울":
        wob = 1 + 0.22 * (np.sin(fx.TH * 5 + p * 4) * 0.6 + np.sin(fx.TH * 9 - p * 6) * 0.4) * (fx.N1 * 0.8 + 0.2)
        m = fx._sig((fx.R - fx.RMAX * 1.25 * a * wob) / (25 * k))
    elif style == "잉크 띠":
        sl = X + (Y - H / 2) * 0.35; lo = -0.2 * H - 60 * k; hi = W + 0.2 * H + 60 * k
        m = fx._sig((sl - (lo + (hi - lo) * a) + 40 * k * (fx.NL - 0.5) * 2 + 12 * k * (fx.NF - 0.5) * 2) / (10 * k))
    elif style == "구름 그림자":
        m = fx._sig((X - (-0.35 * W + 1.7 * W * a) + 90 * k * (fx.N3 - 0.5)) / (70 * k))
    else:                                          # 잉크 흘러내림 (원래 모양 그대로)
        m = np.clip(((a * 1.3 - 0.1 - 0.16 * fx.NL[0:1, :]) * H - Y) / (24 * k) + 0.5, 0, 1)
    m = np.clip(m, 0, 1).astype(np.float32)
    return m if first else 1 - m


def _over(fr, top, y0, x0):
    """투명 바탕 fr(RGBA) 위에 top(RGBA, 보통 알파)을 얹음"""
    h, w = top.shape[:2]; reg = fr[y0:y0 + h, x0:x0 + w]
    ta = top[..., 3:4].astype(np.float32) / 255; ba = reg[..., 3:4].astype(np.float32) / 255
    oa = ta + ba * (1 - ta); rgb = (top[..., :3].astype(np.float32) * ta + reg[..., :3].astype(np.float32) * ba * (1 - ta)) / np.maximum(oa, 1e-6)
    reg[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8); reg[..., 3:4] = np.clip(oa * 255, 0, 255).astype(np.uint8)


def render_clear(dst, A, t0, W, H, fps):
    """도장 + 현재 금액 + 전환(잉크 덮기) + 쿵 소리만 들어 있는 투명 영상. 캡컷 맨 위 트랙에 올려 쓰고, 필요 없는 구간은 잘라내면 됨"""
    say("[3/3] 투명 영상 만들기 (도장·현재 금액·전환)")
    N = A["N"]; fx = T.get_fx(W, H); pieces = A["pieces"]; pos, ban = layout(W, H)
    win = {}
    for c, st in A["cuts"]:
        if c < 1 or c >= N: continue
        st = CLEAR_SWAP.get(st, st); h = T._half(st, fps, CLEAR_DUR.get(st))
        for j in range(max(0, c - h), min(N, c + h)):
            if j not in win: win[j] = (c, st, h)
    cfg = dict(C.load_settings().get("stamp", {})); cfg.update(pos)
    pdir = os.path.join(HERE, "_미리보기"); os.makedirs(pdir, exist_ok=True); by_start = {}
    for s in A["stamps"]:
        png = os.path.join(pdir, f"stamp_{s['n']}.png"); B.make_png(s["won"], png, scale=cfg.get("scale", 1.0), canvas_w=W, keep_small=cfg.get("keep_small", False))
        s["img"] = Image.open(png).convert("RGBA"); by_start[s["start"]] = s
    sx, sy = int(cfg["pos_x"] * W), int(cfg["pos_y"] * H); bx, by = int(ban["x"] * W), int(ban["y"] * H); fxn = int(T.AMOUNT_FX_SEC * fps)
    ink = fx.INK[::-1].astype(np.float32); grain = (0.85 + 0.3 * (fx.NL[..., None] - 0.5)).astype(np.float32)
    empty = bytes(W * H * 4); tmp = dst + ".video.mov"
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", f"{fps:.6f}", "-i", "-",
                            "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-qscale:v", "11", "-vendor", "apl0", "-r", f"{fps:.6f}", tmp], stdin=subprocess.PIPE)
    a = None; t_ = time.time(); bcache = {}
    try:
        for i in range(N):
            fr = None
            for p in pieces:                                   # 현재 금액
                if p["a"] <= i < p["b"]:
                    val = p["start"]; sw = None
                    for f_, v_ in p["ev"]:
                        if i >= f_: val = v_; sw = f_
                    txt = B.amount_text(val)
                    if txt not in bcache: bcache.clear(); bcache[txt] = np.ascontiguousarray(T.banner_image(txt, W, H, ban))
                    ov = bcache[txt]; y1, x1 = min(H, by + ov.shape[0]), min(W, bx + ov.shape[1])
                    fr = np.zeros((H, W, 4), np.uint8); fr[by:y1, bx:x1] = ov[:y1 - by, :x1 - bx]
                    if sw is not None and sw <= i < sw + fxn:   # 숫자 바뀔 때 먼지
                        cx_, cy_, ah_ = T._amount_center(ov, H); lay = T.amount_fx_layer(W, H, bx + cx_, by + cy_, ah_ * CLEAR_AMT_SIZE, (i - sw) / max(1, fxn)); lay[..., 3] *= CLEAR_AMT_ALPHA
                        al = lay[..., 3]; rows = np.flatnonzero(al.any(1)); cols = np.flatnonzero(al.any(0))
                        if len(rows): _over(fr, lay[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1], int(rows[0]), int(cols[0]))
                    break
            if a is None and i in by_start:                    # 도장
                a = by_start[i]; nd = int(0.27 * fps); hold = max(1, a["end"] - a["start"] - nd) / fps + 0.001
                a["gen"] = C._stamp_anim_frames(a["img"], W, H, sx, sy, hold=hold, fps=fps, dust=CLEAR_DUST, fade=0.0, dust_big=min(max(a["img"].size), int(CLEAR_DUST_MAX * W))); a["box"] = None
            if a is not None:
                if i >= a["end"]: a = None
                else:
                    try: buf = next(a["gen"])
                    except StopIteration: buf = None; a = None
                    if buf is not None:
                        ov = np.frombuffer(buf, np.uint8).reshape(H, W, 4)
                        if a["box"] is None or a["box"][0] is not buf:
                            al = ov[..., 3]; rows = np.flatnonzero(al.any(1)); cols = np.flatnonzero(al.any(0))
                            a["box"] = (buf, (int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1) if len(rows) else None)
                        bb = a["box"][1]
                        if bb:
                            if fr is None: fr = np.zeros((H, W, 4), np.uint8)
                            _over(fr, ov[bb[0]:bb[1], bb[2]:bb[3]], bb[0], bb[2])
            if i in win:                                       # 전환: 잉크가 덮었다 걷힘
                c, st, h = win[i]; m = cover_mask(fx, st, (i - (c - h) + 0.5) / (2 * h))[..., None]; r = 4 * m * (1 - m); shade = 1 - 0.25 * r
                top = np.empty((H, W, 4), np.float32); ta = 1 - (1 - m) * shade
                top[..., :3] = ink * grain * m * shade / np.maximum(ta, 1e-6); top[..., 3:4] = ta * 255
                if fr is None: fr = np.zeros((H, W, 4), np.uint8)
                _over(fr, np.clip(top, 0, 255).astype(np.uint8), 0, 0)
            if fr is not None and ALPHA_PREMULT:               # 캡컷은 투명 영상의 색을 '투명도가 이미 곱해진 값'으로 읽음 → 미리 곱해서 줌 (안 그러면 먼지·가장자리가 허옇게 뜸)
                ys = np.flatnonzero(fr[..., 3].any(1))
                if len(ys):
                    y0, y1 = int(ys[0]), int(ys[-1]) + 1; reg = fr[y0:y1]
                    reg[..., :3] = (reg[..., :3].astype(np.uint16) * reg[..., 3:4] // 255).astype(np.uint8)
            enc.stdin.write(empty if fr is None else fr.tobytes())
            if (i + 1) % 300 == 0:
                el = time.time() - t_; left = el / (i + 1) * (N - i - 1); say(f"   {(i + 1) * 100 // N:3d}%  ({mmss((i + 1) / fps)} / {mmss(N / fps)})  남은 시간 약 {int(left // 60)}분 {int(left % 60)}초")
    finally:
        try: enc.stdin.close()
        except Exception: pass
        enc.wait()
    if enc.returncode != 0: raise RuntimeError("투명 영상 저장 실패 (ffmpeg). 디스크 공간을 확인해 주세요.")
    snd = T.ensure_sound(); onset = T.sound_onset(snd); times = [max(0.0, s["hit"] / fps - onset) for s in A["stamps"]]
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", tmp, "-f", "lavfi", "-t", f"{N / fps:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]; parts = ["[1:a]anull[a0]"]; maps = ["[a0]"]
    for k, t in enumerate(times):
        cmd += ["-i", snd]; ms = int(t * 1000); parts.append(f"[{2 + k}:a]aresample=48000,aformat=channel_layouts=stereo,volume={T.SOUND_VOL},adelay={ms}|{ms}[s{k}]"); maps.append(f"[s{k}]")
    fc = ";".join(parts) + ";" + "".join(maps) + f"amix=inputs={len(maps)}:duration=first:normalize=0[out]"
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[out]", "-c:v", "copy", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", dst]      # 소리는 압축 안 함(48kHz) — 캡컷에서 확실히 읽히게
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0: raise RuntimeError("소리 넣기 실패: " + r.stderr[-300:])
    finally:
        try: os.remove(tmp)
        except OSError: pass
    return dst


def writable(dst):
    """결과 파일을 쓸 수 있는지 미리 확인. CapCut 등에서 열려 있어 못 쓰면 _2, _3 … 이름으로 바꿈 (다 굽고 나서 실패하는 일 방지)"""
    stem, ext = os.path.splitext(dst)
    for k in range(1, 30):
        cand = dst if k == 1 else f"{stem}_{k}{ext}"
        try:
            existed = os.path.exists(cand)
            with open(cand, "ab"): pass
            if not existed: os.remove(cand)
            if k > 1: say(f"※ 전에 만든 파일이 다른 프로그램(CapCut 등)에서 열려 있어서 새 이름으로 저장해요: {os.path.basename(cand)}")
            return cand
        except OSError: continue
    raise RuntimeError("결과 파일을 저장할 수 없어요. 영상이 있는 폴더에 쓰기 권한이 있는지 확인해 주세요.")


def run(src, mode, plan=None, sample=None, out=None, out_dir=None):
    if plan is None: raise RuntimeError("굽기 데이터가 없어요.")
    if sample is None:      # 가운데쯤 도장 하나가 들어가는 1분
        cts = sorted(s["ct"] for s in plan["stamps"]); mid = cts[len(cts) // 2] if cts else plan["dur"] / 2
        t0s = max(0.0, min(mid - 30.0, plan["dur"] - 60.0)); sample = (float(int(t0s)), min(60.0, plan["dur"]))
    W, H, fps, dur, has_audio = T.probe(src)
    if W <= 0 or dur <= 0: raise RuntimeError("영상을 못 읽었어요. mp4 파일이 맞는지 확인해 주세요.")
    say(f"영상: {W}x{H}, {fps:.2f}fps, {mmss(dur)}")
    if abs(dur - plan["dur"]) > 1.0:
        raise RuntimeError(f"영상 길이가 달라요 (이 파일 {mmss(dur)} / 기준 {mmss(plan['dur'])}).\n컷을 바꿨으면 라이트본을 다시 클로드에게 보내서 굽기 파일을 새로 받아야 해요.")
    if not has_audio: raise RuntimeError("영상에 소리가 없어요. 게임 소리가 켜진 상태로 내보내야 도장 시점을 찾을 수 있어요.")
    W -= W % 2; H -= H % 2
    stem = os.path.splitext(src)[0]
    if out_dir: os.makedirs(out_dir, exist_ok=True); stem = os.path.join(out_dir, os.path.basename(stem))   # 구운 파일은 작업 폴더의 구운것 칸으로
    if mode == "sample": t0, d_ = sample; dst = out or stem + "_샘플1분.mp4"
    elif mode == "clear_sample": t0, d_ = sample; dst = out or stem + f"_투명샘플_{int(t0 // 60)}분{int(t0 % 60):02d}초부터.mov"
    elif mode == "clear": t0, d_ = 0.0, None; dst = out or stem + "_투명.mov"
    elif mode == "overlay": t0, d_ = 0.0, None; dst = out or stem + "_도장만.mov"
    else: t0, d_ = 0.0, None; dst = out or stem + "_도장완료.mp4"
    dst = writable(dst)
    try:
        import shutil
        free = shutil.disk_usage(os.path.dirname(os.path.abspath(dst))).free / 1e9; need = 1.5 if mode in ("sample", "clear_sample") else (3 if mode == "clear" else 6)
        if free < need: raise RuntimeError(f"디스크에 빈 공간이 부족해요 (남은 공간 {free:.1f}GB, 필요 {need}GB쯤). 공간을 비우고 다시 실행해 주세요.")
    except OSError: pass
    A = analyse(src, plan, t0, d_, fps)
    if mode == "overlay": render_overlay(dst, A, W, H, fps)
    elif mode in ("clear", "clear_sample"): render_clear(dst, A, t0, W, H, fps)
    else: render(src, dst, A, t0, d_, W, H, fps, has_audio)
    json.dump(dict(stamps=[{k: v for k, v in s.items() if k in ("n", "start", "hit", "end", "won")} for s in A["stamps"]], cuts=A["cuts"],
                   pieces=[dict(a=p["a"], b=p["b"], start=p["start"], ev=p["ev"]) for p in A["pieces"]], t0=t0, fps=fps), open(os.path.join(HERE, "last_run.json"), "w", encoding="utf-8"), ensure_ascii=False)
    return dst, A


def main():
    try:
        src = sys.argv[1] if len(sys.argv) > 1 and os.path.exists(sys.argv[1]) else None
        if not src:
            import tkinter as tk
            from tkinter import filedialog
            r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True)
            src = filedialog.askopenfilename(title="CapCut에서 내보낸 영상 (자막·효과음 끈 것) 고르기", filetypes=[("영상", "*.mp4 *.mov"), ("전체", "*.*")]); r.destroy()
        if not src: say("영상을 고르지 않았어요."); return
        say("고른 영상:", src); say("")
        say("1 = 1분 샘플만 먼저 굽기 (7:50~8:50, 도장 3개·전환 1개·금고 화면 포함)"); say("2 = 전체 굽기"); say("3 = 도장만 투명 영상으로 만들기 (도장을 자막보다 위에 올릴 때. '도장 넣기 전' 영상을 고르세요)"); say("")
        m = sys.argv[2].strip() if len(sys.argv) > 2 else ""
        while m not in ("1", "2", "3"): m = input("번호(1, 2, 3 중 하나)를 누르고 Enter: ").strip()
        t = time.time(); dst, A = run(src, {"1": "sample", "2": "full", "3": "overlay"}[m])
        say(""); say(f"끝! {int((time.time() - t) // 60)}분 {int((time.time() - t) % 60)}초 걸림"); say("만든 파일:", dst)
        say(f"도장 {len(A['stamps'])}개" + ("" if m == "3" else f", 전환 {len(A['cuts'])}개"))
        if m == "3": say("→ CapCut에서 이 파일을 맨 위 트랙 0초에 올리세요 (크기 100% 그대로).")
        try:
            if os.name == "nt": subprocess.Popen(["explorer", "/select,", os.path.normpath(dst)])
        except Exception: pass
    except Exception as ex:
        say(""); say("문제가 생겼어요:"); say(str(ex))
        try:
            with open(os.path.join(HERE, "굽기_오류.txt"), "a", encoding="utf-8") as f: f.write(time.strftime("%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
            say("(자세한 내용은 이 폴더의 굽기_오류.txt — 이 파일을 클로드에게 보내 주세요)")
        except Exception: pass


if __name__ == "__main__":
    main()

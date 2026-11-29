# -*- coding: utf-8 -*-
"""38번 붓글씨 도장 (대표님 확정: 밝은 색 · 스택 위 · 크게)
GPT로 받은 38번 글자 세트(fonts/brush38)를 한 글자씩 이어 붙여서 어떤 금액이든 같은 글씨로 만든다.
글자 세트에 있는 글자: + - 0~9 만 억 (띄어쓰기)  — 그 외 글자(조 등)는 굵은 기본 글꼴로 대신 그림."""
import os, json, math
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "brush38")
REF_W = 1776.0            # 크기 기준 화면 폭 (형한테 보여준 시안 화면)
BASE_W_AT_REF = 200.0     # '기존 크기'에서 +645억 도장 폭 (REF_W 화면 기준)
SIZES = {"작게": 0.75, "중간": 0.875, "기존": 1.0, "크게 (대표님 확정)": 1.2}
CONFIRMED = dict(scale=1.0, pos_x=0.4167, pos_y=0.805)   # 대표님 확정값 (크게 · 스택 위)
_NAME = {"+": "plus", "-": "minus", "만": "man", "억": "eok"}
_cache = {}


def _load(name):
    if name not in _cache:
        p = os.path.join(DIR, name + ".png")
        _cache[name] = np.array(Image.open(p).convert("RGBA")).astype(np.float32) if os.path.exists(p) else None
    return _cache[name]


def _meta():
    if "meta" not in _cache:
        try: _cache["meta"] = json.load(open(os.path.join(DIR, "meta.json"), encoding="utf-8"))
        except Exception: _cache["meta"] = {"shear_0": 0.25, "shear_1": 0.225}
    return _cache["meta"]


def available():
    return os.path.isdir(DIR) and _load("g_0") is not None and _load("r_0") is not None


def _trim_x(g):
    xs = np.where(g[..., 3].max(0) > 20)[0]
    return g[:, xs.min():xs.max() + 1] if len(xs) else g


def _fallback_glyph(ch, H, color):
    """세트에 없는 글자(조 등): 굵은 글꼴로 같은 높이에 그림 (기울임은 뒤에서 같이 들어감)"""
    fp = os.path.join(os.path.dirname(DIR), "BlackHanSans-Regular.ttf")
    f = ImageFont.truetype(fp, int(H * 0.62)) if os.path.exists(fp) else ImageFont.load_default()
    im = Image.new("RGBA", (int(H * 0.9), H), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    bb = d.textbbox((0, 0), ch, font=f); d.text(((im.width - (bb[2] - bb[0])) / 2 - bb[0], H * 0.62 - bb[3]), ch, font=f, fill=color + (255,))
    return np.array(im).astype(np.float32)


def _bright(arr, c):
    a = arr.copy(); m = a[..., 3] > 0; g, l = (1.3, 12) if c == "g" else (1.12, 8)
    a[..., :3] = np.where(m[..., None], np.clip(a[..., :3] * g + l, 0, 255), a[..., :3]); return a


def amount_text(won, keep_small=False):
    """원 단위 금액 → '+1억 3751만' (만 아래 잔돈은 기본으로 뺌)"""
    v = int(won)
    if v == 0: return "0"
    sign = "-" if v < 0 else "+"; v = abs(v)
    jo, rest0 = divmod(v, 10 ** 12); eok, rest = divmod(rest0, 10 ** 8); man, won_ = divmod(rest, 10 ** 4)
    parts = []
    if jo: parts.append(f"{jo}조")
    if eok: parts.append(f"{eok}억")
    if man: parts.append(f"{man}만")
    if won_ and (keep_small or not parts): parts.append(f"{won_}")
    if not parts: parts.append("0")
    return sign + " ".join(parts)


def render_amount(text, bright=True, rise_deg=11.0):
    """금액 글자 → 기울임·밑줄까지 들어간 RGBA 이미지 (원본 해상도)"""
    neg = text.startswith("-"); c = "r" if neg else "g"
    s = _meta().get("shear_1" if neg else "shear_0", 0.25)
    color = (207, 26, 36) if neg else (23, 145, 63)
    parts = []; H = None
    sample = _load(f"{c}_0"); H = sample.shape[0]
    for ch in text:
        if ch == " ": parts.append(None); continue
        key = f"{c}_{_NAME.get(ch, ch)}"
        g = _load(key)
        if g is None:
            if ch in "+-": g = _load(f"{c}_{'minus' if neg else 'plus'}")
            if g is None: g = _fallback_glyph(ch, H, color)
        parts.append(_trim_x(g))
    trk = int(H * 0.07); sp = int(H * 0.24)
    Wd = sum((p.shape[1] + trk) if p is not None else sp for p in parts) + int(H * 0.8)
    canvas = np.zeros((H, Wd, 4), np.float32); x = int(H * 0.4)
    for p in parts:
        if p is None: x += sp; continue
        w = p.shape[1]; hh = min(H, p.shape[0]); reg = canvas[:hh, x:x + w]; a = p[:hh, ..., 3:4] / 255
        reg[..., :3] = reg[..., :3] * (1 - a) + p[:hh, ..., :3] * a; reg[..., 3:4] = np.maximum(reg[..., 3:4], p[:hh, ..., 3:4]); x += w + trk
    canvas = canvas[:, :x + int(H * 0.4)]
    canvas = cv2.resize(canvas, (max(1, int(canvas.shape[1] * 0.86)), canvas.shape[0]), interpolation=cv2.INTER_AREA)
    s = s + 0.12
    h, w = canvas.shape[:2]; pad = int(abs(s) * h) + 4; cv = np.zeros((h, w + 2 * pad, 4), np.float32); cv[:, pad:pad + w] = canvas
    M = np.float32([[1, -s, s * h / 2], [0, 1, 0]]); canvas = cv2.warpAffine(cv, M, (cv.shape[1], h), flags=cv2.INTER_LINEAR)
    xs = np.where(canvas[..., 3].max(0) > 10)[0]; canvas = canvas[:, xs.min():xs.max() + 1]; tw = canvas.shape[1]
    uls = [u for u in (_load(f"ul_{c}{k}") for k in range(3)) if u is not None]
    out_parts = canvas
    if uls:
        want = tw * 1.08; ul = min(uls, key=lambda u: abs(u.shape[1] - want)); k = want / ul.shape[1]
        ul = cv2.resize(ul, (max(1, int(ul.shape[1] * k)), max(1, int(ul.shape[0] * min(1.15, max(0.85, k))))), interpolation=cv2.INTER_AREA)
        uh = ul.shape[0]; y0 = h - int(uh * 0.22)
        out = np.zeros((y0 + uh, max(tw + int(h * 0.08), ul.shape[1]) + 2, 4), np.float32)
        out[:h, int(h * 0.08):int(h * 0.08) + tw] = canvas
        reg = out[y0:y0 + uh, 0:ul.shape[1]]; a = ul[..., 3:4] / 255
        reg[..., :3] = reg[..., :3] * (1 - a) + ul[..., :3] * a; reg[..., 3:4] = np.maximum(reg[..., 3:4], ul[..., 3:4])
        out_parts = out
    if bright: out_parts = _bright(out_parts, c)
    img = Image.fromarray(np.clip(out_parts, 0, 255).astype(np.uint8)).rotate(rise_deg, resample=Image.BICUBIC, expand=True)
    bb = img.getbbox(); return img.crop(bb) if bb else img


_BASE = {}
def _base_scale():
    """'+645억'이 기존 크기(REF_W 화면에서 폭 200px)가 되는 배율"""
    if "k" not in _BASE: _BASE["k"] = BASE_W_AT_REF / render_amount("+645억").width
    return _BASE["k"]


def make_png(won, out_path, scale=1.0, canvas_w=2342, keep_small=False, bright=True):
    """도장 PNG (투명) — canvas_w 폭 화면에 그대로(100%) 올리면 대표님 확정 크기가 되도록 픽셀 크기를 맞춤"""
    img = render_amount(amount_text(won, keep_small), bright=bright)
    k = _base_scale() * scale * (canvas_w / REF_W)
    o = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
    al = np.array(o)[..., 3]
    r = max(2, int(round(2.5 * canvas_w / 1776)))
    sh = cv2.GaussianBlur(cv2.dilate(al, np.ones((2 * r + 1, 2 * r + 1), np.uint8)).astype(np.float32), (0, 0), 1.2)   # 얇은 어두운 테두리 (테이블 위에서 잘 읽히게)
    s = Image.new("RGBA", o.size, (8, 12, 18, 0)); s.putalpha(Image.fromarray(np.clip(sh * 0.7, 0, 255).astype(np.uint8)))
    pad = r + 4; out = Image.new("RGBA", (o.width + 2 * pad, o.height + 2 * pad), (0, 0, 0, 0)); out.alpha_composite(s, (pad, pad)); out.alpha_composite(o, (pad, pad))
    out.save(out_path); return out_path


def preview_on_table(won_list, scale, pos_x, pos_y, out_path, width=900):
    """설정 화면용: 샘플 게임 화면 위에 도장을 실제 크기·위치로 올린 그림"""
    bg = Image.open(os.path.join(DIR, "sample_table.jpg")).convert("RGBA"); W, H = bg.size
    tiles = []
    for won in won_list:
        tmp = out_path + f".{len(tiles)}.png"; make_png(won, tmp, scale=scale, canvas_w=W)
        st = Image.open(tmp).convert("RGBA"); im = bg.copy()
        im.alpha_composite(st, (int(pos_x * W - st.width / 2), int(pos_y * H - st.height / 2))); tiles.append(im)
        try: os.remove(tmp)
        except Exception: pass
    th = int(width * H / W / 1.0); full = tiles[0].resize((width, th), Image.LANCZOS)
    crop_box = (int(W * 0.24), int(H * 0.57), int(W * 0.62), int(H * 0.93))
    zooms = [t.crop(crop_box).resize((width // 2, int((width // 2) * (crop_box[3] - crop_box[1]) / (crop_box[2] - crop_box[0]))), Image.LANCZOS) for t in tiles[:2]]
    out = Image.new("RGB", (width, th + zooms[0].height + 6), (30, 36, 50))
    out.paste(full.convert("RGB"), (0, 0)); x = 0
    for z in zooms: out.paste(z.convert("RGB"), (x, th + 6)); x += width // 2
    out.save(out_path); return out_path

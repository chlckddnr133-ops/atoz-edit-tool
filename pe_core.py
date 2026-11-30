"""포커 에디터 공용 모듈: 설정·경로·금액·OCR·ffmpeg·도장"""
import os, sys, re, json, shutil, subprocess, datetime, time
import numpy as np
import cv2

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(APP_DIR, "settings.json")
LOG_PATH = os.path.join(APP_DIR, "로그.txt")
TESSDATA = os.path.join(APP_DIR, "tessdata")
FONT_DIR = os.path.join(APP_DIR, "fonts")
VERSION = "포커 에디터 1.1 (38번 도장 · 전환 5종)"
UNIT = {"조": 10 ** 8, "억": 10 ** 4, "만": 1}

try:
    import pytesseract
    if os.name == "nt":
        for p in [r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]:
            if os.path.exists(p):
                pytesseract.pytesseract.tesseract_cmd = p; break
except ImportError:
    pytesseract = None


# ---------------- 로그 ----------------
def log(msg):
    line = f"[{datetime.datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    return line


# ---------------- 경로 (한글/공백 안전) ----------------
def safe_path(p):
    if os.name != "nt" or p.isascii():
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.kernel32.GetShortPathNameW(p, buf, 512):
            return buf.value
    except Exception:
        pass
    return p


def ascii_copy(src, name):
    if os.name != "nt" or src.isascii():
        return src
    import tempfile
    dst = os.path.join(tempfile.gettempdir(), name)
    try:
        if os.path.isdir(src):
            if not os.path.isdir(dst): shutil.copytree(src, dst)
        elif not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copy2(src, dst)
        return dst
    except Exception:
        return src


def imread_u(p):
    try:
        return cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def imwrite_u(p, img):
    ok, buf = cv2.imencode(os.path.splitext(p)[1] or ".png", img)
    if ok: buf.tofile(p)
    return ok


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|]', "_", str(s)).strip() or "이름없음"


def project_dir(base, name, reuse=True):
    """오늘 날짜_이름 폴더. 같은 날 같은 이름이면 그 폴더를 그대로 다시 씀 (새 _2 폴더 안 만듦 → 기록·클립 안 흩어짐)"""
    d = datetime.date.today().strftime("%m%d") + "_" + safe_name(name)
    p = os.path.join(base, d)
    if not reuse:
        k = 2
        while os.path.exists(p): p = os.path.join(base, f"{d}_{k}"); k += 1
    for sub in ("영상", "도장", "메모", "자막", "자막용데이터"):
        os.makedirs(os.path.join(p, sub), exist_ok=True)
    return p


def find_project_for_video(base, video):
    """이 영상으로 전에 만든 프로젝트가 있으면 그 폴더 (기록.json의 video 경로 비교)"""
    try:
        v = os.path.abspath(video)
        for fn in sorted(os.listdir(base), reverse=True):
            rec = os.path.join(base, fn, "기록.json")
            if os.path.exists(rec):
                try:
                    d = json.load(open(rec, encoding="utf-8"))
                    if os.path.abspath(d.get("video", "")) == v: return os.path.join(base, fn)
                except Exception: pass
    except Exception: pass
    return None


def _desktop_dir():
    """진짜 바탕화면 경로 (OneDrive로 옮겨진 '바탕 화면'도 잡음)"""
    if os.name == "nt":
        try:
            import ctypes, ctypes.wintypes
            buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value: return buf.value   # CSIDL_DESKTOPDIRECTORY
        except Exception: pass
    for cand in (os.path.join(os.path.expanduser("~"), "Desktop"), os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop"), os.path.join(os.path.expanduser("~"), "OneDrive", "바탕 화면")):
        if os.path.isdir(cand): return cand
    return os.path.join(os.path.expanduser("~"), "Desktop")


# ---------------- 설정 ----------------
DEFAULTS = dict(
    projects_root=os.path.join(_desktop_dir(), "포커프로젝트"),
    pre_roll=3.0, post_roll=4.0, target_sec=300,
    stamp=dict(style="brush38", scale=1.0, pos_x=0.4167, pos_y=0.805, canvas_w=2342, canvas_h=1080, keep_small=False,
               win_color="#17913f", lose_color="#cf1a24", main_text="", rough_text=False, size=800, bg_color="#161D2C", hold=4.0),
    regions={},            # "1920x1080": {"hole":[x,y,w,h], "stack":[x,y,w,h], "board":[...]}
    rank_templates={},     # "1920x1080": {"A": [[...]], ...}  (20x28 이진 템플릿)
    last_start_money="",
    auto_result=False,
    _ver=1,
)


def load_settings():
    s = json.loads(json.dumps(DEFAULTS))
    if os.path.exists(SETTINGS):
        try:
            s.update(json.load(open(SETTINGS, encoding="utf-8")))
        except Exception as ex:
            log("설정 읽기 실패: " + str(ex))
    # 1.1: 도장은 38번 붓글씨 하나만 → 예전 설정이 남아 있어도 새 값으로 맞춤 (없는 칸은 기본값으로 채움)
    st = s.get("stamp") or {}
    for k_, v_ in DEFAULTS["stamp"].items(): st.setdefault(k_, v_)
    if abs(float(st.get("scale", 1.0)) - 1.2) < 1e-6 or abs(float(st.get("scale", 1.0)) - 1.1) < 1e-6: st["scale"] = 1.0          # 1.1: 도장 크기 확정값 120% → 110%
    if st.get("style") != "brush38":
        st["style"] = "brush38"; st["scale"] = DEFAULTS["stamp"]["scale"]; st["pos_x"] = DEFAULTS["stamp"]["pos_x"]; st["pos_y"] = DEFAULTS["stamp"]["pos_y"]
    s["stamp"] = st
    return s


def save_settings(s):
    tmp = SETTINGS + ".tmp"
    json.dump(s, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, SETTINGS)


# ---------------- 금액 ----------------
# 내부 단위 = 1(원/칩). 표시·입력 모드: "hangame"(억 기준, 맨숫자=억) / "atoz"(만 기준, 맨숫자=원)
MONEY_MODE = {"mode": "atoz"}            # 1.1: 아토즈만 씀 → 기본값 아토즈(만)
UNITS = {"조": 10 ** 12, "억": 10 ** 8, "만": 10 ** 4}


def set_money_mode(mode): MONEY_MODE["mode"] = "atoz" if mode == "atoz" else "hangame"


def parse_money(s, mode=None):
    """'2조 5122억 5280만' / '20만 4962' / '+1만 4000' / '-2,000' / '25122'(한게임=억) 등 → 원 단위 int"""
    mode = mode or MONEY_MODE["mode"]
    s = str(s).replace(",", "").replace(" ", "").replace("원", "").replace("칩", "")
    if not s: raise ValueError("빈 값")
    sign = -1 if s.startswith("-") else 1; s = s.lstrip("+-")
    s = re.sub(r"(?<=\d)(역|어|엌|웍|악)", "억", s); s = re.sub(r"(?<=\d)(연|인|얀|민|먼|밍)", "만", s); s = re.sub(r"(?<=\d)(죠|초|쵸)", "조", s)
    if re.fullmatch(r"\d+(\.\d+)?", s):
        v = float(s); return sign * int(round(v * (10 ** 8 if mode == "hangame" else 1)))
    tot, found, rest = 0, False, s
    for m in re.finditer(r"(\d+(?:\.\d+)?)(조|억|만)", s):
        tot += float(m.group(1)) * UNITS[m.group(2)]; found = True
    rest = re.sub(r"\d+(?:\.\d+)?(조|억|만)", "", s)
    if re.fullmatch(r"\d+", rest): tot += int(rest); found = True      # 단위 뒤 끝자리 ('20만 4962'의 4962)
    elif rest and not found: raise ValueError("금액 형식 아님: " + s)
    if not found: raise ValueError("금액 형식 아님: " + s)
    return sign * int(round(tot))


def fmt_money(v, plus=True, mode=None, full=False, coarse=False):
    """원 → 표시. 한게임: '2조5122억' / '+140억' (억 아래는 생략). 아토즈: '20만 4962' / '+1만 4000' / '-2,000'"""
    if v is None: return "?"
    mode = mode or MONEY_MODE["mode"]
    sign = "-" if v < 0 else ("+" if (v > 0 and plus) else ""); v = abs(int(v))
    if mode == "hangame" and not full:
        jo, rest = divmod(v, 10 ** 12); eok = rest // 10 ** 8
        if jo and eok: body = f"{jo}조{eok}억"
        elif jo: body = f"{jo}조"
        elif eok: body = f"{eok}억"
        else: body = f"{rest // 10 ** 4}만" if rest >= 10 ** 4 else "0"
        return sign + body
    parts = []; jo, rest = divmod(v, 10 ** 12); eok, rest = divmod(rest, 10 ** 8); man, won = divmod(rest, 10 ** 4)
    if coarse and v >= 10 ** 4: won = 0                                   # 파일명용: 만 밑 잔돈은 뺌
    if jo: parts.append(f"{jo}조")
    if eok: parts.append(f"{eok}억")
    if man: parts.append(f"{man}만")
    if won or not parts: parts.append(f"{won}")
    return sign + " ".join(parts)


def fmt_eok(man_or_won, plus=True):
    """(호환) 예전 이름 — 이제 원 단위 입력"""
    return fmt_money(man_or_won, plus)


def fmt_t(sec):
    sec = max(0, int(sec)); return f"{sec//3600}:{sec%3600//60:02d}:{sec%60:02d}" if sec >= 3600 else f"{sec//60:02d}:{sec%60:02d}"


# ---------------- OCR: 스택 ----------------
def ensure_korean():
    os.makedirs(TESSDATA, exist_ok=True)
    p = os.path.join(TESSDATA, "kor.traineddata")
    if not os.path.exists(p) or os.path.getsize(p) < 100000:
        import urllib.request
        urllib.request.urlretrieve("https://github.com/tesseract-ocr/tessdata_fast/raw/main/kor.traineddata", p)


def _fix_units(txt):
    t = txt.replace(" ", "").replace(",", "")
    t = re.sub(r"(?<=\d)(역|어|엌|웍|악)", "억", t); t = re.sub(r"(?<=\d)(연|인|얀|민|먼|밍)", "만", t); t = re.sub(r"(?<=\d)(죠|초|쵸)", "조", t)
    return t


def ocr_money(img):
    """(값, 읽은 글자) — 검증된 방식: 전처리 4종 × psm 2종으로 읽고, 단위가 가장 잘 잡힌 결과"""
    if pytesseract is None or img is None or img.size == 0:
        return None, ""
    os.environ["TESSDATA_PREFIX"] = ascii_copy(TESSDATA, "pe_tessdata")
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    scale = max(3, int(100 / max(1, g.shape[0])))
    g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    if th.mean() < 127: th = 255 - th
    inv = 255 - g if g.mean() < 110 else g
    ad = cv2.adaptiveThreshold(cv2.GaussianBlur(g, (3, 3), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10)
    cands = [("gray", g), ("otsu", th), ("inv", inv), ("adapt", ad)]
    results, raws = [], []
    for name, im in cands:
        for psm in ("7", "6"):
            try:
                txt = pytesseract.image_to_string(im, lang="kor", config=f"--psm {psm} -c preserve_interword_spaces=1").strip()
            except Exception as ex:
                log("OCR 오류: " + str(ex)); continue
            if not txt: continue
            raws.append(txt); fixed = _fix_units(txt)
            try: v = parse_money(fixed)
            except ValueError: continue
            n = len(re.findall(r"\d+(조|억|만)", fixed)) + (1 if re.search(r"(조|억|만)\s*\d+$", fixed) else 0)
            results.append((n, v, txt))
    if not results:
        return None, " / ".join(dict.fromkeys(raws))[:80]
    # 단위 수가 많은 것 우선, 같은 값이 여러 번 나오면 그것 우선
    from collections import Counter
    cnt = Counter(v for _, v, _ in results); best = max(results, key=lambda r: (r[0], cnt[r[1]]))
    return best[1], best[2]


def ocr_money_at(video, t, box, frames=3):
    """시각 t 근처 프레임 여러 장 읽어서 다수결 (움직임·깜빡임 대응)"""
    x, y, w, h = box; vals, raw = [], ""
    for dt in [0.0, 0.25, -0.25][:frames]:
        fr = grab_frame(video, max(0.0, t + dt))
        if fr is None: continue
        v, r = ocr_money(fr[y:y + h, x:x + w])
        if v: vals.append(v); raw = raw or r
    if not vals: return None, raw
    from collections import Counter
    v, n = Counter(vals).most_common(1)[0]
    return (v if n >= 2 or len(vals) == 1 else sorted(vals)[len(vals) // 2]), raw


# ---------------- OCR: 홀카드 (글자 인식 + 외운 모양) ----------------
RANKS = ["A", "K", "Q", "J", "10", "9", "8", "7", "6", "5", "4", "3", "2"]


def _rank_glyph(img):
    """카드 좌상단 영역 → 글자 이진 이미지(20x28). 없으면 None"""
    if img is None or img.size == 0: return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    if th.mean() < 8 or th.mean() > 200: return None            # 거의 빈 칸이거나 꽉 찬 칸 → 글자 없음
    n, lab, stats, _ = cv2.connectedComponentsWithStats(th)
    boxes = [s for s in stats[1:] if s[4] > max(15, th.size * 0.03)]
    if not boxes: return None
    boxes = sorted(boxes, key=lambda s: -s[4])[:2]           # 큰 덩어리 둘(10은 두 글자)
    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes); x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
    return cv2.resize(th[y0:y1, x0:x1], (20, 28), interpolation=cv2.INTER_AREA)


def tighten_glyph_box(frame, box):
    """대충 잡은 영역 안에서 가장 큰 어두운 글자 덩어리를 찾아 그 둘레로 조임 (여백 3px)"""
    x, y, w, h = box; crop = frame[y:y + h, x:x + w]
    if crop.size == 0: return box
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY); th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    n, lab, stats, _ = cv2.connectedComponentsWithStats(th)
    comps = [s for s in stats[1:] if s[4] > 20 and s[3] < h * 0.9 and s[2] < w * 0.9]
    if not comps: return box
    top = min(c[1] for c in comps)                      # 카드에서 숫자는 무늬보다 위에 있음 → 제일 위쪽 덩어리들
    cand = [c for c in comps if c[1] < top + max(4, h * 0.25)]
    big = min(cand, key=lambda s: s[0])                 # 그중 제일 왼쪽 (숫자가 무늬보다 왼쪽)
    group = [c for c in cand if abs(c[1] - big[1]) < big[3] * 0.6 and abs(c[0] - big[0]) < big[2] * 1.3 and abs(c[3] - big[3]) < big[3] * 0.4]   # 10의 1+0 (바로 옆, 높이 비슷)
    x0 = min(c[0] for c in group); y0 = min(c[1] for c in group); x1 = max(c[0] + c[2] for c in group); y1 = max(c[1] + c[3] for c in group)
    return [int(max(0, x + x0 - 3)), int(max(0, y + y0 - 3)), int((x1 - x0) + 6), int((y1 - y0) + 6)]


def split_hole_cards(frame, box):
    """홀카드 두 장을 넉넉히 감싼 박스 → 두 카드의 랭크 글자 박스.
    1) 박스 안에서 밝은(카드) 영역을 찾고 2) 그 위쪽 띠에서 어두운 글자 덩어리를 왼쪽부터 → 1번째=왼쪽 카드 랭크, 2번째=오른쪽 카드 랭크
    (무늬는 글자보다 작거나 아래라 높이로 거름, '10'은 1+0 묶음)"""
    x, y, w, h = [int(v) for v in box]; crop = frame[y:y + h, x:x + w]
    if crop.size == 0: return [x, y, 8, 8], [x + 8, y, 8, 8]
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    bright = (g > 170).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(bright)
    cards = [s for s in st[1:] if s[4] > 0.05 * w * h]
    if not cards: return [x, y, 8, 8], [x + 8, y, 8, 8]
    cx0 = min(s[0] for s in cards); cy0 = min(s[1] for s in cards); cx1 = max(s[0] + s[2] for s in cards); cy1 = max(s[1] + s[3] for s in cards)
    band = g[cy0:cy0 + max(6, int((cy1 - cy0) * 0.42)), cx0:cx1]
    th = cv2.threshold(band, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(th)
    comps = [s for s in st2[1:] if s[4] > 12 and s[3] >= 6 and s[2] < band.shape[1] * 0.5]
    if not comps: return [x + cx0, y + cy0, 8, 8], [x + cx0 + 8, y + cy0, 8, 8]
    hmax = max(s[3] for s in comps)
    comps = [s for s in comps if s[3] >= hmax * 0.7]       # 랭크 글자 높이 기준 (무늬·점 제거)
    comps.sort(key=lambda s: s[0])
    groups = []
    for s in comps:
        if groups and s[0] - (groups[-1][0] + groups[-1][2]) < groups[-1][3] * 0.35 and abs(s[1] - groups[-1][1]) < groups[-1][3] * 0.4:   # '1'+'0'
            gx, gy, gw, gh = groups[-1]; groups[-1] = [min(gx, s[0]), min(gy, s[1]), max(gx + gw, s[0] + s[2]) - min(gx, s[0]), max(gy + gh, s[1] + s[3]) - min(gy, s[1])]
        else:
            groups.append([int(s[0]), int(s[1]), int(s[2]), int(s[3])])
    def tobox(gr): return [int(x + cx0 + gr[0] - 3), int(y + cy0 + gr[1] - 3), int(gr[2] + 6), int(gr[3] + 6)]
    b1 = tobox(groups[0]); b2 = tobox(groups[1]) if len(groups) > 1 else [b1[0] + b1[2] + 4, b1[1], b1[2], b1[3]]
    return b1, b2


def C_tighten(frame, box): return tighten_glyph_box(frame, box)


def _card_color(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    red = (((hsv[..., 0] < 10) | (hsv[..., 0] > 160)) & (hsv[..., 1] > 90)).sum()
    black = ((hsv[..., 2] < 80) & (hsv[..., 1] < 90)).sum()
    return "red" if red > black else "black"


def ocr_rank(crop):
    """카드 랭크 글자 하나 읽기: 어두운 테두리 제거 → 확대·여백·여러 psm/배율로 읽어 다수결 → (랭크, 확신 0~1)"""
    if pytesseract is None or crop is None or crop.size == 0: return "?", 0.0
    from collections import Counter
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # 1) 카드 바깥 어두운 테두리 잘라내기 (밝은 영역의 바운딩 박스)
    ys, xs = np.where(g > 150)
    if len(xs) > 10:
        g = g[max(0, ys.min() - 1):ys.max() + 2, max(0, xs.min() - 1):xs.max() + 2]
    if g.size < 30: return "?", 0.0
    votes = Counter(); total = 0
    for scale in (4, 6, 10):
        big = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        th = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        if th.mean() < 127: th = 255 - th                 # 글자 검정 / 배경 흰색으로
        th = cv2.copyMakeBorder(th, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        for psm in (10, 8, 13):
            total += 1
            try:
                t = pytesseract.image_to_string(th, lang="eng", config=f"--psm {psm} -c tessedit_char_whitelist=AKQJ10923456789").strip().replace(" ", "")
            except Exception:
                continue
            if t in ("1O", "IO", "l0", "I0"): t = "10"
            if t in ("0", "O", "Q0"): t = "Q"
            if t in RANKS: votes[t] += 1
    if not votes: return "?", 0.0
    r, n = votes.most_common(1)[0]
    others = sum(v for k, v in votes.items() if k != r)
    conf = n / total
    if others == 0 and n >= 2: conf = max(conf, 0.6)      # 읽힌 건 전부 같은 글자면 믿음
    return r, conf


_BUILTIN_TPL = None


def builtin_templates():
    """프로그램에 내장된 카드 글자 모양 (한게임·아토즈 캡처에서 뽑아둔 것). 사용자가 고친 모양과 합쳐서 씀"""
    global _BUILTIN_TPL
    if _BUILTIN_TPL is None:
        p = os.path.join(FONT_DIR, "rank_templates_builtin.json")
        try: _BUILTIN_TPL = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
        except Exception: _BUILTIN_TPL = {}
    return _BUILTIN_TPL


def merged_templates(user_tpl):
    out = {k: list(v) for k, v in builtin_templates().items()}
    for k, v in (user_tpl or {}).items():
        v = v if (isinstance(v, list) and v and isinstance(v[0][0], list)) else [v]
        out.setdefault(k, []).extend(v)
    return out


def read_hole_cards(frame, boxes, templates):
    """boxes: {"c1","c2"} 각 카드의 랭크 글자 영역. 글자 OCR(다수결) + 외운 모양 보조.
    반환: (텍스트 'AK', 수딧 여부, [(rank, conf), ...], glyphs)"""
    out, glyphs, colors = [], [], []
    for key in ("c1", "c2"):
        b = boxes.get(key)
        if not b: out.append(("?", 0.0)); glyphs.append(None); colors.append(None); continue
        x, y, w, h = b; crop = frame[y:y + h, x:x + w]
        glyph = _rank_glyph(crop); glyphs.append(glyph); colors.append(_card_color(crop) if crop.size else None)
        rank, conf = ocr_rank(crop)
        # 외운 모양이 있으면 비교해서 보정 (OCR이 약할 때)
        templates = merged_templates(templates)
        if glyph is not None and templates:
            scores = []
            for r, tl in templates.items():
                tl = tl if (isinstance(tl, list) and tl and isinstance(tl[0][0], list)) else [tl]
                best_r = 0.0
                for t in tl:
                    t = np.array(t, np.uint8)
                    if t.shape != glyph.shape: continue
                    sc = float(cv2.matchTemplate(glyph.astype(np.float32), t.astype(np.float32), cv2.TM_CCOEFF_NORMED)[0][0])
                    if not np.isnan(sc): best_r = max(best_r, sc)
                scores.append((best_r, r))
            scores.sort(reverse=True)
            if scores and scores[0][0] >= 0.85 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.08):
                if conf < 0.75 or scores[0][1] == rank: rank, conf = scores[0][1], max(conf, scores[0][0])
        if conf < 0.4: rank = "?"
        out.append((rank, conf))
    suited = None
    if colors[0] and colors[1] and colors[0] != colors[1]: suited = False
    text = "".join(r for r, _ in out)
    return text, suited, out, glyphs


def learn_rank(settings, res_key, rank, glyph):
    """랭크당 템플릿 최대 4장 보관 (살짝 다른 모양도 커버)"""
    if glyph is None: return
    d = settings.setdefault("rank_templates", {}).setdefault(res_key, {})
    cur = d.get(rank, [])
    if cur and not (isinstance(cur[0][0], list)): cur = [cur]
    cur.append(glyph.tolist()); d[rank] = cur[-4:]


# ---------------- ffmpeg ----------------
def ffmpeg_ok(): return shutil.which("ffmpeg") is not None


def video_info(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                          "-of", "json", path], capture_output=True, text=True).stdout
    try:
        j = json.loads(out); st = j["streams"][0]; num, den = st["r_frame_rate"].split("/")
        return dict(w=int(st["width"]), h=int(st["height"]), fps=float(num) / float(den or 1), dur=float(j["format"]["duration"]))
    except Exception:
        return dict(w=0, h=0, fps=30.0, dur=0.0)


def cut_clip(video, start, end, out, pre=0.0, post=0.0):
    a = max(0.0, start - pre); d = max(0.5, end + post - a)
    r = subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", safe_path(video),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-movflags", "+faststart", out],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0: raise RuntimeError(r.stderr.strip()[-400:])
    got = video_info(out)["dur"]
    return got


def grab_frame(video, t):
    """시각 t의 정확한 프레임 (ffmpeg 정밀 탐색 — OpenCV는 앞 키프레임으로 가버려서 몇 초 틀림)"""
    t = max(0.0, float(t))
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", safe_path(video), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, timeout=20)
        if r.returncode == 0 and r.stdout:
            fr = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
            if fr is not None: return fr
    except Exception as ex:
        log("ffmpeg 프레임 추출 실패: " + str(ex))
    cap = cv2.VideoCapture(safe_path(video)); cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000); ok, fr = cap.read(); cap.release()
    return fr if ok else None


# ---------------- 도장 ----------------
STAMP_STYLES = {
    "brush38": "38번 붓글씨 (대표님 확정 · 밝은 색 · 스택 위 · 크게)",
}


def _font(px, weight="Black"):
    from PIL import ImageFont
    p = os.path.join(FONT_DIR, "NotoSansKR-Black.ttf")
    if os.path.exists(p):
        f = ImageFont.truetype(p, px)
        try: f.set_variation_by_name(weight)
        except Exception: pass
        return f
    for fn in ("BlackHanSans-Regular.ttf", "Gaegu-Bold.ttf"):
        q = os.path.join(FONT_DIR, fn)
        if os.path.exists(q): return ImageFont.truetype(q, px)
    return ImageFont.load_default()


def make_stamp(amount_man, out_path, style="brush38", main_text="", rough_text=False, size=800, win_color="#17913f", lose_color="#cf1a24", bg_color="#161D2C",
               scale=1.2, canvas_w=2342, keep_small=False):
    """(1.1) 도장은 38번 붓글씨 하나. 금액(원) → 투명 PNG, canvas_w 폭 화면에 100%로 올리면 확정 크기"""
    import pe_brush38
    if pe_brush38.available():
        return pe_brush38.make_png(amount_man, out_path, scale=scale, canvas_w=canvas_w, keep_small=keep_small)
    log("38번 글자 세트(fonts/brush38)가 없어서 예전 도장으로 대신 만듦")
    return _make_stamp_old(amount_man, out_path, "stamp_double", main_text, rough_text, size, win_color, lose_color, bg_color)


def _make_stamp_old(amount_man, out_path, style="band_gpt_fill", main_text="", rough_text=False, size=800, win_color="#17913f", lose_color="#cf1a24", bg_color="#161D2C"):
    """금액(만 단위 int) → 투명 PNG. 승(+) 초록 / 패(-) 빨강 / 0 회색. 도장 느낌(테두리·기울임)은 살리고 얼룩은 없음, 글자는 크고 또렷"""
    from PIL import Image, ImageDraw, ImageFilter
    S = size; win = amount_man > 0
    col = win_color if win else (lose_color if amount_man < 0 else "#6b6b6b")
    rgb = tuple(int(col.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)); colA = rgb + (255,); white = (255, 255, 255, 255)
    amount = fmt_eok(amount_man) if amount_man else "0"
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(img); C = S // 2

    def fit(text, max_w, start):
        px = start
        while px > 12:
            f = _font(px); bb = d.textbbox((0, 0), text, font=f)
            if bb[2] - bb[0] <= max_w: return f
            px -= 4
        return _font(12)

    def draw_text(text, cy, f, fill, stroke=0, stroke_fill=None):
        bb = d.textbbox((0, 0), text, font=f, stroke_width=stroke); w, h = bb[2] - bb[0], bb[3] - bb[1]
        d.text((C - w // 2 - bb[0], cy - h // 2 - bb[1]), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)

    f = fit(amount, S * 0.68, S // 4); bb = d.textbbox((0, 0), amount, font=f); tw, th = bb[2] - bb[0], bb[3] - bb[1]
    padx, pady = int(S * 0.075), int(S * 0.06); x0, y0, x1, y1 = C - tw // 2 - padx, C - th // 2 - pady, C + tw // 2 + padx, C + th // 2 + pady
    lw = max(8, S // 36); r = S // 36
    tilt = -7 if win else 7
    if style in ("ring_hollow", "ring_table", "ring_table_box"):
        # 바깥 굵은 링 + 안쪽 얇은 링 + 가로 띠(테두리 선만) + 띠 안 큰 글자(같은 색). 채움 없음, 살짝 거친 잉크
        from PIL import ImageFont as _IFt, ImageFilter as _IF
        R = int(S * 0.44); lw_o = int(S * 0.045); d.ellipse([C - R, C - R, C + R, C + R], outline=colA, width=lw_o)
        R2 = int(R - lw_o - S * 0.02); d.ellipse([C - R2, C - R2, C + R2, C + R2], outline=colA, width=max(3, S // 110))
        fp = os.path.join(FONT_DIR, "BlackHanSans-Regular.ttf")
        def fitb(text, max_w, start):
            px = start
            while px > 12:
                ff = _IFt.truetype(fp, px) if os.path.exists(fp) else _font(px); bb = d.textbbox((0, 0), text, font=ff)
                if bb[2] - bb[0] <= max_w: return ff
                px -= 4
            return _font(12)
        fb = fitb(amount, S * 0.80, S // 3); bb = d.textbbox((0, 0), amount, font=fb); tw2, th2 = bb[2] - bb[0], bb[3] - bb[1]
        bh = int(th2 * 1.5); bw = int(S * 0.98); x0, y0, x1, y1 = C - bw // 2, C - bh // 2, C + bw // 2, C + bh // 2
        # 띠: 링 안쪽은 비우고 테두리 선만 (링과 겹치는 부분은 링 선을 지워 띠가 앞에 보이게)
        lwb = max(5, S // 80)
        if style == "ring_hollow":
            d.rectangle([x0, y0, x1, y1], fill=colA); tcol = white                      # 색 띠 + 흰 글자
        else:
            bgc = tuple(int(bg_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
            d.rectangle([x0, y0, x1, y1], fill=bgc); tcol = colA                         # 테이블색 띠 + 색 글자
            d.rectangle([x0, y0, x1, y0 + lwb], fill=colA); d.rectangle([x0, y1 - lwb, x1, y1], fill=colA)   # 위아래 색 선
            if style == "ring_table_box":
                d.rectangle([x0, y0, x0 + lwb, y1], fill=colA); d.rectangle([x1 - lwb, y0, x1, y1], fill=colA)   # 양옆 세로선
        txt = Image.new("RGBA", (S, S), (0, 0, 0, 0)); td = ImageDraw.Draw(txt)
        td.text((C - tw2 // 2 - bb[0], C - th2 // 2 - bb[1]), amount, font=fb, fill=tcol)
        import random as _rnd; rnd = _rnd.Random(21)
        tA = np.array(txt.split()[3], np.int16); edge = np.array(txt.split()[3].filter(_IF.FIND_EDGES), np.int16) > 20
        noise = np.zeros_like(tA)
        for _ in range(int(S * 0.9)):
            x, y = int(rnd.random() * S), int(rnd.random() * S); rr = int(1 + rnd.random() * 2)
            noise[max(0, y - rr):y + rr, max(0, x - rr):x + rr] = int(255 * (0.5 + rnd.random() * 0.5))
        tA = np.where(edge, np.clip(tA - noise, 0, 255), tA); txt.putalpha(Image.fromarray(tA.astype(np.uint8)))
        img.alpha_composite(txt); d = ImageDraw.Draw(img); tilt = -10 if win else 10
    elif style in ("band_gpt_fill", "band_gpt_clear", "band_gpt_box"):
        # 지피티 띠 도장 그대로: 지피티 그림에서 뽑은 테두리 선(템플릿) + 안 채움 + 같은 느낌의 글자
        from PIL import ImageFilter as _IF
        tpl_p = os.path.join(FONT_DIR, "band_frame.png")
        tpl = Image.open(tpl_p).convert("RGBA") if os.path.exists(tpl_p) else None
        bw = int(S * 0.92); bh = int(bw * (tpl.height / tpl.width)) if tpl else int(bw * 0.42)
        x0, y0, x1, y1 = C - bw // 2, C - bh // 2, C + bw // 2, C + bh // 2
        if style in ("band_gpt_fill", "band_gpt_box"):
            bg = tuple(int(bg_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)); d.rectangle([x0, y0 + int(bh * 0.06), x1, y1 - int(bh * 0.06)], fill=bg + (255,))
        if tpl is not None:
            fr = tpl.resize((bw, bh), Image.LANCZOS); arr = np.array(fr); arr[..., 0], arr[..., 1], arr[..., 2] = rgb      # 선 색을 승/패 색으로
            img.alpha_composite(Image.fromarray(arr), (x0, y0)); d = ImageDraw.Draw(img)
        else:
            d.rectangle([x0, y0, x1, y1], outline=colA, width=max(6, S // 60))
        if style == "band_gpt_box":
            lwv = max(8, S // 55); d.rectangle([x0, y0 + int(bh * 0.06), x0 + lwv, y1 - int(bh * 0.06)], fill=colA); d.rectangle([x1 - lwv, y0 + int(bh * 0.06), x1, y1 - int(bh * 0.06)], fill=colA)
        # 글자: 두꺼운 고딕(블랙한산스) + 잉크 번짐
        from PIL import ImageFont as _IFt
        fp = os.path.join(FONT_DIR, "BlackHanSans-Regular.ttf")
        def fitb(text, max_w, start):
            px = start
            while px > 12:
                ff = _IFt.truetype(fp, px) if os.path.exists(fp) else _font(px); bb = d.textbbox((0, 0), text, font=ff)
                if bb[2] - bb[0] <= max_w: return ff
                px -= 4
            return _font(12)
        fb = fitb(amount, bw * 0.86, S // 3); bb = d.textbbox((0, 0), amount, font=fb); tw2, th2 = bb[2] - bb[0], bb[3] - bb[1]
        txt = Image.new("RGBA", (S, S), (0, 0, 0, 0)); td = ImageDraw.Draw(txt)
        td.text((C - tw2 // 2 - bb[0], C - th2 // 2 - bb[1] + int(bh * 0.02)), amount, font=fb, fill=colA)
        # 잉크 질감: 글자 가장자리만 살짝 거칠게 (안쪽 구멍 없음)
        import random as _rnd; rnd = _rnd.Random(21)
        tA = np.array(txt.split()[3], np.int16); edge = np.array(txt.split()[3].filter(_IF.FIND_EDGES), np.int16) > 20
        noise = np.zeros_like(tA)
        for _ in range(int(S * 0.9)):
            x, y = int(rnd.random() * S), int(rnd.random() * S); rr = int(1 + rnd.random() * 2)
            noise[max(0, y - rr):y + rr, max(0, x - rr):x + rr] = int(255 * (0.5 + rnd.random() * 0.5))
        tA = np.where(edge, np.clip(tA - noise, 0, 255), tA); txt.putalpha(Image.fromarray(tA.astype(np.uint8)))
        img.alpha_composite(txt); d = ImageDraw.Draw(img); tilt = -12 if win else 12
    elif style == "band_rect":
        # 스택 글자 줄 크기의 가로 띠: 색 바탕 + 안쪽 얇은 흰 선 + 흰 글자, 기울임 없음
        fb = fit(amount, S * 0.84, S // 4); bb = d.textbbox((0, 0), amount, font=fb); bw, bh = int((bb[2] - bb[0]) * 1.22), int((bb[3] - bb[1]) * 2.1)   # 이름+스택 두 줄 높이
        x0, y0, x1, y1 = C - bw // 2, C - bh // 2, C + bw // 2, C + bh // 2
        d.rounded_rectangle([x0, y0, x1, y1], radius=S // 60, fill=colA); g = max(3, S // 110)
        d.rounded_rectangle([x0 + g * 2, y0 + g * 2, x1 - g * 2, y1 - g * 2], radius=S // 90, outline=white, width=g)
        draw_text(amount, C, fb, white); tilt = 0
    elif style == "ring_band":
        # 바깥 굵은 링 + 안쪽 얇은 링 + 가로 띠(색) 위에 흰 글자, 링에만 살짝 거친 질감
        R = int(S * 0.44); d.ellipse([C - R, C - R, C + R, C + R], outline=colA, width=int(S * 0.045))
        R2 = int(S * 0.36); d.ellipse([C - R2, C - R2, C + R2, C + R2], outline=colA, width=int(S * 0.016))
        import random as _rnd; rnd = _rnd.Random(11)
        hole = Image.new("L", (S, S), 0); hd = ImageDraw.Draw(hole)
        for _ in range(int(S * 1.2)):
            x, y, rr = rnd.random() * S, rnd.random() * S, 1 + rnd.random() * 4; hd.ellipse([x - rr, y - rr, x + rr, y + rr], fill=int(255 * (0.25 + rnd.random() * 0.45)))
        a = np.array(img.split()[3], np.int16); a = np.clip(a - np.array(hole, np.int16), 0, 255).astype(np.uint8); img.putalpha(Image.fromarray(a)); d = ImageDraw.Draw(img)
        fb = fit(amount, S * 0.78, S // 4); bbb = d.textbbox((0, 0), amount, font=fb); bw, bh = bbb[2] - bbb[0], bbb[3] - bbb[1]
        band_h = int(bh * 1.35); d.rectangle([C - S * 0.47, C - band_h // 2, C + S * 0.47, C + band_h // 2], fill=colA)
        d.text((C - bw // 2 - bbb[0], C - bh // 2 - bbb[1]), amount, font=fb, fill=white)
        tilt = -8 if win else 8
    elif style == "stamp_double":
        # 글자 뒤 흰 반투명 판 (영상 위 가독성) + 바깥 굵은 선 + 안쪽 가는 선 + 색 글자
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=(255, 255, 255, 200))
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, outline=colA, width=lw)
        g = lw + S // 60; d.rounded_rectangle([x0 + g, y0 + g, x1 - g, y1 - g], radius=max(2, r // 2), outline=colA, width=max(3, lw // 3))
        draw_text(amount, C, f, colA)
    elif style == "stamp_filled":
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=colA)
        g = lw // 2 + S // 80; d.rounded_rectangle([x0 + g, y0 + g, x1 - g, y1 - g], radius=max(2, r // 2), outline=white, width=max(3, lw // 4))
        draw_text(amount, C, f, white)
    elif style == "stamp_thick":
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=(255, 255, 255, 170))
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, outline=colA, width=int(lw * 1.4))
        draw_text(amount, C, f, colA)
    elif style == "stamp_white":
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=white, outline=colA, width=lw)
        draw_text(amount, C, f, colA)
    elif style == "solid_rect":
        d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=colA); draw_text(amount, C, f, white); tilt = 0
    elif style == "shadow_text":
        tilt = 0; f = fit(amount, S * 0.9, S // 3)
        sh = Image.new("RGBA", (S, S), (0, 0, 0, 0)); sd = ImageDraw.Draw(sh)
        bb = sd.textbbox((0, 0), amount, font=f, stroke_width=S // 60); w, h = bb[2] - bb[0], bb[3] - bb[1]
        sd.text((C - w // 2 - bb[0] + S // 70, C - h // 2 - bb[1] + S // 70), amount, font=f, fill=(0, 0, 0, 160), stroke_width=S // 60, stroke_fill=(0, 0, 0, 160))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(S // 80))); d = ImageDraw.Draw(img)
        draw_text(amount, C, f, colA, stroke=S // 60, stroke_fill=white)
    tilt = 0                                   # 기울임 없음 (2026-11-02 확정: 전부 일자로)
    if tilt:
        img = img.rotate(tilt, resample=Image.BICUBIC, expand=False)
    bbox = img.getbbox()
    if bbox:
        pad = 10; img = img.crop((max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(S, bbox[2] + pad), min(S, bbox[3] + pad)))
    img.save(out_path); return out_path


# ---------------- 도장 애니메이션 MOV (투명 배경) ----------------
def _stamp_anim_frames(st, W, H, cx, cy, hold=4.0, fps=30, dust=0.4, fade=0.2, dust_big=None):
    """도장 애니 (1.1 다이내믹): 1.7배에서 쾅 → 눌렸다 튕김(0.93→1.04→1.0) + 살짝 기울었다 바로 섬 → 충격파 링 + 먼지 구름 → 유지 → 페이드.
    (W,H) 화면에 (cx,cy) 중심으로 RGBA 프레임 bytes를 차례로 냄. 유지 구간은 같은 프레임을 재사용."""
    from PIL import Image, ImageFilter, ImageDraw
    import random, math
    sw, sh = st.size; big = max(sw, sh); bd = dust_big or big          # bd: 먼지 크기의 기준 길이 (안 주면 도장 크기)
    n_drop, n_hit, n_hold, n_fade = int(0.27 * fps), int(0.6 * fps), int(hold * fps), int(fade * fps)
    total = n_drop + n_hold + n_fade
    rnd = random.Random(7)
    puffs = [(rnd.uniform(0, 6.283), rnd.uniform(0.5, 1.0), rnd.uniform(0.05, 0.11), rnd.uniform(0.7, 1.0)) for _ in range(34)]
    hold_buf = None
    for i in range(total):
        if hold_buf is not None and n_drop + n_hit <= i < n_drop + n_hold:
            yield hold_buf; continue
        fr = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if i < n_drop:
            p = i / max(1, n_drop - 1); scale = 1.7 - 0.7 * (p ** 2.2); alpha = min(1.0, 0.3 + p * 1.4); rot = -6 * (1 - p)
        else:
            k = i - n_drop
            if k < 3: scale = 1.0 - 0.07 * (1 - k / 3)                       # 눌림
            elif k < 7: scale = 1.0 + 0.04 * math.sin(math.pi * (k - 3) / 4)  # 튕김
            else: scale = 1.0
            rot = 2.5 * math.exp(-k / 3.0) * math.cos(k * 1.3) if k < 12 else 0.0
            alpha = 1.0 if i < n_drop + n_hold else max(0.0, 1 - (i - n_drop - n_hold) / max(1, n_fade))
        if dust > 0 and n_drop <= i < n_drop + n_hit:
            q = (i - n_drop) / n_hit
            lay = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
            # 충격파 링 (처음 0.35초)
            if q < 0.6:
                qq = q / 0.6; r = bd * (0.35 + 1.1 * qq); a = int(255 * dust * 1.6 * (1 - qq) ** 1.5); wdt = max(2, int(bd * 0.06 * (1 - qq) + 2))
                d.ellipse([cx - r, cy - r * 0.45, cx + r, cy + r * 0.45], outline=(235, 225, 205, min(255, a)), width=wdt)
            # 먼지 구름: 바깥으로 퍼지며 위로 뜨고 커지다 사라짐
            for ang, spd, sz, br in puffs:
                r = bd * (0.35 + spd * 1.3 * (1 - (1 - q) ** 2)); x = cx + math.cos(ang) * r; y = cy + math.sin(ang) * r * 0.45 + sh * 0.3 - bd * 0.35 * q * q
                rad = sz * bd * (0.6 + 1.6 * q); a = int(255 * dust * 1.5 * (1 - q) ** 1.3 * 0.9)
                c = int(150 + 60 * br); d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=(c, c - 10, c - 25, min(255, a)))
            lay = lay.filter(ImageFilter.GaussianBlur(bd * 0.03)); fr.alpha_composite(lay)
        s2 = st.resize((max(1, int(sw * scale)), max(1, int(sh * scale))), Image.LANCZOS)
        if abs(rot) > 0.05: s2 = s2.rotate(rot, resample=Image.BICUBIC, expand=True)
        if alpha < 1.0: s2.putalpha(s2.split()[3].point(lambda v: int(v * alpha)))
        lay2 = Image.new("RGBA", (W, H), (0, 0, 0, 0)); lay2.paste(s2, (cx - s2.width // 2, cy - s2.height // 2), s2); fr.alpha_composite(lay2)
        buf = fr.tobytes()
        if n_drop + n_hit <= i < n_drop + n_hold and hold_buf is None: hold_buf = buf
        yield buf


def stamp_hold_image(st, W, H, cx, cy, fps=30):
    """도장이 다 찍혀 가만히 있는 상태 한 장 (RGBA numpy) — 전환 중 '이전 화면'에 붙여 쓰려고"""
    import numpy as np
    n = int(0.27 * fps) + int(0.6 * fps)
    for i, buf in enumerate(_stamp_anim_frames(st, W, H, cx, cy, hold=1.0, fps=fps, dust=0.0, fade=0.0)):
        if i >= n: return np.frombuffer(buf, np.uint8).reshape(H, W, 4).copy()
    return None


def _encode_rgba(frames_iter, W, H, fps, out_path, codec="prores"):
    if codec == "png": vcodec = ["-c:v", "png"]
    elif codec == "webm": vcodec = ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "24"]
    else: vcodec = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"] + vcodec + ["-r", str(fps), out_path], stdin=subprocess.PIPE)
    try:
        for buf in frames_iter: proc.stdin.write(buf)
    finally:
        proc.stdin.close(); proc.wait()
    if proc.returncode != 0: raise RuntimeError("도장 영상 인코딩 실패")
    return out_path


def make_stamp_video(png_path, out_path, hold=4.0, fps=30, dust=0.4, size=None, codec="prores"):
    """도장만 들어 있는 작은 투명 MOV (위치는 CapCut에서 직접)"""
    from PIL import Image
    st = Image.open(png_path).convert("RGBA")
    if size: st = st.resize((size, int(st.height * size / st.width)), Image.LANCZOS)
    sw, sh = st.size; side = int(max(sw, sh) * 2.3) // 2 * 2; W = H = side
    return _encode_rgba(_stamp_anim_frames(st, W, H, W // 2, H // 2 - int(sh * 0.1), hold, fps, dust), W, H, fps, out_path, codec)


def make_stamp_video_full(png_path, out_path, canvas=(2342, 1080), pos=(0.4167, 0.805), hold=4.0, fps=30, dust=0.4):
    """(1.1) 화면 전체 크기 투명 MOV — 도장이 이미 '내 스택 위'에 놓여 있어서 CapCut에서 위치·크기 손댈 필요 없음"""
    from PIL import Image
    st = Image.open(png_path).convert("RGBA")
    W, H = int(canvas[0]) // 2 * 2, int(canvas[1]) // 2 * 2; cx, cy = int(pos[0] * W), int(pos[1] * H)
    return _encode_rgba(_stamp_anim_frames(st, W, H, cx, cy, hold, fps, dust), W, H, fps, out_path)


def make_stamp_sounds(out_dir, fps=44100):
    """도장 효과음 5종 합성 → wav 파일들 (쿵 / 바위 낙하 / 도장 탁 / 북 둥 / 시네마 임팩트)"""
    import math, wave, struct, random
    os.makedirs(out_dir, exist_ok=True); rnd = random.Random(3)
    def env(t, a): return math.exp(-t * a)
    def noise(): return rnd.uniform(-1, 1)
    def write(name, dur, fn):
        n = int(dur * fps); lp = 0.0; data = []
        for i in range(n):
            t = i / fps; v = fn(t)
            data.append(max(-1, min(1, v)))
        peak = max(1e-6, max(abs(v) for v in data)); data = [v / peak * 0.9 for v in data]
        p = os.path.join(out_dir, name)
        with wave.open(p, "w") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(fps); w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in data))
        return p
    out = []
    # 1 쿵 (둔탁)
    out.append(write("1_쿵.wav", 0.5, lambda t: math.sin(2 * math.pi * (60 + 40 * env(t, 30)) * t) * env(t, 12) + math.sin(2 * math.pi * 1500 * t) * env(t, 200) * 0.3))
    # 2 바위 낙하 (저음 + 우르르 + 잔돌)
    def rock(t):
        body = math.sin(2 * math.pi * (45 + 60 * env(t, 25)) * t) * env(t, 7)
        rumble = noise() * env(t, 9) * 0.35
        crack = (noise() * 0.5 if (t > 0.12 and rnd.random() < 0.02) else 0) * env(t - 0.12, 6)
        return body + rumble + crack
    out.append(write("2_바위낙하.wav", 1.1, rock))
    # 3 도장 탁 (나무 치는 소리 + 짧은 저음)
    out.append(write("3_도장탁.wav", 0.3, lambda t: noise() * env(t, 90) * 0.7 + math.sin(2 * math.pi * 900 * t) * env(t, 70) * 0.5 + math.sin(2 * math.pi * 120 * t) * env(t, 25) * 0.6))
    # 4 북 둥 (길게 울림)
    out.append(write("4_북둥.wav", 0.9, lambda t: math.sin(2 * math.pi * (70 + 30 * env(t, 15)) * t) * env(t, 5) + math.sin(2 * math.pi * 140 * t) * env(t, 9) * 0.25))
    # 6 큰 돌 쿵 (묵직한 저음 + 땅 울림 + 작은 2차 충격)
    def bigrock(t):
        main = math.sin(2 * math.pi * (32 + 50 * env(t, 18)) * t) * env(t, 4.5)
        ground = noise() * env(t, 5) * 0.4 * (1 if t < 0.6 else 0.5)
        second = (math.sin(2 * math.pi * 55 * (t - 0.28)) * env(t - 0.28, 14) * 0.5) if t > 0.28 else 0
        return main + ground + second
    out.append(write("6_큰돌쿵.wav", 1.6, bigrock))
    # 5 시네마 임팩트 (서브 + 노이즈 스윕)
    out.append(write("5_임팩트.wav", 1.2, lambda t: math.sin(2 * math.pi * 38 * t) * env(t, 4) * 0.9 + noise() * env(t, 18) * (0.5 if t < 0.35 else 0.15) + math.sin(2 * math.pi * 2400 * t) * env(t, 300) * 0.3))
    return out


def make_stamp_sound(out_path, fps=44100):
    """쿵 효과음 (합성) — 저음 둔탁 + 짧은 클릭"""
    import math, wave, struct
    n = int(0.45 * fps); data = []
    for i in range(n):
        t = i / fps
        thump = math.sin(2 * math.pi * 55 * t) * math.exp(-t * 14) * 0.9 + math.sin(2 * math.pi * 110 * t) * math.exp(-t * 20) * 0.3
        click = (math.sin(2 * math.pi * 1800 * t) * math.exp(-t * 180)) * 0.35
        data.append(max(-1, min(1, thump + click)))
    with wave.open(out_path, "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(fps); w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in data))
    return out_path

# -*- coding: utf-8 -*-
"""올리기 전 최종 검사 — 대표님께 보내기 전에 기계가 잡을 수 있는 실수를 한 번에.
화면 크기·프레임·소리 유무·소리 크기·검은 화면·멈춘 화면·소리 빈 구간을 영상 전체를 훑어서 찾는다."""
import os, re, subprocess, json

NOWIN = dict(creationflags=0x08000000) if os.name == "nt" else {}


def mmss(t):
    t = round(max(0.0, float(t)), 1); return f"{int(t // 60)}:{t - 60 * int(t // 60):04.1f}"


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,size,bit_rate:stream=codec_type,width,height,r_frame_rate,avg_frame_rate,channels", "-of", "json", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **NOWIN)
    j = json.loads(r.stdout or "{}"); out = dict(dur=0.0, size=0, w=0, h=0, fps=0.0, audio=False)
    try: out["dur"] = float(j["format"]["duration"]); out["size"] = int(j["format"].get("size", 0))
    except Exception: pass
    for s in j.get("streams", []):
        if s.get("codec_type") == "video" and not out["w"]:
            out["w"], out["h"] = int(s.get("width", 0)), int(s.get("height", 0))
            for k in ("avg_frame_rate", "r_frame_rate"):
                try:
                    a, b = s[k].split("/")
                    if float(b) > 0 and float(a) > 0: out["fps"] = float(a) / float(b); break
                except Exception: pass
        elif s.get("codec_type") == "audio": out["audio"] = True
    return out


def analyze(path, status=lambda m: None, want=(2342, 1080), want_fps=30):
    """반환: dict(info=기본 정보, bad=[고쳐야 할 것], warn=[확인해 볼 것], ok=[통과한 것])"""
    info = probe(path); bad, warn, ok = [], [], []
    if info["dur"] <= 0: raise RuntimeError("영상을 못 읽었어요. 파일이 맞는지 확인해 주세요.")
    if (info["w"], info["h"]) == tuple(want): ok.append(f"화면 크기 {info['w']}×{info['h']}")
    else: bad.append(f"화면 크기가 {info['w']}×{info['h']} 예요 (우리 기준 {want[0]}×{want[1]})")
    if info["fps"] and abs(info["fps"] - want_fps) <= 0.6: ok.append(f"프레임 {info['fps']:.0f}")
    else: bad.append(f"프레임이 {info['fps']:.1f} 예요 (우리 기준 {want_fps})")
    m = info["dur"] / 60
    (ok if 7 <= m <= 14 else warn).append(f"길이 {mmss(info['dur'])}" + ("" if 7 <= m <= 14 else "  (보통 10분 안팎이었어요)"))
    if not info["audio"]: bad.append("소리가 아예 없어요 (트랙 소리를 끄고 내보낸 건 아닌지)")
    vf = "fps=6,scale=320:-2,blackdetect=d=0.5:pix_th=0.06,freezedetect=n=0.002:d=4"
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-hwaccel", "auto", "-i", path, "-progress", "pipe:1", "-nostats"]
    if info["audio"]: cmd += ["-filter_complex", f"[0:v:0]{vf}[v];[0:a:0]silencedetect=n=-45dB:d=2.5,ebur128=peak=true[a]", "-map", "[v]", "-f", "null", "-", "-map", "[a]", "-f", "null", "-"]
    else: cmd += ["-vf", vf, "-an", "-f", "null", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **NOWIN)
    err = []
    import threading
    t = threading.Thread(target=lambda: err.extend(p.stderr.readlines()), daemon=True); t.start()
    for line in p.stdout:
        if line.startswith("out_time_ms="):
            try: status(f"영상 전체 훑는 중  {mmss(int(line.split('=')[1]) / 1e6)} / {mmss(info['dur'])}")
            except ValueError: pass
    p.wait(); t.join(timeout=30); status(""); txt = "".join(err)
    if p.returncode != 0 and "black_start" not in txt and "Summary" not in txt: raise RuntimeError("검사하다 멈췄어요.\n" + txt[-400:])
    blacks = [(float(a), float(b)) for a, b in re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", txt)]
    fs = [float(x) for x in re.findall(r"freeze_start: ([0-9.]+)", txt)]; fe = [float(x) for x in re.findall(r"freeze_end: ([0-9.]+)", txt)]
    freezes = [(a, fe[i] if i < len(fe) else info["dur"]) for i, a in enumerate(fs)]
    ss = [float(x) for x in re.findall(r"silence_start: (-?[0-9.]+)", txt)]; se = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", txt)]
    sil = [(max(0.0, a), se[i] if i < len(se) else info["dur"]) for i, a in enumerate(ss)]
    for a, b in blacks: bad.append(f"검은 화면 {mmss(a)} ~ {mmss(b)}  (빨간 클립·빈 구간이 있는지 캡컷에서 확인)")
    if not blacks: ok.append("검은 화면 없음")
    for a, b in freezes: warn.append(f"화면이 {b - a:.0f}초 동안 멈춰 있음 {mmss(a)} ~ {mmss(b)}  (일부러 멈춘 장면이면 괜찮아요)")
    for a, b in sil: warn.append(f"소리가 {b - a:.0f}초 동안 비어 있음 {mmss(a)} ~ {mmss(b)}")
    if info["audio"] and not sil: ok.append("소리 비는 구간 없음")
    if info["audio"]:
        summ = txt[txt.rfind("Summary:"):] if "Summary:" in txt else ""
        mi = re.search(r"I:\s+(-?[0-9.]+) LUFS", summ); mp = re.search(r"Peak:\s+(-?[0-9.]+) dBFS", summ)
        if mi:
            I = float(mi.group(1)); info["lufs"] = I
            if I < -70: bad.append("소리가 전부 무음이에요")
            elif I < -22: warn.append(f"전체 소리가 작은 편이에요 ({I:.0f} LUFS · 유튜브 기준은 -14 근처). 캡컷에서 볼륨을 조금 올려도 돼요")
            elif I > -9: warn.append(f"전체 소리가 큰 편이에요 ({I:.0f} LUFS · 유튜브 기준은 -14 근처)")
            else: ok.append(f"소리 크기 적당 ({I:.0f} LUFS)")
        if mp:
            P = float(mp.group(1)); info["peak"] = P
            if P > -0.1: warn.append(f"소리가 순간적으로 찢어질 수 있어요 (최대 {P:.1f} dB). 효과음·음악 볼륨이 너무 큰 곳이 있는지 확인")
    return dict(info=info, bad=bad, warn=warn, ok=ok)


def report(path, res):
    i = res["info"]; L = [f"[올리기 전 검사] {os.path.basename(path)}   {mmss(i['dur'])} · {i['w']}×{i['h']} · {i['fps']:.0f}프레임 · {i['size'] / 1e6:.0f}MB"]
    if res["bad"]: L.append("  ✘ 고쳐야 할 것"); L += ["     - " + x for x in res["bad"]]
    if res["warn"]: L.append("  △ 확인해 볼 것"); L += ["     - " + x for x in res["warn"][:25]]
    if len(res["warn"]) > 25: L.append(f"     … 외 {len(res['warn']) - 25}개")
    L.append("  ✔ 통과: " + " · ".join(res["ok"]) if res["ok"] else "  ✔ 통과한 항목 없음")
    L.append("  → 기계가 못 보는 것(말 끝나고 전환, 결과 충분히 보여주기, 자막 표현)은 '작업 순서·체크리스트'로 직접 확인" if not res["bad"] else "  → 고친 뒤 다시 내보내고 한 번 더 검사하세요.")
    return "\n".join(L)

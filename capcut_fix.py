# 캡컷 프로젝트가 찾는 파일 경로를 전부 읽어서, 같은 이름 파일을 찾아 그 자리에 복사해 넣는다.
import os, sys, json, shutil, re

MEDIA = (".mp4", ".mov", ".mkv", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".m4a", ".aac")
HOME = os.path.expanduser("~")

def say(*a, **k): print(*a, flush=True, **k)

def draft_roots():
    la = os.environ.get("LOCALAPPDATA", os.path.join(HOME, "AppData", "Local"))
    cands = [os.path.join(la, "CapCut", "User Data", "Projects", "com.lveditor.draft"),
             os.path.join(la, "CapCut", "User Data", "Projects"),
             os.path.join(HOME, "AppData", "Local", "CapCut Drafts"),
             os.path.join(HOME, "Documents", "CapCut"), os.path.join(HOME, "Videos", "CapCut")]
    extra = os.environ.get("CAPCUT_DRAFTS")
    if extra: cands.insert(0, extra)
    return [c for c in cands if os.path.isdir(c)]

def walk_strings(o, out):
    if isinstance(o, dict):
        for v in o.values(): walk_strings(v, out)
    elif isinstance(o, list):
        for v in o: walk_strings(v, out)
    elif isinstance(o, str):
        s = o.strip()
        if len(s) < 260 and re.match(r"^[A-Za-z]:[\\/]", s) and s.lower().endswith(MEDIA): out.add(s)

def project_paths(root):
    """프로젝트 폴더 안 json 파일들에서 미디어 경로를 모은다 (읽을 수 있는 것만)"""
    found = {}
    for d in os.listdir(root):
        pd = os.path.join(root, d)
        if not os.path.isdir(pd): continue
        paths = set()
        for dp, _, fs in os.walk(pd):
            for f in fs:
                if not f.lower().endswith(".json"): continue
                p = os.path.join(dp, f)
                try:
                    if os.path.getsize(p) > 80_000_000: continue
                    txt = open(p, encoding="utf-8", errors="ignore").read()
                    walk_strings(json.loads(txt), paths)
                except Exception:
                    # 암호화돼 있거나 json이 아니면, 글자 그대로 경로 모양만 긁어본다
                    try:
                        for m in re.finditer(r'[A-Za-z]:[\\/][^"\n\r<>|*?]{3,250}?\.(?:mp4|mov|mkv|png|jpg|jpeg|gif|webp|mp3|wav|m4a|aac)', txt, re.I):
                            paths.add(m.group(0))
                    except Exception: pass
        if paths: found[d] = paths
    return found

def index_files(roots):
    idx = {}
    for r in roots:
        if not os.path.isdir(r): continue
        for dp, dns, fs in os.walk(r):
            dns[:] = [x for x in dns if not x.startswith(".") and x.lower() not in ("appdata", "node_modules", "$recycle.bin")]
            for f in fs:
                if f.lower().endswith(MEDIA): idx.setdefault(f.lower(), []).append(os.path.join(dp, f))
    return idx

# 이름이 바뀐 클립: 빠진 이름이 이걸로 시작하면 → 이 파일을 그 이름으로 복사
SUBST = [
    ("05_금고에 전부", "05_금고에 넣고 3억만 들고 로비로.mp4"),
    ("06_클로징", "06_클로징 앰버서더로서 감사드리고요.mp4"),
    ("07_선택", "07_선택 결산 44억 종료 24억 획득.mp4"),
    ("08_선택", "08_선택 3개 대회 나가야겠는데요 멘트.mp4"),
]

def main():
    extra_roots = sys.argv[1:]
    roots = draft_roots()
    if not roots:
        say("  캡컷 프로젝트 폴더를 못 찾았어요. 이 창을 캡처해서 클로드에게 보내주세요."); return
    say("  캡컷 프로젝트 폴더:", *roots, sep="\n    ")
    allp = {}
    for r in roots:
        for k, v in project_paths(r).items(): allp.setdefault(k, set()).update(v)
    proj = {k: v for k, v in allp.items() if any("이윤열" in p or "포커프로젝트" in p for p in v)}
    if proj: say("  이윤열 편집 프로젝트:", ", ".join(proj.keys()))
    want = sorted({p for ps in proj.values() for p in ps})
    if not want:
        say("\n  프로젝트 안에서 파일 경로를 못 읽었어요 (캡컷이 프로젝트를 잠가둔 버전일 수 있어요).")
        say("  이 창을 캡처해서 클로드에게 보내주세요."); return
    missing = [p for p in want if not os.path.exists(p)]
    say(f"\n  프로젝트가 찾는 파일 {len(want)}개 중 없는 파일 {len(missing)}개")
    if not missing: say("  빠진 파일이 없어요. 캡컷을 껐다 켜보세요."); return
    search = [os.path.join(HOME, "Desktop"), os.path.join(HOME, "Downloads"), os.path.join(HOME, "Documents"),
              os.path.join(HOME, "OneDrive", "Desktop"), os.path.join(HOME, "OneDrive", "바탕 화면"), os.path.join(HOME, "바탕 화면")] + extra_roots
    say("  같은 이름 파일 찾는 중... (바탕화면·다운로드·문서)")
    idx = index_files(search)
    ok, nf = 0, []
    for p in missing:
        name = os.path.basename(p.replace("/", "\\").replace("\\", os.sep))
        cands = [c for c in idx.get(name.lower(), []) if os.path.abspath(c) != os.path.abspath(p)]
        if not cands:
            for pre, src in SUBST:
                if name.startswith(pre): cands = idx.get(src.lower(), []); break
        if not cands: nf.append(p); continue
        cands.sort(key=lambda c: -os.path.getmtime(c))
        dst = p.replace("/", os.sep)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(cands[0], dst); ok += 1
            say(f"   ✔ {name}")
        except Exception as ex:
            nf.append(p); say(f"   ✘ {name}  ({ex})")
    say(f"\n  제자리에 넣은 파일: {ok}개")
    if nf:
        say(f"  아직 못 찾은 파일: {len(nf)}개 (아래 목록을 캡처해서 클로드에게)")
        for p in nf: say("    -", p)
    say("\n  이제 캡컷을 완전히 껐다가 다시 켜서 프로젝트를 열어보세요.")

if __name__ == "__main__":
    try: main()
    except Exception as ex: say("  오류:", ex, "\n  이 창을 캡처해서 클로드에게 보내주세요.")

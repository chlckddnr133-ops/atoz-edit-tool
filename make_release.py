import hashlib, json, os, sys, re
d = sys.argv[1]; notes = sys.argv[2] if len(sys.argv) > 2 else ""
FILES = ["atoz_tool.py", "bake.py", "capcut_fix.py", "pe_core.py", "pe_trans.py", "pe_brush38.py", "space.py", "check.py"]
ver = re.search(r'^VERSION = "([0-9.]+)"', open(os.path.join(d, "atoz_tool.py"), encoding="utf-8").read(), re.M).group(1)
json.dump({"version": ver, "notes": notes, "files": {f: hashlib.sha256(open(os.path.join(d, f), "rb").read()).hexdigest() for f in FILES}},
          open(os.path.join(d, "version.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("release", ver)

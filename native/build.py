# -*- coding: utf-8 -*-
"""hucv.c（重い計算の C 版）を、今のパソコン用に組み立てて CardiacViewLib に置く。使い方: python build.py
  Windows: Visual Studio の Build Tools（cl.exe）・Linux: gcc・Mac: clang。できた部品の名前に、中身の sha256 の頭 8 桁を入れ、native_files.py に書く（違う中身の部品は読まない）
  組み立てた後は、必ず _suite/quick/test_c.py（Python の計算と同じ答えか）を回す"""
import os, sys, re, subprocess, tempfile, hashlib, platform, shutil, glob

HERE = os.path.dirname(os.path.abspath(__file__)); LIB = next((p for p in (os.path.join(HERE, "..", "CardiacViewLib"), os.path.join(HERE, "..", "app", "modules", "CardiacView", "CardiacViewLib")) if os.path.isdir(p)), None) or sys.exit("CardiacViewLib が見つかりません"); LIST = os.path.join(LIB, "native_files.py")
ARM = platform.machine().lower() in ("arm64", "aarch64"); KEY = {"win32": "win", "darwin": "mac"}.get(sys.platform, "linux") + ("-arm" if ARM else "")


def run(cmd, cwd, **k):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace", **k)
    if r.returncode: print(r.stdout[-3000:], r.stderr[-3000:]); sys.exit("組み立てに失敗しました")
    return r.stdout + r.stderr


def win(d, out):
    vs = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft Visual Studio", "Installer", "vswhere.exe"); root = subprocess.run([vs, "-latest", "-products", "*", "-property", "installationPath"], capture_output=True, text=True).stdout.strip(); bat = os.path.join(root, "VC", "Auxiliary", "Build", "vcvars64.bat")
    o = "/nologo /c /O2 /MT /W3 /GS- /utf-8 /Brepro /D_CRT_SECURE_NO_WARNINGS"; f = os.path.join(d, "b.bat")
    open(f, "w", encoding="ascii").write(f'@call "{bat}" >nul\r\n@if errorlevel 1 exit /b 1\r\ncl {o} /arch:AVX2 /fp:precise hucv.c\r\n@if errorlevel 1 exit /b 1\r\ncl {o} hucv_cpu.c\r\n@if errorlevel 1 exit /b 1\r\nlink /nologo /DLL /Brepro /OPT:REF /OUT:{os.path.basename(out)} hucv.obj hucv_cpu.obj\r\n'); return run(["cmd", "/c", f], d)


def unix(d, out):
    o = ["-O3", "-fPIC", "-fvisibility=hidden", "-ffp-contract=off", "-Wall", "-Wextra", "-Wno-misleading-indentation"]; cc = "clang" if sys.platform == "darwin" else "gcc"; a = [] if ARM else ["-mavx2", "-mfma"]
    if sys.platform == "darwin": o += ["-mmacosx-version-min=11.0"]
    t = run([cc, *o, *a, "-c", "hucv.c"], d) + run([cc, *o, "-c", "hucv_cpu.c"], d); return t + run([cc, "-dynamiclib" if sys.platform == "darwin" else "-shared", "-Wl,-x" if sys.platform == "darwin" else "-s", "-o", os.path.basename(out), "hucv.o", "hucv_cpu.o", "-lm"], d)


def main():
    d = tempfile.mkdtemp(prefix="hucv_build_")
    try:
        for f in ("hucv.c", "hucv_cpu.c"): shutil.copy2(os.path.join(HERE, f), d)
        ext = {"win32": "dll", "darwin": "dylib"}.get(sys.platform, "so"); out = os.path.join(d, "hucv." + ext); print((win if sys.platform == "win32" else unix)(d, out).strip()); b = open(out, "rb").read(); name = f"hucv_{KEY}_{hashlib.sha256(b).hexdigest()[:8]}.{ext}"
        for p in glob.glob(os.path.join(LIB, f"hucv_{KEY}_????????.{ext}")): os.remove(p)                 # この種類の前の部品だけを置きかえる
        open(os.path.join(LIB, name), "wb").write(b); F = dict(re.findall(r'"([a-z-]+)": "([^"]+)"', open(LIST, encoding="utf-8").read())) if os.path.exists(LIST) else {}; F[KEY] = name
        open(LIST, "w", encoding="utf-8", newline="\n").write('# -*- coding: utf-8 -*-\n"""重い計算の C 版の部品の名前（native/build.py が書く。手で直さない）"""\nFILES = {' + ", ".join(f'"{k}": "{v}"' for k, v in sorted(F.items())) + "}\n"); print(name, len(b), "バイト")
    finally: shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__": main()

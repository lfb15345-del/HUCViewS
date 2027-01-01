# -*- coding: utf-8 -*-
"""重い計算の C 版（hucv_*.dll / .so / .dylib。元は tools/CardiacView/native/hucv.c）とのつなぎ。画面・Slicer なし。
読めない PC（部品が無い・壊れている・古い CPU・組織の決まりで止められている）では L が None になり、呼ぶ側は今までの Python の計算で動く（答えは同じ。速さだけが違う）。
環境変数 HUCV_PY=1 で、C を使わない。ctypes は、呼んでいる間ほかの Python を止めない → _parMap で、CPU の数だけ本当に同時に動く"""
import os, sys, ctypes
import numpy as np

# 部品の名前: 中身の sha256 の頭 8 桁が入っている。中身が違えば読まない（更新の途中・壊れたファイル）
FILES = {}                                                                            # {"win32": "hucv_win64_xxxxxxxx.dll", …}（native/build.py が書く）
try: from .native_files import FILES
except Exception: pass
VER = 1                                                                               # hucv_cpu.c の hv_version と同じ数。関数の渡し方を変えたら、両方を 1 つ上げる
L = None; why = ""


class Tap(ctypes.Structure): _fields_ = [("base", ctypes.c_void_p), ("w", ctypes.c_void_p), ("k", ctypes.c_int32), ("n", ctypes.c_int32), ("len", ctypes.c_int32), ("pad", ctypes.c_int32)]


CH = ("B", "wT", "wB", "OB", "AT", "AB", "C0", "C1", "C2", "T0", "T1", "T2", "bone", "Q", "L", "noCalc", "gate", "metal", "tint", "FT")      # hucv.c の enum と同じ並び


class Paint(ctypes.Structure):
    _fields_ = [("map", ctypes.c_void_p * 20), ("cn", ctypes.c_int32 * 4), ("tc", Tap * 3), ("hu", ctypes.c_void_p), ("hard", ctypes.c_void_p), ("fn", ctypes.c_int32 * 4), ("tf", Tap * 3), ("tb", Tap * 3), ("tx", Tap * 3), ("hc", ctypes.c_void_p),
                ("myo", ctypes.c_float), ("fat", ctypes.c_float), ("vm", ctypes.c_float), ("vc", ctypes.c_float), ("fatCol", ctypes.c_float * 3), ("metalCol", ctypes.c_float * 3), ("calcCol", ctypes.c_float * 3), ("outer", ctypes.c_int32), ("mode", ctypes.c_int32),
                ("out", ctypes.c_void_p), ("T", ctypes.c_void_p), ("K", ctypes.c_void_p), ("on", ctypes.c_int32 * 4)]


def _open():
    """部品を読む → ctypes の入れ物か None"""
    global why
    if os.environ.get("HUCV_PY") == "1": why = "HUCV_PY=1"; return None
    import platform, hashlib
    k = {"win32": "win", "darwin": "mac"}.get(sys.platform, "linux") + ("-arm" if platform.machine().lower() in ("arm64", "aarch64") else ""); f = os.environ.get("HUCV_LIB") or FILES.get(k)
    if not f: why = "この種類のパソコン用の部品が無い（" + k + "）"; return None
    try:
        p = f if os.path.isabs(f) else os.path.join(os.path.dirname(os.path.abspath(__file__)), f)
        if not os.environ.get("HUCV_LIB") and hashlib.sha256(open(p, "rb").read()).hexdigest()[:8] not in os.path.basename(p): why = "部品の中身が違う"; return None
        q = ctypes.CDLL(p)
        if q.hv_version() != VER: why = "部品の版が違う"; return None
        if not q.hv_ok(): why = "この CPU では使えない（AVX2 が無い）"; return None
        V, i, d, f_ = ctypes.c_void_p, ctypes.c_int, ctypes.c_double, ctypes.c_float
        for nm, a in dict(hv_gauss1=(V, V, V, i, V, i, i, i), hv_gaussxy=(V, V, V, V, V, V, i, V, i, i, i), hv_gaussz=(V, V, V, i, i, i, V, f_), hv_mark=(V, V, f_, V, V, V, V, V, i, i), hv_within=(V, V, V, i, i, V, V, i, V, d), hv_edt=(V, V, V, V, V, i, i, i, i, i, V), hv_edgekeep=(V, V, V, V, d, i, i), hv_pull=(V, V, V, V, i, i), hv_paint=(V, V), hv_occl=(V, V, V, V, V, V, V, V, f_, V), hv_fill=(V, V, V, V, V, i, i, i, f_, f_, f_, V), hv_half=(V, V, V, i, i), hv_label=(V, V, V), hv_count=(V, V, ctypes.c_int64, V, i)).items(): getattr(q, nm).argtypes = a
        return q
    except Exception as e: why = "読めない: " + str(e)[:200]; return None


try: L = _open()
except Exception as e: why = str(e)[:200]


def ptr(a, t=None):
    """C に渡す番地。並びが続いていない・型が違う配列は、ここで止める（まちがった所を読み書きしないように）"""
    if a is None: return None
    if not a.flags.c_contiguous or (t is not None and a.dtype != t): raise ValueError(f"C に渡せない配列: {a.dtype} {a.shape}")
    return a.ctypes.data


def i3(*v): return (ctypes.c_int32 * len(v))(*[int(x) for x in v])


def ck(e):
    if e: raise MemoryError("C の計算に失敗しました（メモリが足りない）") if e == -1 else RuntimeError(f"C の計算に失敗しました（{e}）")


def cont(a, t=np.float32): return np.ascontiguousarray(a, dtype=t)


def gaussHalf(s):
    """scipy.ndimage の gaussian_filter1d と同じ重みの、真ん中から右の半分（倍精度）と半径"""
    r = int(4.0 * float(s) + 0.5); x = np.arange(-r, r + 1); w = np.exp(-0.5 / (float(s) * float(s)) * x ** 2); w = w / w.sum(); return np.ascontiguousarray(w[r:], np.float64), r


def gauss3(a, lut, sg, par, slabs, out=None, lim=None, tol=0.0):
    """3 つの向きのぼかし（単精度）。lut があれば、a は番号（int16）で、値に置きかえながら。par・slabs: common._parMap・_slabs（1 枚を 1 つのスレッドで計算する時は None）。out: 入れ物（a とは別の配列）・lim: 答えを lim ± tol の中に収める"""
    o = np.empty(a.shape, np.float32) if out is None else out; n3 = i3(*a.shape); W = [(np.ones(1, np.float32), 0) if not s > 1e-15 else (lambda w, r: (w.astype(np.float32), r))(*gaussHalf(s)) for s in sg]; (wz, rz), (wy, ry), (wx, rx) = W; src = (None, ptr(a, np.int16), ptr(lut, np.float32)) if lut is not None else (ptr(a, np.float32), None, None)
    xy = lambda ab: ck(L.hv_gaussxy(*src, ptr(o), n3, ptr(wy), ry, ptr(wx), rx, *ab)); z = lambda ab: ck(L.hv_gaussz(ptr(o), n3, ptr(wz), rz, *ab, ptr(lim), float(tol)))
    if par is None: xy((0, a.shape[0])); z((0, a.shape[1]))
    else: par(xy, slabs(0, a.shape[0], 2)); par(z, slabs(0, a.shape[1], 16))
    return o


class Taps:
    """3 つの向きの重み（vr_compose.taps）を、C の並びにした物。T: [(番号 (len, k), 重み (len, k))] × 3（z, y, x）/ shape: 元の配列の形。戻した番号は端で止めてあるので、止める前の番号に直す"""
    def __init__(self, T, shape, base):
        self.c = (Tap * 3)(); self.keep = []; self.len = tuple(len(w) for _, w in T)
        for ax in range(3):
            w = np.ascontiguousarray(T[ax][1], np.float32); b = np.ascontiguousarray(base[ax], np.int32); k = w.shape[1]
            if ax == 2:                                                               # 横: 4 つずつの組 [j / 4][i][4]
                q = -(-k // 4) * 4; w = np.ascontiguousarray(np.concatenate([w, np.zeros((len(w), q - k), np.float32)], 1).reshape(len(w), q // 4, 4).transpose(1, 0, 2)); k = q
            self.keep += [w, b]; self.c[ax] = Tap(b.ctypes.data, w.ctypes.data, k, int(shape[ax]), len(b), 0)

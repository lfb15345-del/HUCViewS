# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: VR の色と影を塗る計算（画面・Slicer なし。試験は _suite/quick/test_vr2.py・test_vr3.py）
同じ式（_tone・_paint）を、CPU（小さな箱に分けて同時に。何も映らない箱は飛ばす）と、NVIDIA の GPU（PyTorch があれば）の両方で動かす → どちらで計算しても同じ絵になる。
臓器を 1 つ出す・消すたびに全部の画素を塗り直すので、ここの速さが「押してから変わるまで」の時間になる。
ワーカーでは要素ごとの計算だけ（行列の計算をしない）。GPU の計算はメインのスレッドだけで行う"""
from .common import *

T_FAT, T_MYO, T_BLOOD, T_SOFT_MAX, T_HARD = 40.0, 100.0, 200.0, 226.0, 255.0


# ---------------------------------------------------------------- 計算する場所
class _CPU:
    name = "cpu"; clip = staticmethod(np.clip); exp = staticmethod(np.exp); where = staticmethod(np.where); maximum = staticmethod(np.maximum)
    @staticmethod
    def arr(a): return np.asarray(a)
    @staticmethod
    def gauss(a, s): return _gaussF(a, s)
    @staticmethod
    def take(a, i, ax): return np.take(a, i, axis=ax, mode="clip")
    @staticmethod
    def wt(w): return w
    @staticmethod
    def stack(a): return np.stack(a)
    @staticmethod
    def blur2(a, s):
        from scipy import ndimage
        return ndimage.gaussian_filter1d(ndimage.gaussian_filter1d(a, s, axis=1), s, axis=2)
    @staticmethod
    def warp2(im, dy, dx):
        """(k, y, x) の k 枚を、それぞれ (dy, dx) 画素ずらした所から読む"""
        from scipy import ndimage
        k, n, m = im.shape; y, x = np.arange(n, dtype=np.float32)[:, None], np.arange(m, dtype=np.float32)[None]; c = np.empty((2, n, m), np.float32); o = np.empty(im.shape, np.float32)
        for i in range(k): np.add(y, dy[i], out=c[0]); np.add(x, dx[i], out=c[1]); ndimage.map_coordinates(im[i], c, order=1, mode="nearest", output=o[i])      # 1 枚ずつ（3 つの向きでつなぐより速い。答えは同じ）
        return o
    @staticmethod
    def lut(v, i): return v[i]
    @staticmethod
    def f32(a): return a.astype(np.float32)


class _CUDA:
    name = "cuda"
    def __init__(self, torch):
        self.t = torch; self.dev = torch.device("cuda"); self.exp = torch.exp; self.where = torch.where; self.maximum = torch.maximum; self._w = {}
    def clip(self, a, lo, hi): return self.t.clamp(a, lo, hi)
    def arr(self, a):
        a = np.asarray(a); a = a if a.flags.c_contiguous and a.flags.writeable else np.array(a); return self.t.from_numpy(a).to(self.dev)
    def take(self, a, i, ax): return a.index_select(ax, i)
    def wt(self, w): return self.t.from_numpy(np.ascontiguousarray(w)).to(self.dev)
    def stack(self, a): return self.t.stack(a)
    def free(self): c = self.t.cuda; return c.mem_get_info()[0] + c.memory_reserved() - c.memory_allocated()
    def lut(self, v, i): return self.wt(v)[i.long()]
    def f32(self, a): return a.float()

    def pull(self, R, o):
        """GPU の配列 R を numpy の o へ。そのまま写すと 1 秒に 3 GB（560 MB で 0.2 秒）→ 送り専用のメモリを通して、CPU で同時に写す"""
        t = self.t; n = R.shape[0]; row = R[0].numel(); k = max(1, int(64e6 // row)); P = getattr(self, "_pin", None)
        if P is None or P.shape[1] < k * row:
            try: P = self._pin = t.empty((3, max(int(64e6), k * row)), dtype=t.uint8, pin_memory=True)
            except Exception: t.from_numpy(o).copy_(R); return
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            busy = [[] for _ in range(3)]
            for q, a in enumerate(range(0, n, k)):
                b = min(n, a + k); i = q % 3
                for f in busy[i]: f.result()
                p = P[i, :(b - a) * row]; p.copy_(R[a:b].reshape(-1), non_blocking=True); e = t.cuda.Event(); e.record(); e.synchronize(); v = p.numpy().reshape((b - a,) + tuple(R.shape[1:])); c = max(1, (b - a + 3) // 4); busy[i] = [ex.submit(np.copyto, o[a + u:min(b, a + u + c)], v[u:u + c]) for u in range(0, b - a, c)]
            for L in busy:
                for f in L: f.result()

    def conv(self, a, g, ax):
        """1 つの向きの重みつきの和（端は折り返し。scipy.ndimage の reflect と同じ）"""
        r = len(g) // 2; n = a.shape[ax]; i = np.arange(-r, n + r) % (2 * n); i = np.where(i >= n, 2 * n - 1 - i, i); a = a.index_select(ax, self.wt(i)); o = None
        for j, w in enumerate(g):
            u = a.narrow(ax, j, n)
            o = u * float(w) if o is None else o.add_(u, alpha=float(w))
        return o

    def gauss(self, a, s):
        """ndimage.gaussian_filter と同じ（4σ まで）"""
        for ax in range(3):
            sg = float(np.broadcast_to(np.asarray(s, float), (3,))[ax])
            if sg > 1e-15: a = self.conv(a, gaussW(sg), ax)
        return a

    def blur2(self, a, s): g = gaussW(s); return self.conv(self.conv(a, g, 1), g, 2)

    def warp2(self, im, dy, dx):
        t = self.t; k, n, m = im.shape; y = (t.arange(n, device=self.dev)[None, :, None] + dy).clamp(0, n - 1); x = (t.arange(m, device=self.dev)[None, None, :] + dx).clamp(0, m - 1); i = y.floor(); j = x.floor(); fy, fx = y - i, x - j; i, j = i.long(), j.long(); i1, j1 = (i + 1).clamp(max=n - 1), (j + 1).clamp(max=m - 1)
        f = im.reshape(k, -1); g = lambda a, b: t.gather(f, 1, (a * m + b).reshape(k, -1)).reshape(k, n, m); return (1 - fy) * ((1 - fx) * g(i, j) + fx * g(i, j1)) + fy * ((1 - fx) * g(i1, j) + fx * g(i1, j1))


def gaussW(s):
    """scipy の gaussian_filter1d と同じ重み"""
    r = int(4.0 * s + 0.5); x = np.arange(-r, r + 1); w = np.exp(-0.5 * (x / s) ** 2); return w / w.sum()


_be = [None]; _warm = [None]
WORK = 6e9                                                                            # GPU の計算で一度に使うメモリの上限（B）。空いているだけ使うと、AI の計算・描く方・ほかのアプリの分が無くなる


def gpuBackend(needMB=1500):
    """NVIDIA の GPU で計算できるなら、その入れ物。できなければ None（PyTorch が無い・CPU 用の PyTorch・GPU のメモリが足りない・環境変数 HUCV_VR_CPU=1）"""
    if _be[0] is None:
        if _warm[0] is not None: _warm[0].join()
        _be[0] = False
        try:
            if os.environ.get("HUCV_VR_CPU") != "1":
                import importlib.util
                if importlib.util.find_spec("torch") is not None:
                    import torch
                    if torch.cuda.is_available(): _be[0] = _CUDA(torch)
        except Exception as e: print("VR の計算（GPU）:", e)
    b = _be[0]
    if not b: return None
    try: return b if b.free() >= needMB * 1e6 else None
    except Exception: return None


def warmUp():
    """GPU の準備（PyTorch を読む・CUDA を始める・計算の部品を読む。合わせて 1〜2 秒）を、裏で先に済ませる。アプリを開いた後に 1 回だけ呼ぶ。終わる前に VR を作り始めたら、gpuBackend が待つ。
    Slicer では、メインのスレッドが Python を休んでいる間も、裏のスレッドは進まない → 呼んだ側が warmStep を少しずつ呼んで、進む時間を渡す。戻り値: 始めたか"""
    if _be[0] is not None or _warm[0] is not None or os.environ.get("HUCV_VR_CPU") == "1": return False
    import importlib.util, shutil, threading
    if importlib.util.find_spec("torch") is None or not (shutil.which("nvidia-smi") or os.path.exists(r"C:\Windows\System32\nvidia-smi.exe")): return False      # NVIDIA の無い PC では、何も読まない
    def job():
        try:
            import torch
            if not torch.cuda.is_available(): return
            be = _CUDA(torch)
            with torch.no_grad():
                a = torch.rand((24, 24, 24), device=be.dev) * 100.0; b = likeMean(be, a, 20.0, (1.0, 1.0, 1.0), 4); edgeKeepGPU(be, b, (3, 3, 3), 25.0); noiseGPU(be, b, (1.0, 1.0, 1.0), a > -1); seedNear(be, (a > 90).to(torch.uint8), 4); fillSlices(b, 2, 1.0, 0.0, 100.0, a, be); occlude(be, a / 100.0, 1.0)
                Pull(be, (24,) * 3, (1.0,) * 3, (30,) * 3, (0.8,) * 3)(a, (0, 30), (0, 30), (0, 30)).cpu()
        except Exception as e: print("GPU の準備:", e)
    _warm[0] = threading.Thread(target=job, daemon=True); _warm[0].start(); return True


def warmStep(sec=0.02):
    """裏の準備に sec 秒だけ時間を渡す。終わったら True"""
    t = _warm[0]
    if t is None: return True
    t.join(sec); return not t.is_alive()


def gpuFree():
    """使い終わった GPU のメモリを返す（描く方と取り合わないように）"""
    if _be[0]:
        try: _be[0].t.cuda.empty_cache()                                                # PyTorch は、使い終わったメモリを自分で抱えておく（前は、VR を 1 回作ると 36 GB 抱えたままで、AI の計算が始められなかった）
        except Exception: pass


# ---------------------------------------------------------------- 格子を移す
def taps(x, n, B, sigma=0.0):
    """位置 x（画素）の重み。B = 1: なめらか（B スプライン）/ 1/3: 縁をより残す（Mitchell）。sigma > 0 なら、先に gaussian_filter（端は伸ばす）をかけてから写したのと同じ重み。戻り値 (番号 (len, k), 重み (len, k))"""
    return tapsB(x, n, B, sigma)[:2]


def tapsB(x, n, B, sigma=0.0):
    """taps と、端で止める前の最初の番号 (len)"""
    x = np.asarray(x, np.float64); i = np.floor(x).astype(np.int64); f = x - i; C = (1.0 - B) / 2.0
    def k(d):
        d = np.abs(d)
        return np.where(d < 1, ((12 - 9 * B - 6 * C) * d ** 3 + (-18 + 12 * B + 6 * C) * d ** 2 + (6 - 2 * B)) / 6.0,
                        np.where(d < 2, ((-B - 6 * C) * d ** 3 + (6 * B + 30 * C) * d ** 2 + (-12 * B - 48 * C) * d + (8 * B + 24 * C)) / 6.0, 0.0))
    g = gaussW(sigma) if sigma > 0.05 else np.ones(1); r = len(g) // 2; w = np.zeros((len(x), 4 + 2 * r))
    for m in range(-r, r + 1):
        for j in range(4): w[:, j + m + r] += g[m + r] * k(f - (j - 1))
    o = np.arange(-1 - r, 3 + r); keep = np.abs(w).max(0) > 4e-4 if len(w) else np.ones(len(o), bool); w, o = w[:, keep], o[keep]; w = w / w.sum(1, keepdims=True)
    return np.clip(i[:, None] + o[None], 0, n - 1), w.astype(np.float32), i + o[0]


class Pull:
    """粗い（または元の）格子の配列を、出力の格子の一部へなめらかに写す。短い向き（x → y → z）から順に広げる: 大きい配列での計算が z の 1 回だけになる"""
    def __init__(self, be, shape, sp, oshape, osp, B=(1.0, 1.0, 1.0), off=(0.0, 0.0, 0.0), sigma=(0.0, 0.0, 0.0)):
        self.be = be; T = [tapsB((np.arange(o) * os_ + f) / s, n, b, g) for n, s, o, os_, b, f, g in zip(shape, sp, oshape, osp, B, off, sigma)]; self.T = [t[:2] for t in T]; self._b = [t[2] for t in T]; self.shape = tuple(shape); self._c = {}
        self.lohi = [(i.min(1), i.max(1)) for i, _ in self.T]

    def _ax(self, ax, a, b):
        q = self._c.get((ax, a, b))
        if q is None:
            i, w = self.T[ax]; i, w = i[a:b], w[a:b]; lo, hi = int(i.min()), int(i.max()) + 1; be = self.be
            q = self._c[(ax, a, b)] = (lo, hi, [(be.wt(i[:, j] - lo), be.wt(w[:, j].reshape((-1,) + (1,) * (2 - ax)))) for j in range(i.shape[1]) if np.abs(w[:, j]).max() > 0])
        return q

    def taps3(self):
        """C の計算に渡す形の重み"""
        q = self._c.get("C")
        if q is None: q = self._c["C"] = NC.Taps(self.T, self.shape, self._b)
        return q

    def whole(self, a):
        """a（float32）を、出力の格子の全部へ（CPU）"""
        n = tuple(len(t[0]) for t in self.T)
        if NC.L is None: return _each(_CPU, n, (self,), lambda *q: (self(a, *q),), (np.empty(n, np.float32),))[0]
        a = NC.cont(a); o = np.empty(n, np.float32); t = self.taps3(); s = NC.i3(*a.shape); _parMap(lambda z: NC.ck(NC.L.hv_pull(NC.ptr(a), s, t.c, NC.ptr(o[z[0]:z[1]]), *z)), _slabs(0, n[0], 8)); return o

    def span(self, ax, a, b): return int(self.lohi[ax][0][a:b].min()), int(self.lohi[ax][1][a:b].max()) + 1

    def each(self, a, z, y, x):
        """a: (k, z, y, x) の k 枚を 1 枚ずつ写して返す（1 枚ずつなら、CPU の手元のメモリに収まる）。箱の中で一様な枚は、写さずに 1 つの数で返す"""
        (z0, z1, tz), (y0, y1, ty), (x0, x1, tx) = (self._ax(i, *r) for i, r in enumerate((z, y, x))); be = self.be; out = []
        for k in range(a.shape[0]):
            v = a[k, z0:z1, y0:y1, x0:x1]; m, n = float(v.min()), float(v.max())
            if n - m <= 1e-4 * max(1.0, abs(n)): out.append(0.5 * (m + n)); continue
            for ax, tt in ((2, tx), (1, ty), (0, tz)):
                p = None
                for i, w in tt:
                    u = be.take(v, i, ax); u *= w
                    if p is None: p = u
                    else: p += u
                v = p
            out.append(v)
        return out

    def __call__(self, a, z, y, x):
        """a: (…, z, y, x)。最後の 3 つの向きを写す"""
        q = [self._ax(i, *r) for i, r in enumerate((z, y, x))]; o = a[..., q[0][0]:q[0][1], q[1][0]:q[1][1], q[2][0]:q[2][1]]; be = self.be; n = a.ndim
        for ax in (2, 1, 0):
            p = None
            for i, w in q[ax][2]:
                u = be.take(o, i, n - 3 + ax); u *= w
                if p is None: p = u
                else: p += u
            o = p
        return o


class PullC(Pull):
    """Pull の CPU 用。疎な行列 × 配列の C の部品（scipy.sparse の中。BLAS は使わない）1 回で、面内（y・x）と z をそれぞれ写す。
    numpy の短い命令を何百回も呼ぶと、Python の順番待ち（GIL）で、CPU を何本使っても速くならなかった"""
    def _csr(self, k):
        q = self._c.get(k)
        if q is None:
            r = lambda ax, ab: (self.T[ax][0][ab[0]:ab[1]], self.T[ax][1][ab[0]:ab[1]])
            if k[0] == "z": i, w = r(0, k[1]); lo, hi = int(i.min()), int(i.max()) + 1; i = i - lo; lo_ = (lo, hi)
            else:
                (iy, wy), (ix, wx) = r(1, k[1]), r(2, k[2]); ly, hy, lx, hx = int(iy.min()), int(iy.max()) + 1, int(ix.min()), int(ix.max()) + 1; n = len(iy) * len(ix)
                i = ((iy - ly)[:, None, :, None] * (hx - lx) + (ix - lx)[None, :, None, :]).reshape(n, -1); w = (wy[:, None, :, None] * wx[None, :, None, :]).reshape(n, -1); lo_ = (ly, hy, lx, hx)
            q = self._c[k] = (lo_, np.arange(0, i.size + 1, i.shape[1], dtype=np.int32), i.astype(np.int32).ravel(), w.astype(np.float32).ravel())
        return q

    def prepare(self, ez, ey, ex):
        for r in ez: self._csr(("z", r))
        for a in ey:
            for b in ex: self._csr(("yx", a, b))

    def each(self, a, z, y, x):
        (z0, z1), pz, jz, wz = self._csr(("z", z)); (y0, y1, x0, x1), pp, jp, wp = self._csr(("yx", y, x)); v = a[:, z0:z1, y0:y1, x0:x1]; m, n = v.min((1, 2, 3)), v.max((1, 2, 3)); flat = n - m <= 1e-4 * np.maximum(1.0, np.abs(n)); out = [0.5 * (float(p) + float(q)) for p, q in zip(m, n)]
        on = np.flatnonzero(~flat); nz, ny, nx = z[1] - z[0], y[1] - y[0], x[1] - x[0]; kz = z1 - z0; N = ny * nx
        if not len(on): return out
        v = v if len(on) == len(flat) else v[on]; s = len(on) * kz; u = np.zeros((N, s), np.float32); _csrmv(N, v.shape[2] * v.shape[3], s, pp, jp, wp, v.reshape(s, -1).T.ravel(), u.ravel()); u = u.T.reshape(len(on), kz, N)
        for i, k in enumerate(on): o = np.zeros((nz, N), np.float32); _csrmv(nz, kz, N, pz, jz, wz, np.ascontiguousarray(u[i]).ravel(), o.ravel()); out[k] = o.reshape(nz, ny, nx)
        return out

    def __call__(self, a, z, y, x):
        q = self.each(a[None], z, y, x)[0]; return np.full((z[1] - z[0], y[1] - y[0], x[1] - x[0]), q, np.float32) if isinstance(q, float) else q


try: from scipy.sparse._sparsetools import csr_matvecs as _csrmv
except Exception: _csrmv = None
_PULL = Pull if _csrmv is None else PullC


# ---------------------------------------------------------------- 式（CPU でも GPU でも同じ）
def _sm(be, a, b, x):
    w = be.clip((x - a) * (1.0 / (b - a)), 0.0, 1.0); return w * w * (3.0 - 2.0 * w)


def tone(be, H, X, G, K):
    """濃さの目盛り t（0〜226）と、硬い物の重み（金属・石灰化）。H: CT 値 / X: 硬い画素の割合（無い所は None）/ G(名前): その場所の粗い地図の値（無ければ None）/ K: 定数"""
    lo = lambda v, a: max(v, a) if isinstance(v, float) else be.clip(v, a, None); bl = G("B"); bo = G("bone"); myo = K["myo"]
    if bo is not None: bo = be.clip(bo, 0.0, 1.0); bl = bl + bo * ((min(bl, myo + 200.0) if isinstance(bl, float) else be.clip(bl, None, myo + 200.0)) - bl)      # 骨は造影されない → 造影の濃さに合わせず、心筋 + 200 HU を「200」に
    d = H - myo; t = T_MYO + be.clip(d, None, 0.0) * ((T_MYO - T_FAT) / max(myo - K["fat"], 40.0)) + be.clip(d, 0.0, None) * ((T_BLOOD - T_MYO) / lo(bl - myo, 20.0))
    q = G("Q")
    if q is not None: l = G("L"); l = min(max(l, 0.0), 1.0) if isinstance(l, float) else be.clip(l, 0.0, 1.0); t = t + q * (be.clip(t, None, T_MYO) * (1.0 - l) + T_BLOOD * l - t)      # 造影の入っていない部屋は、AI の形で
    if bo is not None: q = be.clip(t - 140.0, 0.0, None); t = t + bo * (86.0 * (1.0 - be.exp(q * (-1.0 / 110.0))) - q)      # 骨は固いので、ふちですぐ上限に張り付いて面の向きが分からなくなる → 上限へゆっくり近づける
    t = be.clip(t, 0.0, T_SOFT_MAX); e = _sm(be, 112.0, 145.0, t); wt = G("wT"); W = wt + e * (G("wB") - wt)
    if bo is not None: W = be.maximum(W + 0.0 * t if isinstance(W, float) else W, bo * be.clip(2.0 - 150.0 / be.clip(t, 1.0, None), 0.0, 1.0))      # 骨のまわりの筋肉は薄く。150 から下へ 2 倍の傾きで（急に 0 へ落とすと骨の面に段々が付く）
    t = t * (min(max(W, 0.0), 1.0) if isinstance(W, float) else be.clip(W, 0.0, 1.0))
    if X is None: return t, bo, None, None, None
    x = _sm(be, 0.12, 0.40, X); c = x * (1.0 - be.clip(G("noCalc") * 1.3 - 0.15, 0.0, 1.0)); c = c if bo is None else c * (1.0 - bo)      # 骨の固い所は石灰化にしない
    g = G("gate"); m = G("metal"); cm = mc = None
    if m is not None: m = _sm(be, 0.15, 0.5, m); cm = x * m * g * K["vm"]; mc = _sm(be, 0.02, 0.15, X) * m * g * K["vm"]; c = c * (1.0 - m)      # mc: 金属の色だけは、ぼけたふちにも付ける（血液の色が針金のふちに混じって、桃色に見えた）
    return t, bo, cm, c * g * K["vc"], mc


def _paint(be, H, X, G, K, store):
    """1 つの箱を塗る。store(番号, 値 0〜255)"""
    t, bo, cm, cc, mc = tone(be, H, X, G, K); k = G("OB"); k = min(max(k, 0.0), 1.0) if isinstance(k, float) else be.clip(k, 0.0, 1.0); f = _sm(be, 84.0, 52.0, t) * (1.0 - k)
    if bo is not None: f = f * (1.0 - bo)
    if K["outer"]: f = f * 0.45
    q = G("tint")
    if q is not None: f = f * (1.0 - be.clip(q * 1.5, 0.0, 1.0))
    ft = G("FT") if K["outer"] else None
    if ft is not None: f = be.maximum(f + 0.0 * ft, ft * 0.78)
    A = G("AT")
    if not K["outer"]: q = _sm(be, 108.0, 140.0, t); A = A + (q if bo is None else be.maximum(q, bo)) * (G("AB") - A)      # 骨は影を 1 種類に（深さで影が切り替わると、平らな面に等高線が出る）
    A = A * 255.0
    for c in range(3):
        p = G("T%d" % c); p = p + k * (G("C%d" % c) - p); p = p + f * (K["fatCol"][c] - p)
        if mc is not None: p = p + mc * (K["metalCol"][c] - p)
        if cc is not None: p = p + cc * (K["calcCol"][c] - p)
        store(c, p * A)
    if cc is not None: q = cc if cm is None else cc + cm; t = t + be.clip(q, None, 1.0) * (T_HARD - t)
    store(3, t + 0.5)


def _tiles(shp, size):
    """箱の切れ目: [(z の区間…), (y の…), (x の…)]"""
    return [[(n * i // k, n * (i + 1) // k) for i in range(k)] for n, k in ((m, max(1, int(round(m / s)))) for m, s in zip(shp, size))]


def _boxes(shp, size):
    """箱の一覧: [(z0, z1, y0, y1, x0, x1)]"""
    z, y, x = _tiles(shp, size); return [a + b + c for a in z for b in y for c in x]


def _bySlab(fn, n, t=np.float32):
    """fn(z の区間) の結果（要素ごとの計算）を、塊ごとに同時に計算して 1 つの配列に（t: 型）"""
    o = np.empty(n, t)
    def job(ab): o[slice(*ab)] = fn(slice(*ab))
    _parMap(job, _slabs(0, n[0], 4)); return o


def _ready(P, ed):
    """重みを先に作る（ワーカーで取り合わない）"""
    if isinstance(P, PullC): P.prepare(*ed); return
    for i in range(3):
        for r in ed[i]: P._ax(i, *r)


def _each(be, shp, pulls, fn, out):
    """fn(z, y, x) の結果を out（配列の組）へ。CPU は箱に分けて同時に、GPU はまとめて 1 回"""
    if be is not _CPU: return fn(*((0, n) for n in shp))
    ed = _tiles(shp, TILE); [_ready(P, ed) for P in pulls]
    def job(q):
        sl = tuple(slice(*r) for r in q); r = fn(*q)
        for o, v in zip(out, r):
            if v is not None: o[sl] = v
    _parMap(job, [(z, y, x) for z in ed[0] for y in ed[1] for x in ed[2]]); return out


def occlude(be, op, h, amount=0.75):
    """くぼみの暗さ（1 = 明るい）。まわりがどれだけ不透明な物で囲まれているかを、3 つの広さで見る（平らな面 = 半分）。物の奥深く（切り口になる所）は、囲まれていても暗くしない。
    広いぼかし（4・9 mm）は、半分の細かさの格子で計算して戻す（なめらかな物なので答えはほぼ同じ。計算は 1/8）"""
    n = tuple(op.shape); a = op
    if be is _CPU and NC.L is not None:
        op = NC.cont(op); m = tuple((k + 1) // 2 for k in n); a = np.empty(m, np.float32); _parMap(lambda z: NC.ck(NC.L.hv_half(NC.ptr(op), NC.ptr(a), NC.i3(*n), *z)), _slabs(0, m[0], 4)); up = _PULL(be, m, (2.0 * h,) * 3, n, (h,) * 3, off=(-0.5 * h,) * 3); t = up.taps3(); hn, on = NC.i3(*m), NC.i3(*n); o = np.empty(n, np.float32)
        w4, w9 = (_gaussF(a, (s * s - 0.6 * h * h) ** 0.5 / (2.0 * h)) for s in (4.0, 9.0)); b15, b13 = _gaussF(op, 1.5 / h), _gaussF(op, 1.3 / h); _parMap(lambda b: NC.ck(NC.L.hv_occl(NC.ptr(w4), NC.ptr(w9), hn, t.c, NC.ptr(b15), NC.ptr(b13), NC.ptr(o), on, float(amount), NC.i3(*b))), _boxes(n, TILE)); return o
    for ax in range(3): i = np.minimum(np.arange(2 * ((n[ax] + 1) // 2)), n[ax] - 1); a = 0.5 * (be.take(a, be.wt(i[0::2]), ax) + be.take(a, be.wt(i[1::2]), ax))
    up = (_PULL if be is _CPU else Pull)(be, tuple(a.shape), (2.0 * h,) * 3, n, (h,) * 3, off=(-0.5 * h,) * 3); w4, w9 = (be.gauss(a, (s * s - 0.6 * h * h) ** 0.5 / (2.0 * h)) for s in (4.0, 9.0)); b15, b13 = be.gauss(op, 1.5 / h), be.gauss(op, 1.3 / h)      # 戻す時のならし（B スプライン）の分だけ、ぼかしを弱く
    def fn(*q):
        sl = tuple(slice(*r) for r in q); f = lambda b: be.clip((b - 0.55) * 2.2, -0.35, 1.0); o = f(b15[sl]) * 0.30 + f(up(w4, *q)) * 0.40 + f(up(w9, *q)) * 0.30
        v = be.clip(1.0 - amount * o, 0.25, 1.15); d = _sm(be, 0.82, 0.97, b13[sl]); return (v + d * (0.90 - v),)
    return _each(be, n, (up,), fn, (np.empty(n, np.float32),) if be is _CPU else None)[0]


# ---------------------------------------------------------------- CT をきれいに（下ごしらえ）
def _up2(be, u, n, m):
    """(k, y, x) を縦横 2 倍に（まっすぐつなぐ）"""
    for ax, q in ((1, n), (2, m)):
        x = np.arange(q) / 2.0; i = np.minimum(x.astype(np.int64), u.shape[ax] - 1); j = np.minimum(i + 1, u.shape[ax] - 1); f = be.wt((x - np.floor(x)).astype(np.float32).reshape((1, -1, 1) if ax == 1 else (1, 1, -1))); a = be.take(u, be.wt(i), ax); u = a + f * (be.take(u, be.wt(j), ax) - a)
    return u


def _grad2(be, m):
    """中央の差（端は片側の差）"""
    o = []
    for ax in (1, 2): n = m.shape[ax]; i = np.arange(n); a, b = np.minimum(i + 1, n - 1), np.maximum(i - 1, 0); o.append((be.take(m, be.wt(a), ax) - be.take(m, be.wt(b), ax)) * be.wt((1.0 / np.maximum(a - b, 1)).astype(np.float32).reshape((1, -1, 1) if ax == 1 else (1, 1, -1))))
    return o


def sliceFlow(be, p, q, px):
    """となり合うスライスの組 p → q（どれも (k, y, x)）で、形がどちらへ何画素動いたか（dy, dx）。粗い絵から細かい絵へ（Lucas–Kanade 法）。px = 画素の大きさ（mm）"""
    dy = None
    for f in (4, 2):
        P, Q = be.blur2(p, 0.5 * f)[:, ::f, ::f], be.blur2(q, 0.5 * f)[:, ::f, ::f]
        if be is _CPU: P, Q = np.ascontiguousarray(P), np.ascontiguousarray(Q)
        dy, dx = (0.0 * P, 0.0 * P) if dy is None else (2.0 * _up2(be, u, P.shape[1], P.shape[2]) for u in (dy, dx)); w = max(1.0, 3.0 / (px * f))
        for _ in range(5):
            A, B = be.warp2(P, -0.5 * dy, -0.5 * dx), be.warp2(Q, 0.5 * dy, 0.5 * dx); e = B - A; gy, gx = _grad2(be, 0.5 * (A + B))
            yy, xx, xy, ye, xe = (be.blur2(u, w) for u in (gy * gy, gx * gx, gy * gx, gy * e, gx * e)); yy = yy + 100.0; xx = xx + 100.0; det = yy * xx - xy * xy
            dy = be.blur2(dy - be.clip((xx * ye - xy * xe) / det, -1.0, 1.0), 0.7); dx = be.blur2(dx - be.clip((yy * xe - xy * ye) / det, -1.0, 1.0), 0.7)
    cap = 12.0 / px; return tuple(be.clip(2.0 * _up2(be, u, p.shape[1], p.shape[2]), -cap, cap) for u in (dy, dx))


def fillSlices(a, n, px, lo, hi, extra=None, be=None, need=None):
    """厚いスライスの間に n - 1 枚を足す。上下の形の動きに沿ってつなぐ（そのまま混ぜると、斜めの血管が階段になる）。動きは lo〜hi の CT 値だけで測る。
    extra: 同じ動きでつなぐほかの配列（ほとんどの所が 0 の物）。need(始まり, 終わり): そのスライスの間で見える所（y, x のマスク）。CPU の時だけ使い、ほかの所は動きを測らずに混ぜる。戻り値: (a, extra)。GPU（be）の時は、どれも GPU の配列"""
    be = be or _CPU; nz = a.shape[0]; ims = [a] + ([] if extra is None else [extra]); shp = ((nz - 1) * n + 1,) + tuple(a.shape[1:]); cpu = be is _CPU; out = [np.empty(shp, np.float32) if cpu else be.t.empty(shp, device=be.dev) for _ in ims]
    for o, im in zip(out, ims): o[::n] = im
    inC = cpu and NC.L is not None
    if inC: a = NC.cont(a); ims = [a] + ([] if extra is None else [NC.cont(extra)]); n3 = NC.i3(*a.shape); al = np.ones(a.shape[1:], bool)
    def part(ab):
        from scipy import ndimage
        if inC: p, q = ab; w = al if need is None else NC.cont(need(p, q), bool); NC.ck(NC.L.hv_fill(NC.ptr(a), None if extra is None else NC.ptr(ims[1]), NC.ptr(out[0]), None if extra is None else NC.ptr(out[1]), n3, p, q, n, float(px), float(lo), float(hi), NC.ptr(w))); return
        p, q = ab; w = need(p, q); X = None
        for i in range(1, n):
            f = i / float(n)
            for o, im in zip(out, ims): np.multiply(im[p:q], 1.0 - f, out=o[p * n + i:q * n + i:n]); o[p * n + i:q * n + i:n] += f * im[p + 1:q + 1]
        ys, xs = np.flatnonzero(w.any(1)), np.flatnonzero(w.any(0))
        if not len(ys): return
        r = int(np.ceil(14.0 / px)) + 1; y0, x0 = max(0, ys[0] - r), max(0, xs[0] - r); c = (slice(y0, ys[-1] + r + 1), slice(x0, xs[-1] + r + 1)); w = w[c]; g = np.clip(a[(slice(p, q + 1),) + c], lo, hi); dy, dx = sliceFlow(be, g[:-1], g[1:], px); k, h, m = dy.shape
        for o, im in zip(out, ims):
            v = w
            if im is not a:                                                            # 硬い画素: 近くに無い所は 0 のまま
                e = (im[(slice(p, q + 1),) + c] > 0).any(0)
                if not e.any(): continue
                d = int(np.ceil(max(np.abs(dy).max(), np.abs(dx).max()))) + 1; v = ndimage.maximum_filter(e, 2 * d + 1) & w
            ix = np.flatnonzero(v)
            if not len(ix): continue
            yy, xx = ((ix // m).astype(np.float32), (ix % m).astype(np.float32)); C = np.empty((2, len(ix)), np.float32); B = np.empty(len(ix), np.float32); D = np.empty(len(ix), np.float32)
            for j in range(k):
                ey, ex = dy[j].ravel()[ix], dx[j].ravel()[ix]; A0, A1 = im[p + j][c], im[p + j + 1][c]
                for i in range(1, n):
                    f = i / float(n); C[0] = yy - f * ey; C[1] = xx - f * ex; ndimage.map_coordinates(A0, C, order=1, mode="nearest", output=B); C[0] = yy + (1.0 - f) * ey; C[1] = xx + (1.0 - f) * ex; ndimage.map_coordinates(A1, C, order=1, mode="nearest", output=D)
                    B *= 1.0 - f; D *= f; B += D; z = o[(p + j) * n + i][c]; z[v] = B
    def job(ab):
        if inC or (cpu and need is not None): return part(ab)
        p, q = ab; g = be.clip(a[p:q + 1], lo, hi); dy, dx = sliceFlow(be, g[:-1], g[1:], px)
        for i in range(1, n):
            f = i / float(n)
            for o, im in zip(out, ims): o[p * n + i:q * n + i:n] = (1.0 - f) * be.warp2(im[p:q], -f * dy, -f * dx) + f * be.warp2(im[p + 1:q + 1], (1.0 - f) * dy, (1.0 - f) * dx)
    k = 4 if cpu else max(4, int(min(0.3 * be.free(), WORK) / (a.shape[1] * a.shape[2] * 4.0 * 24.0))); L = [(p, min(nz - 1, p + k)) for p in range(0, nz - 1, k)]
    if cpu: _parMap(job, L)
    else: [job(q) for q in L]
    return out[0], (None if extra is None else out[1])


def edgeKeepGPU(be, a, size, eps):
    """縁を残してざらつきだけをならす（logic_vrbake.edgeKeep と同じ式）"""
    def box(u):
        for ax, n in enumerate(size): u = u if n < 2 else be.conv(u, np.full(int(n), 1.0 / n), ax)
        return u
    m = box(a); v = (box(a * a) - m * m).clamp_(min=0.0); k = v / (v + eps); del v
    b = box(m * (1.0 - k)); del m
    return box(k) * a + b


def noiseGPU(be, a, sp, m):
    """ざらつきの大きさ（HU）: 臓器の中（m）の、2.5 mm の窓の中のばらつきの中央値。となりどうしの差から測ると、CT の再構成で画素どうしが似ているぶん小さく出る（41 HU が 14 HU に）。測れない時は None"""
    F = be.t.nn.functional; k = [max(1, 2 * int(round(2.5 / s)) + 1) for s in sp]; box = lambda u: F.avg_pool3d(u[None, None], k, 1, [q // 2 for q in k], count_include_pad=False)[0, 0]
    f = box(be.f32(m)) > 0.999
    if int(f.sum()) < 2000: return None
    u = a - a.mean(); mu = box(u); v = (box(u * u) - mu * mu).clamp_(min=0.0)[f]; return float(v[:: max(1, v.numel() // 1000000)].sqrt().median())


def likeMean(be, a, sig, sp, n=64, r=3.0, seed=0):
    """形の似ている所どうしの平均（Non-local means）: 各画素を、半径 r mm の中の n 組の画素と比べて、まわり 3×3×3 の形がざらつき（sig HU）の範囲で同じものだけを平均する。縁・細い物は、同じ縁に沿った所どうしが平均されるので、ぼけない。GPU だけ（CPU では 1 分かかる）"""
    t = be.t; q = [int(r // s) for s in sp]; P = np.stack(np.meshgrid(*[np.arange(-i, i + 1) for i in q], indexing="ij"), -1).reshape(-1, 3); d = np.sqrt(((P * np.asarray(sp)) ** 2).sum(1)); z, y, x = P.T; ok = ((z > 0) | ((z == 0) & ((y > 0) | ((y == 0) & (x > 0))))) & (d <= r); P, d = P[ok], d[ok]
    if len(P) > n: w = 1.0 / (1.0 + d); P = P[np.random.RandomState(seed).choice(len(P), n, replace=False, p=w / w.sum())]
    k = 1.0 / (max(sig, 1.0) * 2.0 ** 0.5); m0 = float(a.mean()); p = ((a - m0) * k).half(); A = p.float(); W = t.ones_like(A); shp = a.shape
    for s in P.tolist():
        u, v = tuple(slice(max(0, -i), m - max(0, i)) for i, m in zip(s, shp)), tuple(slice(max(0, i), m - max(0, -i)) for i, m in zip(s, shp)); pu, pv = p[u], p[v]; D = (pu - pv).clamp_(-12, 12); D.mul_(D)
        w = t.nn.functional.avg_pool3d(D[None, None], 3, 1, 1, count_include_pad=False)[0, 0].sub_(1.0).clamp_(min=0).mul_(-2.0).exp_(); A[u] += w * pv; A[v] += w * pu; W[u] += w; W[v] += w
    return A.div_(W).div_(k).add_(m0)


def seedNear(be, seed, r):
    """GPU: いちばん近い種（seed > 0 の画素）の値と、そこまでの距離（画素）。r 画素より遠い所は 0・1e9。向きごとの飛び石（jump flooding）で、2 のべき乗の歩幅で種を伝える"""
    t = be.t; n = tuple(seed.shape); N = n[0] * n[1] * n[2]; P = t.arange(N, dtype=t.int32, device=be.dev).reshape(n); best = t.where(seed > 0, P, -1); D = t.where(seed > 0, 0.0, 1e9); ax = [t.arange(m, dtype=t.int32, device=be.dev).reshape([-1 if i == k else 1 for i in range(3)]) for k, m in enumerate(n)]; del P
    s = 1
    while s * 2 <= r: s *= 2
    steps = []
    while s >= 1: steps.append(s); s //= 2
    for s in steps + [2, 1]:
        for k in range(3):
            for g in (s, -s):
                if n[k] <= s: continue
                a, b = [slice(None)] * 3, [slice(None)] * 3; a[k], b[k] = (slice(0, n[k] - s), slice(s, None)) if g > 0 else (slice(s, None), slice(0, n[k] - s)); a, b = tuple(a), tuple(b); c = best[b].clone(); q = [x[a] if x.shape[k] == n[k] else x for x in ax]
                z = t.div(c, n[1] * n[2], rounding_mode="floor"); y = t.div(c, n[2], rounding_mode="floor") - z * n[1]; x = c - (z * n[1] + y) * n[2]; d = (z - q[0]).float() ** 2 + (y - q[1]).float() ** 2 + (x - q[2]).float() ** 2; d = t.where(c < 0, 1e9, d); m = d < D[a]; best[a] = t.where(m, c, best[a]); D[a] = t.where(m, d, D[a])
    ok = (best >= 0) & (D <= float(r) ** 2); v = t.where(ok, seed.reshape(-1)[best.clamp(min=0).long()], t.zeros((), dtype=seed.dtype, device=be.dev)); return v, t.where(ok, D.sqrt(), 1e9)


FINE_H = 0.75                                                                         # 色分けの細かい地図の画素（mm。強い GPU だけ）


def fineShape(src): return tuple(int(np.ceil((m - 1) * s / FINE_H)) + 1 for m, s in zip(src.shape, src.sp))


def nearFine(be, src, lo=(0, 0, 0), hi=None):
    """内側の面の色（nearB = いちばん近い「血液の入る臓器」）を、0.75 mm の格子で。1.5 mm の地図では、薄い壁（大動脈基部・中隔）の裏側の部屋の色がにじんだ → CT で本当に造影されている画素だけを種にして、いちばん近い種の臓器にする。lo・hi: 格子の中の範囲（画素）"""
    t = be.t; h2 = FINE_H; hi = fineShape(src) if hi is None else hi; n = tuple(b - a for a, b in zip(lo, hi)); off = tuple(a * h2 for a in lo); C = Pull(be, src.shape, src.sp, n, (h2,) * 3, off=off, sigma=tuple(0.35 / s if 0.35 / s > 0.3 else 0.0 for s in src.sp))(src.dev(be, "hu"), *((0, m) for m in n))
    L = src.dev(be, "lab2"); best = t.full(n, 0.5, device=be.dev); lab = t.zeros(n, dtype=t.uint8, device=be.dev); up = Pull(be, src.lab.shape, (src.h,) * 3, n, (h2,) * 3, off=off)
    for i, k, side in src.organs:                                                       # なめらかに 2 倍にして、いちばん大きい臓器を取る（境目がかくかくしない）
        m = L == i
        if not bool(m.any()): continue
        v = up(m.float(), *((0, q) for q in n)); q = v > best - (0.15 if k == "cor" else 0.0); best = t.where(q, v, best); lab = t.where(q, i, lab).to(t.uint8)
    thr = np.full(256, 1e9, np.float32); real = []; low = []
    for i, k, side in src.organs:
        if not side: continue
        if src.trust.get(k, 1.0) >= 0.5: thr[i] = src.myo + 0.5 * (max(src.level.get(k, src.bL), src.myo + 25.0) - src.myo); real.append(i)
        else: thr[i] = -1e9; low.append(i)
    sd = t.where(C > be.wt(thr)[lab.long()], lab, 0).to(t.uint8); del C; isL = t.zeros(n, dtype=t.bool, device=be.dev)
    for i in low: isL |= sd == i
    R = 18.0 / h2; nb, d = seedNear(be, t.where(isL, 0, sd).to(t.uint8), R)
    if low: nl, dl = seedNear(be, t.where(isL, sd, 0).to(t.uint8), R); q = ~((d * h2 < dl * h2 + 1.5) & ~isL | (d * h2 < 1.65)); nb = t.where(q, nl, nb)      # 造影された部屋の方を 1.5 mm 優先（VRSource._regions と同じ決まり）
    return nb


def edtNear(jobs, h):
    """いくつもの「いちばん近い所までの距離（mm）」を同時に。jobs: {名前: (マスク, r mm, ラベルか None)}。r より遠い所は 999（要らないので正しく計算しない → 体軸の向きの塊に分けられる）。
    戻り値 {名前: 距離} / ラベルを渡した時は {名前: (いちばん近い画素のラベル, 距離)}。r 以内は全体で計算した時と同じ"""
    from scipy import ndimage
    R = {}; W = []; ok = {}
    for k, (m, r, lab) in jobs.items():
        m = np.ascontiguousarray(m)
        if lab is not None and id(lab) not in ok: ok[id(lab)] = lab.dtype == np.int16 and lab.flags.c_contiguous and 0 <= int(lab.min()) <= int(lab.max()) < 32
        d = np.full(m.shape, 999.0, np.float32); L = None if lab is None else np.zeros(m.shape, lab.dtype); R[k] = d if lab is None else (L, d); pad = int(np.ceil(r / h)) + 1; W += [(m, r, lab, d, L, pad, ab) for ab in _slabs(0, m.shape[0], max(6, pad))]
    def job(q):
        m, r, lab, d, L, pad, (a, b) = q; n = int(r / h + 1e-9)
        if NC.L is not None and (1 if lab is None else 32) * n * n < 16000 and (lab is None or ok[id(lab)]):
            k = int((r / h) ** 2 + 1e-9); T = np.full(k + 2, 999.0, np.float32); T[:k + 1] = h * np.sqrt(np.arange(k + 1)); NC.ck(NC.L.hv_edt(NC.ptr(m, bool), NC.ptr(lab, np.int16), NC.ptr(d), NC.ptr(L), NC.i3(*m.shape), a, b, pad, n, k, NC.ptr(T))); return
        c, e = max(0, a - pad), min(m.shape[0], b + pad); s = m[c:e]; bb = _bbox3(s)
        if bb is None: return
        y, x = (slice(max(0, bb[i].start - pad), min(m.shape[i], bb[i].stop + pad)) for i in (1, 2)); s = s[:, y, x]; z = slice(a - c, b - c)
        n = int(r / h + 1e-9); S = 1 if lab is None else 32                            # S: 距離の 2 乗の下の桁に、ラベル（31 まで）を入れて運ぶ
        if S * n * n < 16000 and (lab is None or 0 <= int(lab.min()) <= int(lab.max()) < S):
            v = _sepNear(np.where(s, np.int16(0) if lab is None else lab[c:e, y, x].astype(np.int16), np.int16(16000)), (n,) * 3, [(S * np.arange(n + 1) ** 2).astype(np.int16)] * 3)[z]; k = int((r / h) ** 2 + 1e-9); T = np.full(k + 2, 999.0, np.float32); T[:k + 1] = h * np.sqrt(np.arange(k + 1))
            if lab is not None: g = v & 31; v = v >> 5; g[v > k] = 0; L[a:b, y, x] = g
            d[a:b, y, x] = T[np.minimum(v, np.int16(k + 1))]; return
        if lab is None: v = ndimage.distance_transform_edt(~s, sampling=h)[z]
        else: v, ix = ndimage.distance_transform_edt(~s, sampling=h, return_indices=True); v = v[z]; L[a:b, y, x] = lab[c:e, y, x][tuple(i[z] for i in ix)]
        v[v > r] = 999.0; d[a:b, y, x] = v
    _parMap(job, W); return R


def evenDist(do, di, h, tol=1.5, sg=2.0, n=6, cap=9.0, be=None):
    """AI のラベルの箱の段々をならした距離（mm、中は −）。do・di: ラベルの外・中での、ラベルのふちまでの距離（edtNear）
    AI の速い版のラベルは 3 mm の箱でできている。CT で境目の見えない所（大動脈の壁と縦隔など）の外観は、ラベルの形がそのまま出て階段になる → ふちの ± tol mm の中で、いちばんなめらかな面を探す
    （ならす → 元の距離の ± tol に戻す、のくり返し。架空の大動脈の正解と比べて、面の向きのずれの中央値 18 → 3 度・位置のずれの SD 0.8 → 0.5 mm）。be: GPU で計算する時の入れ物（答えは 0.01 mm まで同じ）"""
    f0 = np.empty(do.shape, np.float32); _eachSlab(do.shape[0], lambda s: np.subtract(np.where(do[s] > 0.0, np.minimum(do[s], cap), h - np.minimum(di[s], cap)), 0.5 * h, out=f0[s], casting="unsafe")); bb = _bboxOf(lambda s: (f0[s] < cap - h) & (f0[s] > h - cap), len(f0))
    if bb is None: return do
    p = int(np.ceil(2.0 * sg / h)); sl = tuple(slice(max(0, b.start - p), min(m, b.stop + p)) for b, m in zip(bb, f0.shape)); g = f0[sl]; f = None
    if be is not None:
        try:
            with be.t.no_grad():
                G = be.arr(g); F = G
                for s in (sg,) * n + (1.0,): F = be.t.minimum(be.t.maximum(be.gauss(F, (s / h,) * 3), G - tol), G + tol)
                f = F.cpu().numpy()
        except Exception as e: print("ふちをならす計算（GPU）→ CPU で:", e); gpuFree()
    if f is None:
        f = g; t = np.float32(tol)
        if NC.L is not None: f = g = NC.cont(g); b = [np.empty(g.shape, np.float32) for _ in range(2)]
        for i, s in enumerate((sg,) * n + (1.0,)):
            if NC.L is not None: f = NC.gauss3(f, None, (s / h,) * 3, _parMap, _slabs, b[i % 2], g, tol); continue      # ならす・戻す を 1 回で
            v = f = _gauss(f, s / h); _eachSlab(v.shape[0], lambda q: np.clip(v[q], g[q] - t, g[q] + t, out=v[q]))
    out = np.empty(do.shape, np.float32); _eachSlab(len(do), lambda s: np.copyto(out[s], do[s])); v = out[sl]; _eachSlab(v.shape[0], lambda q: np.copyto(v[q], f[q] + np.float32(0.5 * h), where=g[q] < cap - h)); return out


def _bboxOf(fn, n):
    """fn(z の区間) が返すマスク全体の、0 でない所を含む範囲（_bbox3 と同じ）。塊ごとに同時に"""
    def job(ab): b = _bbox3(fn(slice(*ab))); return b and (slice(b[0].start + ab[0], b[0].stop + ab[0]),) + b[1:]
    B = [b for b in _parMap(job, _slabs(0, n, 8)) if b is not None]; return tuple(slice(min(b[i].start for b in B), max(b[i].stop for b in B)) for i in range(3)) if B else None


def _eachSlab(n, fn):
    """要素ごとの計算を、体軸の向きの塊に分けて同時に（大きい配列の簡単な式は、1 つの CPU だと距離の計算より遅い）"""
    _parMap(lambda ab: fn(slice(*ab)), _slabs(0, n, 8))


def nearestLabel(m, lab, q):
    """q の画素ごとに、m の中でいちばん近い画素のラベル（遠くても正しい）"""
    if NC.L is not None and lab.dtype == np.int16 and m.any():                          # 22 画素までは距離の計算で（ほとんど全部）。もっと遠い所だけ、点の木で
        L, d = edtNear({"x": (m, 22.0, lab)}, 1.0)["x"]; v = L[q]; far = d[q] > 22.0
        if not far.any(): return v
        z = np.zeros(q.shape, bool); z[tuple(c[far] for c in np.nonzero(q))] = True; v[far] = _nearTree(m, lab, z); return v
    return _nearTree(m, lab, q)


def _nearTree(m, lab, q):
    from scipy import ndimage
    from scipy.spatial import cKDTree
    P = np.argwhere(m & ~ndimage.binary_erosion(m)); return lab[tuple(P[cKDTree(P, balanced_tree=False, compact_nodes=False).query(np.argwhere(q), workers=-1)[1]].T)]


# ---------------------------------------------------------------- 塗る
TILE = (24, 72, 72)
COARSE = ("lab", "near", "nearB", "wBlood", "wTissue", "wOuter", "wBone", "wBoneT", "bNear", "B", "Q", "L", "noCalc", "metalNear", "C", "hardC")
BASE = ("B", "wT", "wB", "OB", "AT", "AB", "C0", "C1", "C2", "T0", "T1", "T2")


def _lutG(be, v, i, s, par=False):
    """番号の地図 i を値 v に置きかえてから、ぼかす（1 枚を 1 つのスレッドで。par: 1 枚を分けて同時に）"""
    if be is not _CPU: return be.gauss(be.lut(v, i), s)
    if NC.L is not None and i.dtype == np.int16 and 0 <= int(i.min()) and int(i.max()) < len(v): return NC.gauss3(NC.cont(i, np.int16), NC.cont(v), (s,) * 3, *((_parMap, _slabs) if par else (None, None)))
    from scipy import ndimage
    q = np.asarray(v, np.float32)[i]; return _gauss(q, s) if par else ndimage.gaussian_filter(q, s)


def _ctxC(F, names, tc, K, vis=None):
    """C の色塗り（hv_paint）に渡す入れ物と、計算が終わるまで持っておく配列"""
    p = NC.Paint(); keep = [tc]
    for i, k in enumerate(NC.CH):
        if k in names and F.get(k) is not None: a = NC.cont(F[k]); keep.append(a); p.map[i] = NC.ptr(a); p.cn = NC.i3(*a.shape, 0)
    p.tc = tc.c; p.myo, p.fat, p.vm, p.vc, p.outer = float(K["myo"]), float(K["fat"]), K["vm"], K["vc"], int(K["outer"])
    for k in ("fatCol", "metalCol", "calcCol"): setattr(p, k, (NC.ctypes.c_float * 3)(*K[k]))
    return p, keep


def _runC(p, boxes): import ctypes; r = ctypes.byref(p); _parMap(lambda b: NC.ck(NC.L.hv_paint(r, NC.i3(*b))), boxes)


TONE = ("B", "wT", "wB", "bone", "Q", "L", "noCalc", "gate", "metal")


def _maps(be, S, vis, col, tcol, tint, outer):
    """臓器ごとの表示・色を、粗い格子の地図にする。S: VRSource の粗い地図（見ている範囲だけ）"""
    n, nb = S["near"], S["nearB"]; h = S["h"]; cpu = be is _CPU; E = (lambda fn: _bySlab(fn, n.shape)) if cpu else (lambda fn: fn(slice(None)))
    if cpu: n, nb = NC.cont(n, np.int16), NC.cont(nb, np.int16)
    k = max(i for i, _, _ in S["organs"]) + 1; v = np.ones(k, np.float32); F = {}
    for i, key, _ in S["organs"]: v[i] = 1.0 if vis.get(key, True) else 0.0
    V = None if v.min() > 0.5 else _lutG(be, v, n, 0.8 / h); bone = S["wBone"] is not None; bon = bool(vis.get("bone", False)) and bone
    if V is not None: V0 = V; V = E(lambda s: be.clip((V0[s] - 0.5) * 3.0 + 0.5, 0.0, 1.0))
    one = lambda w, b: E(lambda s: S[w][s] * (1.0 if V is None else V[s]) * (S[b][s] if bone else 1.0))
    F["wB"] = one("wOuter" if outer else "wBlood", "wBone"); F["wT"] = one("wOuter" if outer else "wTissue", "wBoneT")
    if bon: q = S["bNear"]; F["bone"] = be.clip(be.gauss(be.f32(q), 0.8 / h) * 1.6, 0.0, 1.0); ib = S["key"]["bone"]; n, nb = be.where(q, ib, n), be.where(q, ib, nb)
    C = np.asarray(col, np.float32); TC = np.asarray(tcol, np.float32)
    L = [(f"{nm}{c}", a[:, c], i) for nm, a, i in (("C", C, nb), ("T", TC, n)) for c in range(3)]
    def paint(q): F[q[0]] = _lutG(be, q[1], q[2], 0.9 / h)
    if be is _CPU: _parMap(paint, L)                                                     # 6 枚を同時に
    else: [paint(q) for q in L]
    if tint:
        q = np.zeros(tuple(n.shape), np.float32)
        for hit, cc in tint:
            q[hit] = 1.0; hb = be.arr(hit)
            for nm in "CT":
                for c in range(3): F[f"{nm}{c}"] = be.where(hb, be.arr(np.full((1, 1, 1), float(cc[c]), np.float32)), F[f"{nm}{c}"])
        F["tint"] = be.arr(q)
    if S["metalNear"] is not None and bool(S["metalNear"].any()): F["metal"] = be.gauss(be.f32(S["metalNear"]), 0.6 / h)
    F["B"] = S["B"]; F["noCalc"] = S["noCalc"]; F["gate"] = E(lambda s: be.clip(S["wBlood"][s] * (S["wBone"][s] if bone and not bon else 1.0), 0.0, 1.0))
    if S["hasAI"]: F["Q"], F["L"] = S["Q"], S["L"]
    if outer and S.get("fatOn"):                                                         # 自然の色の外観: 心臓の面のすぐ外の脂肪の厚み（CT の値から。肺 = 脂肪より低い値 は数えない）→ 溝の脂肪を黄色く
        q = np.zeros(k, np.float32); q[list(S["fatOn"])] = 1.0; C = S["C"]; fat, myo = S["fat"], S["myo"]
        w = be.gauss(E(lambda s: _sm(be, fat - 45.0, fat - 15.0, C[s]) * (1.0 - _sm(be, myo - 75.0, myo - 45.0, C[s]))), 4.0 / h); q = _lutG(be, q, n, 1.2 / h); F["FT"] = E(lambda s: _sm(be, 0.32, 0.58, w[s]) * q[s])
    return F


def compose(src, out, vis, col, tcol, fatCol, metalCol, calcCol, tint=None, ao=0.75, outer=False, grid=None, be=None):
    """out（z,y,x,4 の uint8）に、色（影を焼き込み済み）と目盛り t を書く。src: VRSource。中身の説明は VRSource.compose"""
    be = be or _CPU; cpu = be is _CPU; off, g, shp = ((0.0, 0.0, 0.0), src.g, src.oshape) if grid is None else grid; h = src.h; cs = src.lab.shape; off = np.asarray(off, float)
    # 見ている範囲 + 影の届く 27 mm だけを使う（体幹の CT の心臓だけを見る時に、全体の地図を計算しない）
    lo = [max(0, int(np.floor((o - 27.0) / h))) for o in off]; hi = [min(n, int(np.ceil((o + (m - 1) * g + 27.0) / h)) + 1) for o, m, n in zip(off, shp, cs)]; sl = tuple(slice(a, b) for a, b in zip(lo, hi)); cs = tuple(b - a for a, b in zip(lo, hi)); c0 = np.array(lo) * h
    D = lambda k: None if getattr(src, k, None) is None else src.dev(be, k)[sl]
    S = {k: D(k) for k in COARSE}; S.update(h=h, organs=src.organs, key=src.key, hasAI=src.hasAI, fatOn=getattr(src, "fatOn", None), C=D("C"), fat=src.fat, myo=src.myo)
    F = _maps(be, S, vis, col, tcol, [(q[sl], c) for q, c in tint] if tint else None, outer); outer = bool(outer)
    K = dict(myo=src.myo, fat=src.fat, vm=float(bool(vis.get("metal", True))), vc=float(bool(vis.get("calc", True))), outer=outer, fatCol=[float(c) for c in fatCol], metalCol=[float(c) for c in metalCol], calcCol=[float(c) for c in calcCol])
    hard = bool(src.hardC.any()) and K["vm"] + K["vc"] > 0
    # 影は粗い格子で（広い範囲を見るので細かさは要らない）。地図は B スプラインで少しならして使う
    P_ = _PULL if cpu else Pull; one = P_(be, cs, (h,) * 3, cs, (h,) * 3); X1 = D("X1") if hard else None; C1 = D("C"); cb = [k for k in ("B", "wT", "wB") if k in F]; cst = be.stack([F[k] for k in cb])
    def coarse(*r):
        sl_ = tuple(slice(*q) for q in r); P = dict(zip(cb, one.each(cst, *r))); t, _, cm, cc, _ = tone(be, C1[sl_], None if X1 is None else X1[sl_], lambda k: P[k] if k in P else (one(F[k], *r) if k in F else None), K)
        return t, (None if cc is None else be.clip(cc if cm is None else cc + cm, None, 1.0))
    inC = cpu and NC.L is not None and out.flags.c_contiguous and out.dtype == np.uint8
    if inC: T1, K1 = np.empty(cs, np.float32), np.empty(cs, np.float32); p, keep = _ctxC(F, TONE, one.taps3(), K); q = [NC.cont(C1)] + ([] if X1 is None else [NC.cont(X1), np.ascontiguousarray(X1 > 0.0)]); p.mode = 1; p.hu = NC.ptr(q[0]); p.T, p.K, p.on = NC.ptr(T1), NC.ptr(K1), NC.i3(*cs, 0); p.hard, p.hc = (None, None) if X1 is None else (NC.ptr(q[1]), NC.ptr(q[2], bool)); _runC(p, _boxes(cs, TILE)); del p, keep, q
    else: T1, K1 = _each(be, cs, (one,), coarse, (np.empty(cs, np.float32), np.zeros(cs, np.float32)) if cpu else None); K1 = T1 * 0.0 if K1 is None else K1
    E = (lambda fn: _bySlab(fn, cs)) if cpu else (lambda fn: fn(slice(None))); OB = E(lambda s: be.maximum(_sm(be, 132.0, 168.0, T1[s]), K1[s]))
    if outer: F["AT"] = occlude(be, E(lambda s: be.maximum(_sm(be, 60.0, 90.0, T1[s]), K1[s])), h, ao)
    else: F["AB"] = occlude(be, OB, h, ao); F["AT"] = occlude(be, E(lambda s: be.maximum(_sm(be, 55.0, 85.0, T1[s]) * (1.0 - _sm(be, 140.0, 160.0, T1[s])), K1[s])), h, ao)
    OB = be.gauss(OB, 1.7 / h); F["OB"] = E(lambda s: _sm(be, 0.05, 0.30, OB[s])); del T1, K1, OB, X1, C1
    # 細かい格子
    B = (1.0, 1.0, 1.0) if src.nz > 1 or src.sp[0] < 1.0 else (1.0 / 3.0, 1.0, 1.0); G3 = (g,) * 3; sg = lambda mm, least: tuple(mm / s if mm / s >= least else 0.0 for s in src.sp)
    rc = P_(be, cs, (h,) * 3, shp, G3, off=off - c0); rf = P_(be, src.shape, src.sp, shp, G3, B, off, sg(0.5 * g, 0.7)); bon = "bone" in F      # 元の CT より粗く焼く時（体幹の CT・弱い GPU）は、先にその分だけならす
    rb = P_(be, src.shape, src.sp, shp, G3, B, off, sg(max(0.55, 0.5 * g), 0.3)) if bon else None; rx = P_(be, src.shape, src.sp, shp, G3, B, off)      # 骨はふちが急なので、少しならす（平らな面の段々を消す）
    base = [k for k in BASE if k in F]; hu, hd = src.dev(be, "hu"), src.dev(be, "hard"); rn = nb = None
    if not cpu and getattr(src, "fine", False) and not bon:                             # 強い GPU: 内側の面の色は 0.75 mm の地図から
        h2 = FINE_H; a = [max(0, int((o - 14.0) / h2)) for o in off]; b = [min(m, int((o + (k - 1) * g + 14.0) / h2) + 2) for o, k, m in zip(off, shp, fineShape(src))]; kb = (tuple(a), tuple(b)); nb = src.__dict__.setdefault("_dev", {}).get("nb2")
        if nb is None or nb[0] != kb:                                                   # 見ている範囲 + 14 mm だけ
            src._dev.pop("nb2", None); nb = None
            try: nb = src._dev["nb2"] = (kb, nearFine(be, src, *kb))
            except Exception as e: print("VR の細かい色分け → 粗い地図で:", e)              # メモリが足りない時など
        nb = nb and nb[1]
    if nb is not None:
        CM = np.asarray(col, np.float32); cf = [be.lut(CM[:, c], nb) for c in range(3)]; base = [k for k in base if k[0] != "C"]
        for hit, cc in tint or ():
            m = be.arr(hit)
            for ax in range(3): m = m.index_select(ax, be.wt(np.clip(np.rint((np.arange(a[ax], b[ax]) * h2) / h).astype(int), 0, hit.shape[ax] - 1)))
            cf = [be.where(m, float(cc[c]), v) for c, v in enumerate(cf)]
        cf = be.stack([be.gauss(v, 0.45 / h2) for v in cf]); rn = Pull(be, tuple(nb.shape), (h2,) * 3, shp, G3, off=off - np.array(a) * h2)
    if cpu:
        st = None if inC else be.stack([F[k] for k in base]); act = np.maximum(F["wT"], F["wB"]) > 1e-3
        if bon: act |= F["bone"] > 1e-3
        hc = (S["hardC"] & (F["gate"] > 1e-3)) if hard else None
        if hc is not None: act |= hc
        ai = F["Q"] > 1e-3 if "Q" in F else None; bb = F["bone"] > 1e-3 if bon else None; mm = F["metal"] > 1e-3 if "metal" in F else None; tt = F["tint"] > 0 if "tint" in F else None
        ed = _tiles(shp, TILE); [_ready(q, ed) for q in (rc, rf, rx, rb) if q is not None and not inC]
        sp = [[slice(*rc.span(i, *r)) for r in ed[i]] for i in range(3)]; jobs = []
        for a, z in zip(sp[0], ed[0]):
            az = act[a]; fz = bool(az.any())
            for b, y in zip(sp[1], ed[1]):
                for c, x in zip(sp[2], ed[2]):
                    if fz and az[:, b, c].any(): jobs.append((z, y, x, (a, b, c)))
                    else: out[z[0]:z[1], y[0]:y[1], x[0]:x[1]] = 0
        def job(q):
            z, y, x, c = q; has = lambda m: m is not None and m[c].any(); P = dict(zip(base, rc.each(st, z, y, x))); o = out[z[0]:z[1], y[0]:y[1], x[0]:x[1]]; isB = has(bb); E = {"bone": isB, "Q": has(ai), "L": True, "metal": has(mm), "tint": has(tt)}
            def G(k):
                if k in P: return P[k]
                return rc(F[k], z, y, x) if k in F and E.get(k, True) else None
            H = rf(hu, z, y, x)
            if isB: P["bone"] = w = G("bone"); H += np.clip(w, 0, 1) * (rb(hu, z, y, x) - H)
            X = rx(hd, z, y, x) if has(hc) else None
            def store(i, v): v = np.clip(v, 0.0, 255.0); o[..., i] = v
            _paint(_CPU, H, X, G, K, store)
        src.info["tiles"] = (len(jobs), len(ed[0]) * len(ed[1]) * len(ed[2])); src.info["c"] = inC
        if inC:
            p, keep = _ctxC(F, BASE + TONE + ("tint", "FT"), rc.taps3(), K); q = [NC.cont(hu), NC.cont(hd), None if hc is None else NC.cont(hc, bool)]; p.hu, p.hard, p.hc = NC.ptr(q[0]), NC.ptr(q[1]), NC.ptr(q[2]); p.fn = NC.i3(*q[0].shape, 0); p.tf, p.tx = rf.taps3().c, rx.taps3().c; p.out, p.on = NC.ptr(out), NC.i3(*shp, 0)
            if rb is not None: p.tb = rb.taps3().c
            _runC(p, [z + y + x for z, y, x, _ in jobs]); return out
        _parMap(job, jobs); return out
    import torch
    with torch.no_grad():
        free = be.free(); n = max(4, min(shp[0], int(min(0.5 * free, WORK) / (shp[1] * shp[2] * 4.0 * 40.0)))); y, x = (0, shp[1]), (0, shp[2]); st = be.stack([F[k] for k in base])
        for a in range(0, shp[0], n):
            z = (a, min(shp[0], a + n)); P = dict(zip(base, rc(st, z, y, x))); P.update(zip(("C0", "C1", "C2"), rn(cf, z, y, x)) if rn is not None else ()); R = torch.empty((z[1] - z[0], shp[1], shp[2], 4), dtype=torch.uint8, device=be.dev)
            def G(k): return P[k] if k in P else (rc(F[k], z, y, x) if k in F else None)
            H = rf(hu, z, y, x)
            if bon: P["bone"] = w = G("bone"); H += torch.clamp(w, 0, 1) * (rb(hu, z, y, x) - H)
            X = rx(hd, z, y, x) if hard else None
            def store(i, v): R[..., i] = torch.clamp(v, 0.0, 255.0).to(torch.uint8)
            _paint(be, H, X, G, K, store); be.pull(R, out[z[0]:z[1]]); del P, H, X, R
    return out


SKIP_F = 4                                                                            # 空いた所を探す時のマスの大きさ（画素）


def markEmpty(out):
    """何も無い所（t = 0）の画素に「ここから何画素は何も無い」を書き込む: R = 画素の数・G = 255・B = 0。描く時に、光の線がそこを一気に飛ばせる（vr_shader.SKIP）。
    目に見える物から 4〜8 画素の中は書かない（となりの色に混ざらないように）。t = 0 なので、この色が見えることはない"""
    from scipy import ndimage
    f = SKIP_F; n = out.shape[:3]; O = out.reshape(n[0], n[1] * n[2] * 4).view(np.uint32).reshape(n); c = tuple(-(-m // f) for m in n); occ = np.empty(c, bool); iy, ix = np.arange(0, n[1], f), np.arange(0, n[2], f)
    def look(ab):
        for k in range(*ab): v = np.bitwise_or.reduce(O[k * f:(k + 1) * f], axis=0) >= 0x1000000; occ[k] = np.logical_or.reduceat(np.logical_or.reduceat(v, iy, axis=0), ix, axis=1)
    _parMap(look, _slabs(0, c[0], 1))
    if not occ.any(): return 0.0
    d = ndimage.distance_transform_cdt(~occ, metric="chessboard"); v = np.where(d >= 2, np.minimum((d - 1) * f, 252), 0).astype(np.uint32)
    def write(ab):
        for k in range(*ab):
            if not v[k].any(): continue
            q = np.repeat(np.repeat(v[k], f, 0)[:n[1]], f, 1)[:, :n[2]]; m = q > 0; q |= 0xFF00
            for z in range(k * f, min(n[0], (k + 1) * f)): np.copyto(O[z], q, where=m)
    _parMap(write, _slabs(0, c[0], 1)); return float((v > 0).mean())

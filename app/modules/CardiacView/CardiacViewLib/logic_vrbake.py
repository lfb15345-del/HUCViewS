# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: VR の元になる画像を作る（ノイズを取る・厚いスライスの間をつなぐ・臓器ごとの色と表示・くぼみの影）
前の VR は、CT を 8 bit に丸めた粗い格子（1〜1.5 mm）で描いていたので、縞・段々・ぶつぶつが出て、色も部屋の 2 系統だけだった → 版 28 で作り直した。
上半分（bakeVR まで）は画面・Slicer なしの計算（試験は _suite/quick/test_vr2.py）。下半分の VRBakeMixin が Slicer とのつなぎ。
VR の濃さの目盛り t（0〜255）: 40 = 脂肪、100 = 心筋・壁、200 = 造影された血液、255 = 金属・石灰化。どの CT でも同じ目盛りになるように、その CT の測った値で合わせる"""
from .common import *
from . import vr_compose as VC, vr_shader as VS
from .vr_compose import T_FAT, T_MYO, T_BLOOD, T_SOFT_MAX, T_HARD, fillSlices


def _smooth(a, b, x):
    """a → b でなめらかに 0 → 1（a > b なら逆向き）"""
    w = np.clip((x - a) / (b - a), 0.0, 1.0); return w * w * (3.0 - 2.0 * w)


def _box1(a, n, axis):
    """幅 n の平均（1 つの向き）を、塊ごとに同時に"""
    from scipy import ndimage
    if n < 2: return a
    out = np.empty(a.shape, np.float32); o = 1 if axis == 0 else 0
    def job(ab):
        sl = [slice(None)] * 3; sl[o] = slice(*ab); sl = tuple(sl); ndimage.uniform_filter1d(a[sl], n, axis=axis, output=out[sl])
    _parMap(job, _slabs(0, a.shape[o], 4)); return out


def _box(a, size):
    for ax, n in enumerate(size): a = _box1(a, int(n), ax)
    return a


def noiseHU(a, m):
    """m の中の、細かいざらつきの大きさ（HU）。となりの画素との差（面内）の中央値から"""
    d = np.abs(np.diff(a, axis=2))[m[:, :, 1:] & m[:, :, :-1]]
    return float(np.median(d) / 0.6745 / np.sqrt(2.0)) if d.size > 500 else 15.0


def edgeKeep(a, size, eps):
    """縁を残してざらつきだけをならす（ガイデッドフィルタ。a は float32）。eps = ざらつきとみなす分散（HU²）"""
    if NC.L is not None and a.dtype == np.float32 and max(size) < 64 and all(int(n) % 2 for n in size): a = NC.cont(a); o = np.empty(a.shape, np.float32); _parMap(lambda ab: NC.ck(NC.L.hv_edgekeep(NC.ptr(a), NC.ptr(o), NC.i3(*a.shape), NC.i3(*size), float(eps), *ab)), _slabs(0, a.shape[0], 8)); return o
    m = _box(a, size); v = _box(a * a, size) - m * m; np.maximum(v, 0.0, out=v)
    k = v / (v + np.float32(eps)); del v
    b = _box(m * (1.0 - k), size); del m
    return _box(k, size) * a + b


def _taps(x, n, B): return VC.taps(x, n, B)


def _shrink(a, f, hardT, part=False):
    """f = (z, y, x) 個ずつの平均と、その中に hardT 以上の画素があるか（part なら、その割合。あるかだけで大きくまとめると、ステントの網目が埋まる）"""
    n = [s // k for s, k in zip(a.shape, f)]; m = np.zeros(n, np.float32); h = np.zeros(n, np.float32 if part else bool)
    def job(ab):
        p, q = ab; s = a[p * f[0]:q * f[0], :n[1] * f[1], :n[2] * f[2]]; o, t = m[p:q], h[p:q]
        for i in range(f[0]):
            for j in range(f[1]):
                for k in range(f[2]): 
                    v = s[i::f[0], j::f[1], k::f[2]]; o += v; q = v >= hardT
                    if part: t += q
                    else: t |= q
        o *= 1.0 / (f[0] * f[1] * f[2])
        if part: t *= 1.0 / (f[0] * f[1] * f[2])
    _parMap(job, _slabs(0, n[0], 4)); return m, h


class _Res:
    """粗い（または元の）格子の配列を、出力の格子の一部（z の塊）へなめらかに写す"""
    def __init__(self, shape, sp, oshape, osp, B=(1.0, 1.0, 1.0), off=(0.0, 0.0, 0.0)): self.n = oshape; self.p = VC._PULL(VC._CPU, shape, sp, oshape, osp, B, off)
    def __call__(self, a, z0, z1): return self.p(a, (z0, z1), (0, self.n[1]), (0, self.n[2]))


def huToT(h, myo, fat, blood):
    """CT 値 → 濃さの目盛り t。心筋より下は脂肪まで、上は血液まで、別々の直線（造影の薄い CT でも脂肪・壁が区別できる）。blood は場所ごとの配列でもよい"""
    d = h - myo; return T_MYO + np.where(d < 0, d * ((T_MYO - T_FAT) / max(myo - fat, 40.0)), d * ((T_BLOOD - T_MYO) / np.maximum(blood - myo, 20.0)))


def tToHU(t, myo, fat, blood): return myo + ((t - T_MYO) * (max(myo - fat, 40.0) / (T_MYO - T_FAT)) if t < T_MYO else (t - T_MYO) * (max(blood - myo, 20.0) / (T_BLOOD - T_MYO)))


def metalGroups(hu, sp, lab, h, right, bone, calcT, near=None, metalHU=2000.0):
    """金属（ステント・人工弁の輪・クリップ）の近くの範囲（粗い格子 h mm のマスク）。無ければ near のまま。
    厚いスライスでは、ステントの細い線がぼけて 2000 HU に届かず、輪の一部だけが金属・残りは石灰化の色になった（TEVAR の術後 5 mm で、金属の色は 32% だけ）
    → 近い（5 mm 以内）硬い物どうしを 1 組にして、2000 HU 以上が 4% 以上（3 mm3 以上）ある組は丸ごと金属とする（ステントの組は 5〜60%、石灰化は 0〜2% だった）。
    hu: CT (z,y,x) / sp: その画素 mm / lab: 臓器の番号（粗い格子）/ right: 右心系・静脈の番号（濃い造影剤が流れ込むので使わない）/ bone: 骨（粗い格子）/ calcT: 硬い物の境 / near: 前からの「金属の近く」（あれば足す）"""
    from scipy import ndimage
    if not any(_parMap(lambda ab: bool((hu[ab[0]:ab[1]] >= metalHU).any()), _slabs(0, hu.shape[0], 4))): return near
    R = np.isin(lab, list(right)) & (lab > 0); Z = _withinMM((lab > 0) & ~R, 6.0, h) & ~_withinMM(R, 1.5, h)
    if bone is not None: Z &= ~_withinMM(bone, 2.0, h)
    P = _parMap(lambda ab: [p + (ab[0] if i == 0 else 0) for i, p in enumerate(np.nonzero(hu[ab[0]:ab[1]] >= calcT))], _slabs(0, hu.shape[0], 4)); P = tuple(np.concatenate([q[i] for q in P]) for i in range(3)); v = hu[P]; c = tuple(np.clip(np.rint(p * s / h).astype(int), 0, n - 1) for p, s, n in zip(P, sp, lab.shape)); ok = Z[c]; v = v[ok]; c = tuple(p[ok] for p in c)
    if not (v >= metalHU).any(): return near
    a = np.zeros(lab.shape, np.int32); b = a.copy(); np.add.at(a, c, 1); q = v >= metalHU; np.add.at(b, tuple(p[q] for p in c), 1)
    G, n = _label26(_withinMM(a > 0, 2.5, h)); on = a > 0; g = G[on]; va, vb = (np.bincount(g, weights=u[on], minlength=n + 1) for u in (a, b))
    good = (vb * float(np.prod(sp)) >= 3.0) & (vb >= 0.04 * np.maximum(va, 1)); good[0] = False; m = good[G] & on
    if not m.any(): return near
    m = _withinMM(m, 2.5, h); return m if near is None else m | near


class VRSource:
    """1 つの CT から VR を作る材料（ノイズを取った CT・臓器のラベル・臓器ごとの血液の濃さ）。作るのは 1 回だけで、表示する臓器・色を変える時は compose だけ
      hu: 切り出した CT (z,y,x) / sp: その画素 mm / lab: 臓器の番号（粗い格子 h mm、0 = どれでもない）/ bone: 骨（同じ粗い格子）/ metalNear: 金属の近く（同じ）
      organs: [(番号, 鍵, 系統 "L"/"R"/"")]（系統が空 = 血液の入らない物: 心筋など）/ cal: dict(myo, fat, blood, rv)"""

    def __init__(self, hu, sp, lab, h, organs, cal, bone=None, metalNear=None, maxVox=45e6, fine=False, mg=None, nz=None, boneOn=False):
        """mg: いくつずつまとめるか (z, y, x)・nz: スライスの間をいくつに分けるか（どちらも None なら CT の細かさから決める）・boneOn: 骨も描く材料"""
        self.fine = bool(fine); self.mg = None if mg is None else [int(k) for k in mg]; self.nz0 = nz; self.boneOn = bool(boneOn); self.sp0 = np.asarray(sp, float); self.h = float(h); self.lab = lab; self.organs = organs; self.bone = bone; self.info = {}; self.up = 0.0; self.pts = {}; self.wins = {}; self.view = None
        self.myo = float(cal.get("myo") or 80.0); self.fat = min(float(cal.get("fat") or -80.0), self.myo - 60.0); self.bL = max(float(cal.get("blood") or 350.0), self.myo + 20.0)
        self.key = {k: i for i, k, _ in organs}; self._clean(hu); self.metalNear = metalGroups(np.asarray(hu), self.sp0, lab, self.h, [self.key[k] for k in ("rv", "ra", "pa", "vc") if k in self.key], bone, self.calcT, metalNear); self._levels(); self._regions()
        self.maxVox = maxVox; _, self.g, self.oshape = self.grid(); self.info.update(mm=round(self.g, 2), shape=self.oshape)

    def grid(self, box=None):
        """焼く画像の格子: (始まり mm, 画素 mm, 形)。box（材料の中の (始まり, 終わり) mm）を渡すと、その範囲だけを、同じ画素の数でもっと細かく"""
        ext = (np.array(self.shape) - 1) * self.sp; lo = np.zeros(3) if box is None else np.clip(np.asarray(box[0], float), 0.0, np.maximum(ext - 6.0, 0.0)); hi = ext if box is None else np.clip(np.asarray(box[1], float), np.minimum(lo + 6.0, ext), ext)
        g = float(np.clip((np.prod(hi - lo) / self.maxVox) ** (1.0 / 3.0), 0.30 if self.fine else 0.45, 3.0)); px = float(self.sp[1:].min()); g = max(g, (0.6 if self.fine else 0.8) * px if px < 0.9 else g)
        return lo, g, tuple(int(v) for v in np.floor((hi - lo) / g + 1e-6).astype(int) + 1)

    # ---- CT をきれいに
    @staticmethod
    def merge(sp, fine=False):
        """いくつずつまとめるか (z, y, x)。0.3 mm 級の CT は、面内を 2 画素ずつ（ざらつきも半分）。強い GPU（fine）では、元の細かさのまま使う"""
        return [1, 2, 2] if not fine and sp[1] < 0.42 and sp[2] < 0.42 else [1, 1, 1]

    def _clean(self, hu):
        sp = self.sp0.copy(); a = np.asarray(hu); calcT = max(650.0, self.bL + 250.0); self.calcT = calcT
        f = self.mg = self.mg or self.merge(sp, self.fine)
        if f != [1, 1, 1]: a, hard = _shrink(a, f, calcT, f != self.merge(sp, self.fine)); sp = sp * f; self.off = (np.array(f) - 1) / 2.0 * self.sp0
        else: a = VC._bySlab(lambda s: hu[s], a.shape); hard = VC._bySlab(lambda s: a[s] >= calcT, a.shape, bool); self.off = np.zeros(3)
        VC._eachSlab(len(a), lambda s: np.clip(a[s], self.fat - 60.0, calcT + 100.0, out=a[s]))                               # 空気は脂肪の少し下でそろえる（肺との境目が 1 画素より急になると、面に縞が出る）
        q = a[::max(1, a.shape[0] // 64)]; self.noise = noiseHU(q, (q > self.myo - 60) & (q < calcT - 100)); self.info["noise"] = round(self.noise, 1)      # 64 枚も見れば足りる
        size = [max(1, 2 * int(round(1.3 / s)) + 1) if s < 2.6 else 1 for s in sp]; eps = (1.6 * max(self.noise, 4.0)) ** 2; n = self.nz0 or (int(round(sp[0] / 0.9)) if sp[0] > 1.6 else 1); cut = (self.fat - 60.0, self.bL + 80.0); last = (0.35 * self.sp0[0] / (sp[0] / n) / 2.0, 0.4, 0.4); h0 = hard; hard = VC._bySlab(lambda s: h0[s], h0.shape); del h0
        be = VC.gpuBackend(1000 + a.size * n * 4 * 9 / 1e6)
        if be is not None:
            try:
                with be.t.no_grad():
                    A = be.arr(a); X = be.arr(hard); sg = self._noiseIn(be, A, sp) if self.fine else None
                    if sg is None: A = VC.edgeKeepGPU(be, A, size, eps)
                    else:
                        for i, q in enumerate((64, 48)):                                # 2 回目は、残ったざらつきに合わせて弱く
                            if sg is not None and sg > 3.0: A = VC.likeMean(be, A, sg, sp, q, seed=i); sg = self._noiseIn(be, A, sp)
                    if n > 1: A, X = fillSlices(A, n, float(sp[1]), *cut, X, be); A = be.gauss(A, last)
                    self._dev = {"hu": A, "hard": X}; a = hard = None; shp = tuple(A.shape)
            except Exception as e: print("VR の下ごしらえ（GPU）→ CPU で:", e); be = None; self._dev = {}; VC.gpuFree()
        if be is None:
            a = edgeKeep(a, size, eps)
            if n > 1: a, hard = fillSlices(a, n, float(sp[1]), *cut, hard, need=self._seen(a.shape, sp)); a = _gaussF(a, last)      # 最後は、つないだ所の折れ目をならす
            shp = a.shape
        if n > 1: sp[0] = sp[0] / n
        self._hu, self._hard, self.sp, self.nz, self.shape = a, hard, sp, n, shp; self.__dict__.pop("_inn", None)

    def _seen(self, shape, sp):
        """スライス p〜q の間で、何かが見える所（臓器から 14 mm・骨を描く時は骨から 5 mm まで）の (y, x) のマスクを返す関数。ほかの所は透明なので、手のかかる計算をしない"""
        h = self.h; m = _withinMM(self.lab > 0, 14.0, h); n = m.shape
        if self.boneOn and self.bone is not None: m |= _withinMM(self.bone, 5.0, h)
        iy, ix = (np.clip(np.rint(np.arange(k) * s / h).astype(int), 0, t - 1) for k, s, t in zip(shape[1:], sp[1:], n[1:]))
        return lambda p, q: m[min(n[0] - 1, int(p * sp[0] / h)):int(np.ceil(q * sp[0] / h)) + 1].any(0)[np.ix_(iy, ix)]

    def _noiseIn(self, be, A, sp):
        """臓器の中のざらつき（HU）。GPU で"""
        from scipy import ndimage
        m = getattr(self, "_inn", None)
        if m is None: m = self._inn = be.arr(ndimage.binary_erosion(self.lab > 0, iterations=2))
        for ax, (n, s) in enumerate(zip(A.shape, sp)): m = m.index_select(ax, be.wt(np.clip(np.rint((np.arange(n) * s) / self.h).astype(int), 0, m.shape[ax] - 1)))
        v = VC.noiseGPU(be, A, sp, m); self.info.setdefault("sigma", []).append(None if v is None else round(v, 1)); return v

    def bytes(self): return 8 * int(np.prod(self.shape)) + 50 * self.lab.size                # 使っているメモリのおおよそ

    def _host(self, k):
        if getattr(self, "_" + k) is None: setattr(self, "_" + k, self._dev[k].cpu().numpy())
        return getattr(self, "_" + k)

    def _toHost(self):
        """GPU に置いてある CT を手元へ写してから、GPU のメモリを空ける（GPU で失敗した時。写さずに空けると、CPU でも作れなくなる）"""
        self._host("hu"); self._host("hard"); self._dev = {}; VC.gpuFree()

    @property
    def hu(self): return self._host("hu")                                              # きれいにした CT

    @property
    def hard(self): return self._host("hard")                                          # 硬い画素（金属・石灰化）の割合

    def dev(self, be, k):
        """地図 k を、計算する場所（CPU・GPU）の配列で。GPU には 1 回だけ送って取っておく"""
        if be is VC._CPU: return getattr(self, k)
        D = self.__dict__.setdefault("_dev", {})
        if k not in D: D[k] = be.arr(getattr(self, k))
        return D[k]

    def _coarse(self, k, B=(1.0, 1.0, 1.0)):
        """CT（"hu"）・硬い画素（"hard"）を、粗い格子へ"""
        D = getattr(self, "_dev", None) or {}; be = VC.gpuBackend(300) if k in D else None; n = self.lab.shape
        if be is not None:
            try: return VC.Pull(be, self.shape, self.sp, n, (self.h,) * 3, B)(D[k], *((0, m) for m in n)).cpu().numpy()
            except Exception as e: print("VR の粗い地図（GPU）→ CPU で:", e)
        a = getattr(self, k); return VC._PULL(VC._CPU, a.shape, self.sp, self.lab.shape, (self.h,) * 3, B).whole(a)

    # ---- 臓器ごとの血液の濃さ（造影のむら・左右の差）
    def _levels(self):
        C = self.C = self._coarse("hu"); lab = self.lab; sg = max(3.0, 0.5 * self.noise); self.level, self.trust = {}, {}
        from scipy import ndimage
        box = ndimage.find_objects(lab, max_label=max(i for i, _, _ in self.organs))
        def med(q):
            i, k, side = q; bb = box[i - 1]
            if not side or bb is None: return None
            bb = tuple(slice(max(0, t.start - 1), t.stop + 1) for t in bb); m = lab[bb] == i; c = C[bb]
            if m.sum() < 30: return None
            q = _erodeCoarse(m, 1); v = c[q] if q.sum() > 60 else c[m]
            if k in ("ao", "br"): w = v[v > self.myo + 0.35 * (self.bL - self.myo)]; v = w if len(w) > 0.05 * len(v) and len(w) > 50 else v   # 血栓・壁を除いた、造影された所
            return float(np.median(v))
        for (_, k, _), b in zip(self.organs, _parMap(med, self.organs)):
            if b is None: continue
            c = (b - self.myo) / sg; self.level[k] = b; self.trust[k] = float(np.clip((c - 3.0) / 5.0, 0.0, 1.0)) if b - self.myo > 25.0 else 0.0        # 造影がざらつきに埋もれる臓器は、AI の形で補う
        self.info["level"] = {k: round(v) for k, v in self.level.items()}; self.info["ai"] = [k for k, v in self.trust.items() if v < 0.5]

    # ---- 描く範囲・いちばん近い臓器・冠動脈
    def _regions(self):
        from scipy import ndimage
        lab = self.lab.astype(np.int16).copy(); h = self.h; C = self.C; f4 = np.float32; E = lambda fn, t=np.float32: VC._bySlab(fn, lab.shape, t); isin = lambda ks, a=None: E(lambda s: np.isin((lab if a is None else a)[s], ks), bool); art = E(lambda s: (C[s] - self.myo) / max(self.bL - self.myo, 20.0))      # E: 要素ごとの式を、塊に分けて同時に計算する
        ids = lambda *ks: [self.key[k] for k in ks if k in self.key]
        if "cor" in self.key and not self.info["ai"].count("lv"):
            # ラベルの外（と、造影の入っていない部屋の中）の、動脈と同じ濃さの物を分ける: 肺の血管の続き → 肺動脈・肺静脈、心臓の表面の細い物 → 冠動脈など、部屋の縁のはみ出し → そのまま（いちばん近い臓器）
            low = isin([i for i, k, s_ in self.organs if s_ and self.trust.get(k, 1.0) < 0.3]); lung = isin(ids("pa", "pv")); real = E(lambda s: (lab[s] > 0) & ~low[s], bool); w = _withinMM(real, 0.8, h)
            c = E(lambda s: (art[s] > 0.42) & ~real[s] & ~w[s], bool)
            if self.bone is not None: c &= ~_withinMM(self.bone, 4.0, h)
            if c.any():
                l, n = _label26(c); sz = _countBy(l, n); near = lambda m, r: _countBy(l, n, _withinMM(m, r, h) & c)
                dr = VC.edtNear({"r": (real, 4.0, None)}, h)["r"]; far = _countBy(l, n, E(lambda s: (dr[s] > 3.0) & c[s], bool))
                core = ~_withinMM(~c, 3.2, h); fat = _withinMM(core, 3.4, h) & c if core.any() else core      # 太い所（部屋・大血管の続き）
                hs = near(isin(ids("lv", "myo", "rv", "ra", "la")), 9.0); isLung = np.zeros(n + 1, bool)
                if lung.any(): isLung = (near(lung, 2.5) > 0) & (near(isin(ids("ao")), 2.5) == 0)
                isLow = (near(low, 2.2) > 0.3 * sz) & ~isLung if low.any() else np.zeros(n + 1, bool)          # 造影の薄い部屋に広くくっついている塊は、その部屋の続き（右心耳など）。冠動脈は脂肪で離れている
                cor = (sz * h ** 3 >= 40.0) & (far > 0.2 * sz) & (hs > 0.4 * sz) & ~isLung & ~isLow; cor[0] = isLung[0] = isLow[0] = False
                if isLow.any(): q = E(lambda s: isLow[l[s]] & (lab[s] == 0), bool); lab[q] = VC.nearestLabel(low, lab, q)
                if isLung.any(): q = E(lambda s: isLung[l[s]] & (dr[s] > 1.8) & (lab[s] == 0), bool); lab[q] = VC.nearestLabel(lung, lab, q)
                q = E(lambda s: cor[l[s]] & ~fat[s] & ((dr[s] > 1.6) | low[s]), bool)
                if fat.any():                                                                                # 太い物のまわりに残った薄い殻は、血管ではない（右心耳の上に黄色い帽子が付いた）
                    core = q & ~_withinMM(fat, 2.2, h); l2, n2 = _label26(core); z2 = _countBy(l2, n2) * h ** 3 >= 30.0; z2[0] = False; q &= _withinMM(E(lambda s: z2[l2[s]], bool), 2.2, h)
                w = _withinMM(q, 1.0, h); q = E(lambda s: w[s] & (art[s] > 0.25) & ~real[s] & ~fat[s], bool); lab[q] = self.key["cor"]
        # 距離の計算は 1 つずつが重く、互いに関係が無い → 先に元になる形を全部作って、同時に計算する（答えは順に計算した時と同じ）
        self.lab2 = lab; has = E(lambda s: lab[s] > 0); soft = _gaussF(has, 1.6 / h) > 0.45
        ok = [i for i, k, s_ in self.organs if s_ and self.trust.get(k, 1.0) >= 0.5]; real = isin(ok); low = isin([i for i, k, s_ in self.organs if s_ and i not in ok]); cor = lab == self.key.get("cor", -1)
        hrt = E(lambda s: (lab[s] > 0) & ~np.isin(lab[s], ids("ao", "br", "pa", "pv", "vc")), bool); bone = self.bone if self.bone is not None and self.bone.any() else None
        q = soft | cor; w = _withinMM(q, 12.0, h); st = E(lambda s: (art[s] > 0.55) & (q[s] | w[s]), bool)
        if self.bone is not None: st &= ~_withinMM(self.bone, 3.0, h)
        J = {"lab": (lab > 0, 20.0, lab), "soft": (soft | cor, 13.0, None)}                # r: その先は使わない
        if real.any(): J["real"] = (real, 20.0, lab)
        if low.any(): J["low"] = (low, 20.0, lab)
        if hrt.any(): J["hrt"] = (hrt, 9.0, None); J["hrtIn"] = (~hrt, 9.0, None)
        J["labIn"] = (lab == 0, 9.0, None); J["softIn"] = (~(soft | cor), 9.0, None)
        if st.any(): J["st"] = (st, 4.0, None)
        if bone is not None: J["bone"] = (bone, 5.0, None)
        R = VC.edtNear(J, h); near, d = R.pop("lab"); self.near = near; VC._eachSlab(len(lab), lambda s: np.copyto(near[s], 0, where=d[s] > 18.0))
        be = VC.gpuBackend(lab.size * 40 / 1e6 + 200); ev = {q: VC.evenDist(d if q == "lab" else R[q], R.pop(q + "In"), h, be=be) for q in ("lab", "soft", "hrt") if q + "In" in R}      # ふちの段々をならした距離（中で同時に計算する）
        if "hrt" in R: R["hrt"] = E(lambda s: np.clip((5.0 - ev["hrt"][s]) / 2.0, 0, 1))
        # 内側の面の色（nearB）: いちばん近い「血液の入る臓器」。心筋のラベルは数えない（右室の内側に心筋の色が混ざる）
        self.nearB = self.near.copy(); dr = None
        if "real" in R: self.nearB, dr = R.pop("real")
        if low.any():                                                                  # 造影された部屋の方を 1.5 mm 優先（AI の形で補った部屋の色が、左房・大動脈の内側に斑に出る）
            nl, dl = R.pop("low"); nB = self.nearB
            def pick(s):
                if dr is None: nB[s] = nl[s]; return
                np.copyto(nB[s], nl[s], where=~((dr[s] < dl[s] + 1.5) & ~low[s] | (dr[s] < 1.1 * h))); np.copyto(near[s], nB[s], where=((lab[s] == 0) & (dr[s] < d[s] + 1.5) & (dr[s] < 18.0)) | (low[s] & (dr[s] < 1.1 * h)))
            VC._eachSlab(len(lab), pick); del pick, dl, nl, nB
        del dr; ds = R.pop("soft")
        self.wBlood = E(lambda s: np.clip((12.0 - ds[s]) / 3.0, 0, 1)); self.wTissue = E(lambda s: np.clip((5.5 - ev["soft"][s]) / 2.5, 0, 1)); del ds
        # 外観: 心臓は 5 mm まで、血管は壁の厚さだけ（まわりの食道・胸膜を殻のように付けない）。ラベルの先へ続く血管は、ふちまで残す（中だけ残すと、先が点々になる）
        def rim(s):
            w = np.clip((3.4 - ev["lab"][s]) / 1.6, 0, 1); w = np.maximum(w, R["hrt"][s]) if "hrt" in R else w
            return np.maximum(w, self.wBlood[s] * np.clip((3.3 - R["st"][s]) / 1.2, 0, 1)) if "st" in R else w
        self.wOuter = E(rim); del ev, hrt, st; R.pop("hrt", None); R.pop("st", None)
        if bone is not None:
            db = R.pop("bone"); w = E(lambda s: np.clip((db[s] - 1.0) / 2.0, 0, 1)); self.bNear = E(lambda s: (db[s] < 3.5) & (lab[s] == 0), bool); g = _gaussF(has, 0.8 / h)
            self.wBone = E(lambda s: np.maximum(w[s], g[s]))                        # 背骨に接する大動脈は削らない（血液: ラベルの中 / 壁: ラベルから 3 mm まで）
            self.wBoneT = E(lambda s: np.maximum(w[s], np.where(self.bone[s] & (lab[s] == 0), 0.0, np.clip((3.0 - d[s]) / 1.5, 0, 1)).astype(f4)))
        else: self.wBone = self.wBoneT = None; self.bNear = None
        del d
        blood = np.array([0.0] * (max(i for i, _, _ in self.organs) + 1)); bl = np.full(len(blood), self.bL); tr = np.ones(len(blood))
        for i, k, side in self.organs:
            if side: blood[i] = 1.0
            if k in self.level: bl[i] = max(self.level[k], self.myo + 25.0); tr[i] = self.trust[k]
        n = self.near; t = blood * (tr < 1.0) > 0; ai = E(lambda s: t[lab[s]], bool); self.L = np.zeros(self.lab.shape, np.float32)
        if ai.any(): self.L = _gaussF((ai & ~_withinMM((blood * (tr >= 1.0))[self.lab2] > 0, 2.2, h)).astype(np.float32), 1.3 / h)     # AI の形で補う部屋は、造影された部屋との間に壁を残す（くっつけると、心房中隔に穴が開いて向こうの色が見える）
        self.B = VC._lutG(VC._CPU, bl.astype(f4), self.nearB, 3.0 / h, True); self.Q = VC._lutG(VC._CPU, tr.astype(f4), n, 2.0 / h, True); np.subtract(1.0, self.Q, out=self.Q)
        self.hasAI = bool(self.Q.max() > 0.02)
        ven = np.zeros(len(blood), f4); ven[ids("rv", "ra", "pa", "vc")] = 1.0; self.noCalc = VC._lutG(VC._CPU, ven, n, 1.0 / h, True)     # 濃い造影剤が流れ込む右心系・静脈は、石灰化にしない

    def compose(self, out, vis, col, tcol, fatCol, metalCol, calcCol, tint=None, ao=0.75, outer=False, grid=None):
        """out（z,y,x,4 の uint8。形は self.oshape、grid = self.grid(範囲) を渡す時はその形）に、色（影を焼き込み済み）と目盛り t を書く。col・tcol: 臓器の番号 → 血液と内側の面の色・組織（厚い壁・心筋・血栓）の色。
        どちらの色にするかは、その点の濃さでなく、すぐ近く（約 2 mm）に血液があるかで決める（濃さで決めると、面を通り抜ける深さで色が変わり、木目・等高線のような波紋が出る）。outer: 外観用の影"""
        if getattr(self, "hardC", None) is None:                                        # 硬い画素のある所（粗い格子。1 画素広げておく）と、その割合
            D = getattr(self, "_dev", None) or {}; q = None; m = np.zeros(self.lab.shape, bool)
            if "hard" in D:
                try: q = tuple((D["hard"] > 0.05).nonzero().cpu().numpy().T)
                except Exception as e: print("VR の硬い所（GPU）→ CPU で:", e)
            if q is None and NC.L is not None:
                a = NC.cont(self.hard); i = [np.clip(np.rint(np.arange(k) * s / self.h), 0, n - 1).astype(np.int32) for k, s, n in zip(a.shape, self.sp, m.shape)]; n3, c3 = NC.i3(*a.shape), NC.i3(*m.shape)
                _parMap(lambda ab: NC.ck(NC.L.hv_mark(NC.ptr(a), n3, 0.05, *(NC.ptr(k) for k in i), NC.ptr(m), c3, *ab)), _slabs(0, len(a), 8))
            else:
                from scipy import ndimage
                q = np.nonzero(self.hard > 0.05) if q is None else q; m[tuple(np.clip(np.rint(p * s / self.h).astype(int), 0, n - 1) for p, s, n in zip(q, self.sp, m.shape))] = True; m = ndimage.binary_dilation(m, structure=np.ones((3, 3, 3)))
            self.hardC = m; self.X1 = self._coarse("hard")
        a = (self, out, vis, col, tcol, fatCol, metalCol, calcCol, tint, ao, outer, grid); be = VC.gpuBackend()
        if be is not None:
            try: VC.compose(*a, be=be); self.info["by"] = "gpu"; VC.gpuFree(); return out
            except Exception as e: print("VR の色塗り（GPU）→ CPU で:", e); self._toHost()
        self.info["by"] = "cpu"; return VC.compose(*a)


def _erodeCoarse(m, n):
    from scipy import ndimage
    return ndimage.binary_erosion(m, iterations=n)


class VRBakeMixin:
    # 臓器（鍵, 画面の名前, [(ラベルの種類, 名前に含まれる語)], 系統）。系統: "L" 左心系の血液 / "R" 右心系の血液 / "" 血液の入らない物。上にある物ほど優先
    # 画面のチェックの名前は短く（幅が狭い）。くわしい名前は VR_TIPS
    VR_ORGANS = [("lv", "左室", [("hc", ("left ventricle",))], "L"), ("la", "左房", [("hc", ("left atrium",)), ("tot", ("atrial appendage left",))], "L"),
                 ("rv", "右室", [("hc", ("right ventricle",))], "R"), ("ra", "右房", [("hc", ("right atrium",))], "R"), ("myo", "心筋", [("hc", ("myocardium",))], ""),
                 ("ao", "大動脈", [("hc", ("aorta",)), ("tot", ("aorta",))], "L"), ("br", "動脈の枝", [("tot", ("brachiocephalic trunk", "subclavian artery", "common carotid artery", "iliac artery"))], "L"),
                 ("pa", "肺動脈", [("hc", ("pulmonary artery",)), ("tot", ("pulmonary artery",))], "R"), ("pv", "肺静脈", [("tot", ("pulmonary vein",))], "L"),
                 ("vc", "大静脈", [("tot", ("vena cava", "brachiocephalic vein"))], "R"), ("heart", "心臓", [("tot", ("heart",))], ""), ("cor", "冠動脈など", [], "L"), ("bone", "骨", [], "")]
    VR_EXTRA = [("metal", "金属・ステント"), ("calc", "石灰化")]
    VR_TIPS = {"myo": "左室の心筋と中隔", "br": "頸部分枝・鎖骨下動脈・腸骨動脈", "vc": "上・下大静脈と腕頭静脈", "cor": "冠動脈と、心臓の表面の細い血管（AI のラベルは無いので、CT の濃さと形で見分けている。静脈・グラフトが混ざることがある）", "metal": "ステント・人工弁・クリップ・ワイヤー",
               "pv": "肺静脈（末梢では肺動脈と入れ替わることがある）", "pa": "肺動脈（末梢では肺静脈と入れ替わることがある）", "bone": "骨（はじめは出さない。出す時は、少し粗い格子で作り直す）"}
    # 臓器の色: となりどうしが見分けられる色（動脈系は暖色、右心系・静脈は寒色）で、彩度は低め（先生「vivid すぎるかも」01/01。光が当たると明るくなるので、元の色は 0.9 より下に）。自然の色: 血液・筋肉・脂肪の色
    VR_COL = {"lv": (0.70, 0.20, 0.27), "la": (0.80, 0.52, 0.42), "rv": (0.22, 0.38, 0.68), "ra": (0.38, 0.60, 0.78), "myo": (0.50, 0.24, 0.20), "ao": (0.78, 0.23, 0.17), "br": (0.85, 0.51, 0.25), "pa": (0.48, 0.34, 0.68),
              "pv": (0.82, 0.57, 0.66), "vc": (0.22, 0.52, 0.52), "heart": (0.66, 0.38, 0.34), "cor": (0.90, 0.73, 0.33), "bone": (0.90, 0.87, 0.80)}      # 描く時に彩度を 0.7〜0.8 倍にする（vr_shader の sat）ので、その分だけ濃い値
    VR_NAT = {"L": (0.56, 0.15, 0.12), "R": (0.33, 0.15, 0.21), "": (0.50, 0.22, 0.18)}
    # 自然の色の「外観」: 手術で見える外側の色（大動脈・肺動脈 = 外膜の象牙色がかった桃色、右房・大静脈 = 血が透ける青みの赤紫、心筋 = 暗い赤茶）
    VR_NATOUT = {"ao": (0.80, 0.60, 0.50), "br": (0.80, 0.60, 0.50), "pa": (0.70, 0.52, 0.52), "pv": (0.62, 0.41, 0.42), "vc": (0.43, 0.34, 0.45), "ra": (0.50, 0.28, 0.31), "la": (0.55, 0.30, 0.29),
                 "lv": (0.46, 0.20, 0.17), "rv": (0.48, 0.22, 0.19), "myo": (0.46, 0.20, 0.17), "heart": (0.47, 0.21, 0.18), "cor": (0.60, 0.17, 0.14)}
    VR_FATOUT = (0.84, 0.70, 0.48)                                                            # 外観の脂肪
    VR_NATIN = {"L": (0.78, 0.38, 0.31), "R": (0.66, 0.31, 0.32), "": (0.58, 0.22, 0.18)}        # 自然の色の「心内」: 内側の面（心内膜・血管の内膜）の色
    VR_MUSCLE, VR_FAT, VR_WALL, VR_METAL, VR_CALC = (0.58, 0.22, 0.18), (0.88, 0.74, 0.47), (0.80, 0.60, 0.48), (0.80, 0.84, 0.92), (1.00, 0.96, 0.82)
    VR_BUDGET = {"weak": 12e6, "std": 40e6, "strong": 100e6, "ultra": 300e6}                                 # VR の画素の数の上限（GPU の強さで。1 画素 4 バイト）
    VR_CPU_BUDGET, VR_BONE_BUDGET = 24e6, 16e6                                                # 塗るのが CPU の PC での上限: CPU が 16 本より少ない時・骨も出す時（材料の大きさも、これに合わせる）
    VR_COLOR_KEY = "HUCViewS/vrColor"

    def vrColor(self):
        """VR の色の付け方: "organ" 臓器ごと / "natural" 自然の色（PC ごとに覚える）"""
        c = getattr(self, "_vrColor", None)
        if c is None:
            try: c = str(qt.QSettings().value(self.VR_COLOR_KEY) or "organ")
            except Exception: c = "organ"
            c = self._vrColor = c if c in ("organ", "natural") else "organ"
        return c

    def _vrStyle(self):
        """焼き込む色・影の種類（これが変わる時だけ作り直す。臓器の色の 造影 ↔ 心内 は同じなので、すぐ切り替わる）"""
        m = getattr(self, "vrMode", None); return "outer" if m == "outer" else "natural-in" if m == "tissue" and self.vrColor() == "natural" else "in"

    def vrOrgans(self):
        """この症例の VR にある臓器: [(鍵, 名前, 色)]（画面のチェックの並び）"""
        s = getattr(self, "_vrSrc", None); have = set(s.present) if s is not None else {k for k, *_ in self.VR_ORGANS}
        return [(k, n, self.VR_COL[k]) for k, n, *_ in self.VR_ORGANS if k in have] + [(k, n, self.VR_METAL if k == "metal" else self.VR_CALC) for k, n in self.VR_EXTRA if k in have or s is None]

    def _vrBudget(self):
        """VR の画素の数の上限。GPU が弱い PC（_vrDownFactor が 2）は少なく、NVIDIA の 12 GB 以上は多く"""
        if self._vrDownFactor() > 1: return self.VR_BUDGET["weak"]
        try:
            m = getattr(self, "_nvMemMB", 0)
            if VC.gpuBackend(0) is None and (os.cpu_count() or 1) < 16: return self.VR_CPU_BUDGET
            return self.VR_BUDGET["std" if m < 12000 or VC.gpuBackend(0) is None else "ultra" if m >= 23000 else "strong"]      # 塗るのが CPU（PyTorch が GPU を使えない）なら、強い GPU でも多くしない（臓器を 1 つ消すのに何秒もかかる）
        except Exception: return self.VR_BUDGET["std"]

    def _vrGrid(self, src, o, h, shape):
        """元の CT の向きで、点 o（ijk の実数）から h mm の格子を持つ空の参照ボリューム（ラベルの書き出し先）"""
        node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "cv_vrgrid")
        try:
            img = vtk.vtkImageData(); img.SetDimensions(int(shape[2]), int(shape[1]), int(shape[0])); img.AllocateScalars(vtk.VTK_UNSIGNED_CHAR, 1); node.SetAndObserveImageData(img)
            G = self._vrMatrix(src, o, (h,) * 3); node.SetIJKToRASMatrix(G); return node
        except BaseException: slicer.mrmlScene.RemoveNode(node); raise

    @staticmethod
    def _vrMatrix(src, o, sp):
        """元の CT の o = (k, j, i) を原点に、画素 sp = (z, y, x) mm の IJK → RAS"""
        M = vtk.vtkMatrix4x4(); src.GetIJKToRASMatrix(M); s = src.GetSpacing(); G = vtk.vtkMatrix4x4(); p = (o[2], o[1], o[0], 1.0)
        for r in range(3):
            for c in range(3): G.SetElement(r, c, M.GetElement(r, c) / s[c] * sp[2 - c])
            G.SetElement(r, 3, sum(M.GetElement(r, c) * p[c] for c in range(4)))
        return G

    def _vrInputs(self):
        """VR に使う元の CT と AI のラベル: (元の CT, 全身ラベル, 心腔ラベル)。足りなければ例外"""
        src = getattr(self, "sourceVolume", None)
        if src is None or self._isWorkVolume(src):                       # 症例を開いた後に元の CT が結び付いていない → 探し直す
            w = getattr(self, "workVolume", None) or (src if self._isWorkVolume(src) else None)
            try: found, how = self._findSourceFor(w) if w is not None else (None, "作業用の画像もない")
            except Exception as e: found, how = None, f"探し直しに失敗: {e}"
            if found is not None:
                self.sourceVolume = src = found; print(f"[CardiacView 点検] VR: 元の CT を探し直しました: {src.GetName()}（{how}）")
            elif w is not None:
                src = w; print(f"[CardiacView 点検] VR: 元の CT が無いので作業用の画像「{w.GetName()}」で VR を作ります（{how}）")
        seg = self._findSegmentation(); hc = self._findChambers()
        if src is None or seg is None:
            miss = (["元の CT"] if src is None else []) + (["AI の全身ラベル"] if seg is None else [])
            raise RuntimeError(f"VR に必要な {'・'.join(miss)} が見つかりません。上の青いボタンで 3D を作り直してください（症例ファイルに入っていない可能性があります）")
        return src, seg, hc

    def _vrLabels(self, seg, hc, grid, shape, bones=True):
        """臓器の番号の地図（粗い格子）と骨。先に書いた臓器を優先"""
        fast = self._vrLabelsFast(seg, hc, grid, shape, bones)
        if fast is not None: return fast
        lab = np.zeros(shape, np.int8); org = []; present = []
        for i, (k, _, parts, side) in enumerate(self.VR_ORGANS, start=1):
            org.append((i, k, side)); got = False
            if k == "heart" and hc is not None: continue                     # 心腔のラベルがあれば、心臓 1 つのラベル（3 mm）は使わない
            for which, keys in parts:
                node = hc if which == "hc" else seg
                m = self._segmentMaskArray(node, grid, keys) if node is not None else None
                if m is None or not m.any(): continue
                q = (lab == 0) & m; lab[q] = i; got = got or bool(q.any())
            if got: present.append(k)
        return lab, org, present, (self._boneMaskArray(seg, grid) if bones else None)

    def _vrLabelsFast(self, seg, hc, grid, shape, bones):
        """_vrLabels と同じ答えを、ラベルの画像を 1 回だけ読んで作る。読めない形の時は None"""
        if not hasattr(self, "_labelLayers"): return None
        S = {}
        for w, node in (("tot", seg), ("hc", hc)):
            if node is None: continue
            L = self._labelLayers(node, grid)
            if L is None: return None
            sg = node.GetSegmentation(); S[w] = [(a, v, {i: sg.GetSegment(i).GetName().lower() for i in v}) for a, v in L]
        T = {w: [np.full(int(max([a.max()] if a.size else [0]) or 0) + 1 + max(v.values()), 127, np.int8) for a, v, _ in L] for w, L in S.items()}; org = []
        for i, (k, _, parts, side) in enumerate(self.VR_ORGANS, start=1):
            org.append((i, k, side))
            if k == "heart" and hc is not None: continue
            for which, keys in parts:
                for (a, v, nm), t in zip(S.get("hc" if which == "hc" else "tot", ()), T.get("hc" if which == "hc" else "tot", ())):
                    for sid, val in v.items():
                        if val > 0 and any(q.replace("_", " ") in nm[sid].replace("_", " ") for q in keys): t[val] = min(t[val], i)      # 先に書いた臓器を優先 = 番号の小さい方
        lab = np.full(shape, 127, np.int8)
        for w, L in S.items():
            for (a, _, _), t in zip(L, T[w]): np.minimum(lab, t[a], out=lab)
        lab[lab == 127] = 0; n = np.bincount(lab.ravel(), minlength=len(org) + 1); bn = None
        if bones:
            for a, v, nm in S["tot"]:
                m = self._labelLUT((a, v), [sid for sid in v if any(q in nm[sid] for q in BONE_KEYWORDS)])
                if m is not None: bn = m if bn is None else bn | m
        return lab, org, [k for i, k, _ in org if n[i] > 0], bn

    def _vrPlan(self, src, seg, hc, sp0, full, bone):
        """3 mm の粗い地図（臓器・骨）: どの範囲の材料が要るかを決める元"""
        h0 = 3.0; shp = np.maximum(np.ceil((full - 1) * sp0 / h0).astype(int) + 1, 1); g = self._vrGrid(src, (0, 0, 0), h0, shp)
        try: lab, org, present, bn = self._vrLabels(seg, hc, g, tuple(shp), bones=bone)
        finally: slicer.mrmlScene.RemoveNode(g)
        if (lab > 0).sum() < 60: raise RuntimeError("心臓のラベルがありません")
        A = self._vrMatrix(src, (0, 0, 0), (1.0,) * 3); return dict(h=h0, lab=lab, org=org, present=present, bone=bn, boned=bool(bone), up=float(A.GetElement(2, 2)), sp0=sp0, full=full, needs={})

    def _vrNeed(self, P, bud, bone, v=None, fit=None):
        """今の見え方（出す臓器・心臓のまわりだけか・骨）に要る材料: dict(lo, hi（mm の箱）, mg（まとめる数）, nz（スライスの間を分ける数）, H（粗い格子 mm）, near)
        NVIDIA の計算が使える PC は、いつも全部の範囲を元の細かさで（1 秒かからない）。普通の PC は、体幹の CT を丸ごと元の細かさで作ると 10 秒以上・8 GB かかるのに、描く画素はその 1/5 しかない → 見ている範囲だけ・描く細かさまでにする"""
        v = self._vrVisible() if v is None else v; fit = fit or getattr(self, "vrFit", "heart"); lab, h0, sp0 = P["lab"], P["h"], P["sp0"]; key = {k: i for i, k, _ in P["org"]}; gpu = VC.gpuBackend(0) is not None; on = tuple(i for i, k, _ in P["org"] if v.get(k, True) and k in P["present"]); hrt = [key[k] for k in self.VR_HEART if k in P["present"]]
        near = not bone and fit != "all" and any(i in on for i in hrt) and abs(P["up"]) > 0.85; ck = (gpu, bud, bool(bone)) if gpu or bone else (gpu, bud, near, None if near else on)
        if ck in P["needs"]: return P["needs"][ck]
        def box(m, d=13.0): b = _bbox3(m); return np.array([q.start for q in b]) * h0 - d, np.array([q.stop - 1 for q in b]) * h0 + d
        region = lab > 0; lo, hi = box(region); bud = min(bud, self.VR_BONE_BUDGET) if bone and not gpu else bud; ext = (P["full"] - 1) * sp0; g = lambda a, b: float(np.clip((np.prod(np.minimum(b, ext) - np.maximum(a, 0.0)) / bud) ** (1.0 / 3.0), 0.45, 3.0)); fine = bud >= self.VR_BUDGET["ultra"]; R = dict(near=False, bud=bud, H=1.5, mg=VRSource.merge(sp0, fine), nz=int(round(sp0[0] / 0.9)) if sp0[0] > 1.6 else 1); native = gpu
        if not gpu and hrt and abs(P["up"]) > 0.85:
            b = _bbox3(np.isin(lab, hrt))[0]; up, dn = self.VR_NEAR if P["up"] > 0 else self.VR_NEAR[::-1]; z0, z1 = max(lo[0], b.start * h0 - dn - 20.0), min(hi[0], (b.stop - 1) * h0 + up + 20.0)      # 20: ふちの計算（距離・ならし）が、見える所に届かないように
            if z1 - z0 >= 0.8 * (hi[0] - lo[0]): native = not bone                                                                                  # 心臓の CT: 分ける意味がない
            elif near: k0, k1 = max(0, int(z0 / h0)), int(np.ceil(z1 / h0)) + 1; m = region.copy(); m[:k0] = False; m[k1:] = False; lo, hi = box(m); lo[0], hi[0] = z0, z1; R["near"] = native = True
        if bone and P["bone"] is not None and P["bone"].any():                          # 骨も出す時: 心臓・血管の高さの骨が全部入るまで横に広げる
            z = [max(0, int(lo[0] / h0)), int(hi[0] / h0) + 1]; b = _bbox3(P["bone"][z[0]:z[1]])
            if b is not None: lo[1:] = np.minimum(lo[1:], [b[1].start * h0 - 5.0, b[2].start * h0 - 5.0]); hi[1:] = np.maximum(hi[1:], [b[1].stop * h0 + 5.0, b[2].stop * h0 + 5.0])
        if not native:
            if not bone and on:
                m = np.isin(lab, on + tuple(key[k] for k in ("ao", "br") if key["ao"] in on))
                if m.any():
                    a, b = box(m, 16.0); a, b = np.maximum(a, lo), np.minimum(b, hi)
                    if np.prod(b - a) < 0.7 * np.prod(hi - lo): lo, hi = a, b
            w = g(lo, hi); e = 1.0 if bone else 0.8; big = lambda p: max([1] + [k for k in (2, 3, 4) if k * p <= (e if k == 2 else 0.8) * w]); k = max(R["mg"][1], big(float(sp0[1:].max()))); kz = big(float(sp0[0])); sz = float(sp0[0]) * kz; R.update(mg=[kz, k, k], nz=max(1, int(round(sz / max(0.9, e * w)))) if sz > 1.6 else 1, H=2.0 if w > (1.45 if bone else 1.8) else 1.5)      # 骨のない画面（大動脈・血管）は、ステントの網目が埋まらないように細かめに
        R.update(lo=lo, hi=hi); P["needs"][ck] = R; return R

    @staticmethod
    def _vrFits(s, R):
        """材料 s で、見え方 R を描けるか（範囲が入っていて、細かさも足りる）"""
        q = s.need; return q is R or (bool((q["lo"] <= R["lo"] + 4.0).all() and (q["hi"] >= R["hi"] - 4.0).all()) and all(a <= b for a, b in zip(s.mg, R["mg"])) and s.nz * R["mg"][0] >= R["nz"] * s.mg[0])

    def _vrPrepare(self, status, bone):
        """材料（VRSource）を作る。同じ CT で、今の見え方に足りる物があれば、それを使う"""
        src, seg, hc = self._vrInputs(); sp0 = np.array(src.GetSpacing(), float)[::-1]; full = np.array(src.GetImageData().GetDimensions())[::-1]
        c = dict(self._cal()); bud = self._vrBudget(); m = self.layerModels.get("人工物")
        key = (src.GetID(), src.GetImageData().GetMTime(), seg.GetID(), hc.GetID() if hc is not None else "", bool(bone), bud, tuple(round(float(c.get(k) or 0), 1) for k in ("myo", "blood", "fat")),
               m.GetPolyData().GetNumberOfPoints() if m is not None and m.GetPolyData() is not None else 0)
        n = len(key); base = lambda q: q[:4] + q[5:n]; s = getattr(self, "_vrSrc", None); S = [q for q in [s] + list(getattr(self, "_vrKeep", None) or []) if q is not None and base(q.sig) == base(key)]; P = next((q.plan for q in S if q.plan["boned"] or not bone), None); self._vrKeep = None
        if P is not None:
            R = self._vrNeed(P, bud, bone)
            for q in S:
                if q.sig[4] == key[4] and self._vrFits(q, R): self._vrSrc = q; self._vrStash([x for x in S if x is not q]); return q, src
        self._vrAheadStop(); self._vrSrc = q = None; self._vrStash(S); del s, S, q; t0 = time.time(); status("VR を準備中（心臓・血管の範囲）…")
        if P is None: P = self._vrPlan(src, seg, hc, sp0, full, bone); R = self._vrNeed(P, bud, bone)      # まず 3 mm の格子で、描く範囲を決める
        q = self._vrCut(src, seg, hc, P, R, key, c, status); t1 = time.time(); s = self._vrDone(VRSource(*q["arg"]), q, src)
        s.info["s"] = (round(t1 - t0, 1), round(time.time() - t1, 1)); self._vrSrc = s; self._calVR = s.cal; return s, src

    def _vrCut(self, src, seg, hc, P, R, key, c, status=lambda m: None):
        """材料作りに要る物を、Slicer から取り出す（CT の一部・臓器の地図・金属の場所）"""
        sp0, full, bone, bud = P["sp0"], P["full"], key[4], key[5]; H = R["H"]; a = np.clip(np.floor(R["lo"] / sp0).astype(int), 0, full - 2); b = np.clip(np.ceil(R["hi"] / sp0).astype(int) + 1, a + 2, full); hu = slicer.util.arrayFromVolume(src)[tuple(slice(int(p), int(q)) for p, q in zip(a, b))]
        o = a + (np.array(R["mg"]) - 1) / 2.0
        status("VR を準備中（臓器の色分け）…"); shp = np.ceil((np.array(hu.shape) - 1) * sp0 / H).astype(int) + 1; g = self._vrGrid(src, o, H, shp)
        try: lab, org, present, bn = self._vrLabels(seg, hc, g, tuple(shp))
        finally: slicer.mrmlScene.RemoveNode(g)
        c = self._vrCalib(c, hu, sp0, lab, H, org)
        status("VR を準備中（CT のざらつきを取る・細かくする）…")
        return dict(arg=(hu, sp0, lab, H, org, c, bn, self._vrMetal(src, o, H, tuple(shp)), R["bud"], bud >= self.VR_BUDGET["ultra"], R["mg"], R["nz"], bone), a=a, b=b, o=o, P=P, R=R, key=key, present=present)

    def _vrDone(self, s, q, src):
        """できた材料に、何から作ったか・どの臓器があるか・臓器ごとの点を付ける"""
        _, _, _, H, org, c, bn = q["arg"][:7]; a, b, o, P, R, key, present = (q[k] for k in ("a", "b", "o", "P", "R", "key", "present")); s.sig = key + ((tuple(int(v) for v in a), tuple(int(v) for v in b), tuple(s.mg), s.nz, H),); s.origin = o; s.cal = c; s.plan = P; s.need = R
        have = set(present) | set(P["present"]); s.present = [k for _, k, _ in org if k in have and k not in ("cor", "bone")] + (["cor"] if "cor" in s.key and bool((s.lab2 == s.key["cor"]).any()) else []) + (["bone"] if bn is not None and bn.any() else [])
        s.present += (["metal"] if (s.metalNear is not None and s.metalNear.any()) or (key[-1] and R["near"]) else []) + (["calc"] if self.layerModels.get("石灰化") is not None else [])
        A = self._vrMatrix(src, o, (H,) * 3); A = np.array([[A.GetElement(r, c_) for c_ in range(4)] for r in range(3)]); s.up = float(A[2, 2] / H); s.pts = {}            # up: 材料の z の向きが、体の上（+1）か下（−1）か。 臓器ごとの点（全体を画面に収める・切る範囲を決める時に使う）
        for i, k, _ in org:
            q = np.argwhere(bn if k == "bone" else s.lab2 == i) if k != "bone" or bn is not None else np.zeros((0, 3), int)
            if len(q): q = np.concatenate([q[::max(1, len(q) // 3000)], q[[*q.argmin(0), *q.argmax(0)]]]); s.pts[k] = q[:, ::-1] @ A[:, :3].T + A[:, 3]
        return s

    def _vrAheadStop(self):
        """裏で作っている途中の材料があれば、やめる"""
        J = self.__dict__.pop("_vrJob", None)
        if J is not None and J["th"] is not None: J["th"].stop = True

    def _vrAhead(self, wait=1.5):
        """体幹の CT で心臓を見ている間に、「大動脈」の材料を裏で作っておく（普通の PC だと、押してから 4 秒ほど待つので）。マウス・キーで動かしている間は休む
        Slicer では、メインのスレッドが Python を休んでいる間も、裏のスレッドは進まない → 何もしていない時に、20 ms ずつ時間を渡す。Slicer の物に触るのは、始めと終わりだけ（メインのスレッドで）"""
        import threading, weakref
        s = getattr(self, "_vrSrc", None)
        if s is None or getattr(self, "_vrJob", None) is not None or not self._vrCropped(s) or "ao" not in s.plan["present"]: return False
        R = self._vrNeed(s.plan, s.sig[5], False, {k: k in ("ao", "br", "metal", "calc") for k in self._vrVisible()}, "all"); K = [s] + list(getattr(self, "_vrKeep", None) or []); size = np.prod((R["hi"] - R["lo"]) / (s.sp0 * R["mg"])) * R["nz"] * 8 + np.prod((R["hi"] - R["lo"]) / R["H"]) * 50
        if any(self._vrFits(q, R) for q in K if not q.sig[4]) or 0.12 * (self._ramBytes() - 8e9) < size + sum(q.bytes() for q in K[1:]): return False
        J = self._vrJob = dict(th=None, t=time.time(), k=None, out=None, q=None); ref = weakref.ref(self); base = s.sig[:8]; plan = s.plan; same = lambda q: q is not None and q.sig[:4] + q.sig[5:8] == base[:4] + base[5:]; del s, K

        def work():
            try: J["out"] = VRSource(*J["q"]["arg"])
            except BaseException as e: J["err"] = repr(e)                                  # ここで print しない（画面の記録は、メインのスレッドからだけ）

        def tick():
            L = ref(); th = J["th"]
            if L is None or L.__dict__.get("_vrJob") is not J:
                if th is not None: th.stop = True
                return
            try:
                now = time.time(); k = (L._camera().GetMTime(),) + tuple(n.GetMTime() for n in (slicer.mrmlScene.GetNodeByID("vtkMRMLSliceNode" + c) for c in ("Red", "Yellow", "Green")) if n is not None)
                if k != J["k"] or L.__dict__.get("_mv") is not None or L.__dict__.get("_vrMoving") or L.__dict__.get("on4D") or int(qt.QApplication.mouseButtons()) != 0 or not L._mine(): J["t"] = now; J["k"] = k      # 3D・断面を動かしている（ほかの画面にいる）間は休む
                free = now - J["t"]
                if th is not None: th.hold = free <= 0.35
                if th is None:
                    if free > wait:
                        src, seg, hc = L._vrInputs()
                        if not same(L._vrSrc): L._vrAheadStop(); return
                        J["q"] = q = L._vrCut(src, seg, hc, plan, R, base, dict(L._vrSrc.cal)); q["arg"] = (np.array(q["arg"][0]),) + q["arg"][1:]; q["src"] = src; J["th"] = th = threading.Thread(target=work, name="cvBack", daemon=True); th.stop = th.hold = False; th.start()
                elif free > 0.35:
                    th.join(0.02)
                    if not th.is_alive():
                        L._vrJob = None; q, out = J["q"], J["out"]
                        if out is not None and slicer.mrmlScene.IsNodePresent(q["src"]) and same(L._vrSrc): L._vrStash(list(L._vrKeep or []) + [L._vrDone(out, q, q["src"])])
                        elif J.get("err"): print("VR の先回り:", J["err"])
                        return
                qt.QTimer.singleShot(8 if free > 0.35 else 150, tick)
            except Exception as e: L._vrAheadStop(); print("VR の先回り:", e)
        qt.QTimer.singleShot(300, tick); return True

    def _vrStash(self, S):
        """見え方を行き来する時のために、前の材料を取っておく（作り直すと数秒）。メモリに余裕のある分だけ"""
        ram = self._ramBytes() if S else 0
        if S and VC.gpuBackend(0) is not None: K = S[:1] if ram > (40e9 if S[0].sig[4] else 15e9) else []
        else:
            K = []; room = 0.12 * (ram - 8e9)
            for q in S:
                room -= q.bytes()
                if room >= 0: K.append(q)
        self._vrKeep = K or None

    def _vrCalib(self, c, hu, sp, lab, h, org):
        """心筋・血液の CT 値が無い時（古い症例・心腔ラベルなし）は、ラベルの中で測る"""
        if c.get("myo") is not None and c.get("blood") is not None: return c
        try:
            key = {k: i for i, k, _ in org}; ix = [np.clip(np.rint(np.arange(n) * h / s).astype(int), 0, m - 1) for n, s, m in zip(lab.shape, sp, hu.shape)]; C = hu[np.ix_(*ix)]
            def med(k):
                m = lab == key.get(k, -1)
                if m.sum() < 60: return None
                q = _erodeCoarse(m, 1); return float(np.median(C[q if q.sum() > 40 else m]))
            vm, vb, vr = med("myo"), med("lv") or med("ao"), med("rv")
            if c.get("myo") is None and vm is not None: c["myo"] = vm
            if c.get("blood") is None and vb is not None: c["blood"] = vb
            if c.get("rv") is None and vr is not None: c["rv"] = vr
            c.setdefault("fat", -80.0); print("VR 用に CT 値を測定:", {k: round(v) for k, v in c.items() if isinstance(v, float)})
        except Exception as e: print("VR calib:", e)
        return c

    def _vrMetal(self, src, o, h, shape):
        """人工物（金属）の面の点の近く（2.5 mm）のマスク。無ければ None"""
        from vtk.util.numpy_support import vtk_to_numpy
        n = self.layerModels.get("人工物"); pd = n.GetPolyData() if n is not None else None
        if pd is None or pd.GetNumberOfPoints() == 0: return None
        m = self._vrHits(vtk_to_numpy(pd.GetPoints().GetData()), src, o, h, shape); return _withinMM(m, 2.5, h) if m.any() else None

    def _vrHits(self, P, src, o, h, shape):
        G = self._vrMatrix(src, o, (h,) * 3); G.Invert(); A = np.array([[G.GetElement(r, c) for c in range(4)] for r in range(3)]); P = np.asarray(P, float)
        q = np.rint(P @ A[:, :3].T + A[:, 3])[:, ::-1].astype(int); q = q[np.all((q >= 0) & (q < np.array(shape)), axis=1)]; m = np.zeros(shape, bool); m[q[:, 0], q[:, 1], q[:, 2]] = True; return m

    def _vrTintList(self, s, src):
        """VR の色に重ねる範囲（パッチなど）: [(粗い格子のマスク, 色)]。self.vrTints = [dict(mask, ijkToRAS, color)] と、CV.vrTint の付いた面の点"""
        from vtk.util.numpy_support import vtk_to_numpy
        from scipy import ndimage
        L = []
        for t in getattr(self, "vrTints", None) or []:
            m = t.get("mask")
            if m is not None and m.any(): ix = np.argwhere(m)[:, ::-1]; A = np.asarray(t["ijkToRAS"], float); L.append((ix @ A[:3, :3].T + A[:3, 3], t.get("color", (0.15, 0.85, 0.35))))
        for n in slicer.util.getNodesByClass("vtkMRMLModelNode"):
            tc = n.GetAttribute("CV.vrTint"); pd = n.GetPolyData()
            if tc and pd is not None and pd.GetNumberOfPoints(): L.append((vtk_to_numpy(pd.GetPoints().GetData()), tuple(float(x) for x in tc.split(","))))
        out = []
        for P, c in L:
            m = self._vrHits(P, src, s.origin, s.h, s.lab.shape)
            if m.any(): out.append((ndimage.binary_dilation(m, iterations=1), np.array(c, np.float32)))
        return out

    def _vrColors(self, s):
        """臓器の番号 → 血液の色・組織（壁・心筋）の色"""
        n = max(i for i, _, _ in s.organs) + 1; col = np.tile(np.array(self.VR_COL["heart"], np.float32), (n, 1)); tis = np.tile(np.array(self.VR_MUSCLE, np.float32), (n, 1)); nat = self.vrColor() == "natural"; inn = self._vrStyle() == "natural-in"
        for i, k, side in s.organs:
            c = np.array(self.VR_COL[k], np.float32); col[i] = np.array((self.VR_NATIN if inn else self.VR_NAT)[side], np.float32) if nat else c
            if inn and k in ("ao", "br"): col[i] = (0.84, 0.56, 0.44)
            if nat and self._vrStyle() == "outer" and k in self.VR_NATOUT: col[i] = tis[i] = self.VR_NATOUT[k]; continue
            if k == "bone": col[i] = tis[i] = c
            elif k in ("ao", "br"): tis[i] = self.VR_WALL                                 # 大動脈の壁・血栓
            elif k == "cor": tis[i] = (0.84, 0.20, 0.13) if nat else c
            elif nat: tis[i] = self.VR_MUSCLE if k in ("myo", "lv", "rv", "heart") else (0.78, 0.46, 0.38)
            elif k == "myo": tis[i] = c
            else: tis[i] = c * 0.50 + 0.36                                              # 壁は、その部屋の色を淡く
        if nat and "cor" in s.key and self._vrStyle() != "outer": col[s.key["cor"]] = (0.70, 0.17, 0.13)
        if nat: col[0] = self.VR_NAT[""]
        return col, tis

    VR_NEAR = (110.0, 45.0)                                                                    # 心臓を見ている時に描く高さ: 心臓の上・下（mm）。上は弓部と頸部分枝の根元まで

    def _vrWindow(self, s):
        """焼く範囲: (材料の中の (始まり, 終わり) mm の箱, 心臓のまわりだけか)。体幹の CT を丸ごと同じ細かさで焼くと、心臓を見ている時も画素が 1.3 mm まで粗くなる → 見ている臓器の範囲だけを細かく。全部焼く時は (None, False)"""
        v = self._vrVisible()
        if v.get("bone", False): return None, False
        on = tuple(sorted(i for i, k, _ in s.organs if v.get(k, True) and k in s.pts)); hrt = [s.key[k] for k in self.VR_HEART if k in s.pts]; near = getattr(self, "vrFit", "heart") != "all" and any(i in on for i in hrt) and abs(s.up) > 0.85; key = (on, near)
        if key not in s.wins:
            m = np.isin(s.lab2, on); h = s.h; lim = None
            if near:
                b = _bbox3(np.isin(s.lab2, hrt)); a, c = b[0].start * h, (b[0].stop - 1) * h; up, dn = self.VR_NEAR if s.up > 0 else self.VR_NEAR[::-1]; lim = (a - dn, c + up); k0, k1 = max(0, int(np.ceil(lim[0] / h))), int(np.floor(lim[1] / h)) + 1; m[:k0] = False; m[k1:] = False
            b = _bbox3(m) if m.any() else None; box = None
            if b is not None:
                lo = np.array([q.start * h for q in b]) - 13.0; hi = np.array([(q.stop - 1) * h for q in b]) + 13.0
                if lim is not None: lo[0] = max(lo[0], lim[0]); hi[0] = min(hi[0], lim[1])
                full = (np.array(s.shape) - 1) * s.sp; d = np.minimum(hi, full) - np.maximum(lo, 0.0)
                if np.prod(d) < 0.85 * np.prod(full) or (near and self._vrCropped(s)): box = (tuple(float(x) for x in np.round(lo, 1)), tuple(float(x) for x in np.round(hi, 1)))
            s.wins[key] = (box, bool(near and box is not None and (self._vrCropped(s) or max(lo[0], 0.0) > 15.0 or hi[0] < full[0] - 15.0)))
        return s.wins[key]

    @staticmethod
    def _vrCropped(s): return bool((getattr(s, "need", None) or {}).get("near"))               # 心臓のまわりだけで作った材料か

    def setupVR(self, status=lambda m: None):
        """元の CT から、臓器ごとに色分けした VR を作る（または、色・表示する臓器が変わった分だけ作り直す）"""
        if getattr(self, "vrMode", None) not in self.VR_MODES: self.vrMode = "tissue"
        t0 = time.time(); vis = self._vrVisible(); s, src = self._vrPrepare(status, bool(vis.get("bone", False))); t1 = time.time()
        node = slicer.mrmlScene.GetFirstNodeByName("CV VR")
        if node is not None and not node.IsA("vtkMRMLVectorVolumeNode"): slicer.mrmlScene.RemoveNode(node); node = None
        if node is None: node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLVectorVolumeNode", "CV VR"); self._put(node)
        node.SetSaveWithScene(False); node.SetHideFromEditors(True)                        # 症例のファイルには入れない（開いた時に作り直す方が速く、ファイルも小さい）
        from vtk.util.numpy_support import vtk_to_numpy
        box, near = self._vrWindow(s); win = s.grid(box); img = node.GetImageData(); z, y, x = win[2]; s.view = None
        if img is None or tuple(img.GetDimensions()) != (x, y, z) or img.GetNumberOfScalarComponents() != 4 or img.GetScalarType() != vtk.VTK_UNSIGNED_CHAR:
            img = vtk.vtkImageData(); img.SetDimensions(x, y, z); img.AllocateScalars(vtk.VTK_UNSIGNED_CHAR, 4); new = True
        else: new = False
        status("VR を準備中（色と影）…"); col, tis = self._vrColors(s); s.fatOn = tuple(s.key[k] for k in self.VR_HEART if k in s.key) if self.vrColor() == "natural" and self._vrStyle() == "outer" else None; node.SetAttribute("CV.vrSig", "")      # 書きかけで失敗した時に、前の選び方の VR として使い回さない
        out = vtk_to_numpy(img.GetPointData().GetScalars()).reshape(z, y, x, 4); s.compose(out, vis, col, tis, self.VR_FATOUT if s.fatOn else self.VR_FAT, self.VR_METAL, self.VR_CALC, self._vrTintList(s, src), outer=getattr(self, "vrMode", None) == "outer", grid=win)
        t2 = time.time(); s.info["empty"] = round(VC.markEmpty(out), 2); s.info["mark_s"] = round(time.time() - t2, 2)
        img.GetPointData().GetScalars().Modified(); img.Modified()
        if new: node.SetAndObserveImageData(img)
        node.SetIJKToRASMatrix(self._vrMatrix(src, s.origin + win[0] / s.sp0, (win[1],) * 3)); node.Modified(); s.view = win + (near,); s.info.update(mm=round(win[1], 2), shape=win[2])
        dn = self._vrDisplayFor(node); self.vrNode, self.vrDisplay = node, dn; self.vrDownUsed = self._vrDownFactor(); self.vrScale = (s.myo, s.fat, s.bL)
        try: node.SetAttribute("CV.vrSig", self._vrSig())                                  # 何から作った VR か（同じならそのまま使う）
        except Exception as e: print("VR sig:", e)
        self.setVRWindow(); s.info["compose_s"] = round(time.time() - t1, 1); print("VR:", {**s.info, "all_s": round(time.time() - t0, 1)}); status("VR の準備ができました")
        try: self._vrAhead()
        except Exception as e: print("VR の先回り:", e)
        return dn

    def _vrDisplayFor(self, node):
        """VR の表示ノード（GPU の設定つき）。最初は安全な「標準」の画質（弱い GPU で最高の画質をいきなり描くと 2 秒を超え、Windows が GPU をリセットして強制終了になる）"""
        vrl = slicer.modules.volumerendering.logic(); dn = vrl.GetFirstVolumeRenderingDisplayNode(node) or vrl.CreateDefaultVolumeRenderingNodes(node); old = getattr(self, "vrDisplay", None) is dn
        if not old: dn.SetVisibility(False)
        vp = dn.GetVolumePropertyNode()
        for n in (dn, vp, vp.GetStorageNode() if vp is not None else None):                # 表示の設定と、その置き場も、症例のファイルに残さない
            if n is not None: n.SetSaveWithScene(False)
        try:
            vn = self._viewNode(); vn.SetVolumeRenderingSurfaceSmoothing(False)          # 描き始めをばらつかせる設定。切り口のふちに点々が出る。木目は元の画像の方で消した（版 28）
            if not old: vn.SetVolumeRenderingQuality(1); vn.SetVolumeRenderingOversamplingFactor(1.0)
        except Exception as e: print("VR quality:", e)
        try: dn.SetClipping(False)                                            # 切断は GPU の「切り取り面」で（Slicer 標準の切り取りは、面を動かすたびに全体を CPU で塗り直すので重い）
        except Exception as e: print("VR clip:", e)
        self._installVRClip()
        if not old: self.vrWin = None
        self._vrShader(dn); return dn

    def _vrShader(self, dn):
        """VR の描き方の差し替え（vr_shader.py）を入れる。確かめた VTK（9.6 = Slicer 5.12）だけ。ほかの版では何もしない（見た目は少しざらつくが、描けなくなることはない）"""
        try:
            v = vtk.vtkVersion(); ok = (v.GetVTKMajorVersion(), v.GetVTKMinorVersion()) == (9, 6)
            if not ok or not hasattr(dn, "GetOrCreateShaderPropertyNode") or self._vrShaderBad(False): return False
            sn = dn.GetOrCreateShaderPropertyNode(slicer.mrmlScene); sn.SetSaveWithScene(False); sp = sn.GetShaderProperty(); L = self._vrLook() if self._vrCine() else None; key = (id(sp), str(L))
            if getattr(self, "_vrShaderKey", None) == key: return True
            R = [("//VTK::PreComputeGradients::Impl", VS.SKIP)] + ([("//VTK::ComputeLighting::Exit", VS.FLAT)] if L is None else VS.cine(**L))
            self._vrShaderOn = sp; self._vrLamp()
            if L is not None: self._vrClipUniform(None); self._vrAA(True)
            sp.ClearAllFragmentShaderReplacements(); self._vrShaderOn, self._vrShaderKey = sp, key; self._vrCineOn = L is not None
            for k, t in R: sp.AddFragmentShaderReplacement(k, not k.endswith("::Exit"), t, True)      # …::Exit は、VTK が自分の文を入れた後にできる目印 → 後から当てる（先に当てると、何も起きない）
            m = self._vrMapper()
            if m is not None: m.Modified()                                             # 差し替えただけでは、カメラが動くまで古いプログラムで描き続ける
            return True
        except Exception as e: print("VR shader:", e); return False

    def _vrLamp(self, on=None):
        """中に入って見る時の、手もとの灯り"""
        if on is not None: self._vrInside = bool(on)
        sp = getattr(self, "_vrShaderOn", None); v = (id(sp), 1.0 if getattr(self, "_vrInside", False) else 0.0)
        if sp is not None and getattr(self, "_vrLampV", None) != v: sp.GetFragmentCustomUniforms().SetUniformf("cvIn", v[1]); self._vrLampV = v

    def _vrShaderBad(self, cine): return (getattr(slicer, "_cvShaderOK", None) or {}).get(bool(cine)) is False

    def _vrShaderCheck(self):
        """差し替えた描き方が、この PC の GPU で動くか（起動ごと・描き方ごとに 1 回、1 コマ描いて確かめる）。動かない時は、影なしの描き方 → VTK そのままの描き方、の順に戻す（VR が真っ黒にならない）"""
        S = getattr(slicer, "_cvShaderOK", None)
        if S is None: S = slicer._cvShaderOK = {}
        for _ in range(3):
            k = bool(getattr(self, "_vrCineOn", False)); dn = getattr(self, "vrDisplay", None)
            if dn is None or getattr(self, "_vrShaderKey", None) is None or k in S: return
            ow = vtk.vtkOutputWindow.GetInstance(); so = vtk.vtkStringOutputWindow(); vtk.vtkOutputWindow.SetInstance(so)
            try: self._view().forceRender()
            finally: vtk.vtkOutputWindow.SetInstance(ow)
            t = (so.GetOutput() or "").lower(); S[k] = not ("error" in t and "shader" in t)
            if S[k]: return
            print("VR の描き方（%s）が、この GPU で動きません → 前の描き方に戻します" % ("影つき" if k else "影なし")); self._vrShaderKey = None
            if not self._vrShader(dn):
                sp = dn.GetOrCreateShaderPropertyNode(slicer.mrmlScene).GetShaderProperty(); sp.ClearAllFragmentShaderReplacements(); self._vrCineOn = False; m = self._vrMapper()
                if m is not None: m.Modified()

    def _vrCine(self):
        """光の影つきで描くか（NVIDIA の強い GPU だけ）"""
        return self._vrBudget() >= self.VR_BUDGET["ultra"] and not self._vrShaderBad(True)

    def _vrLook(self):
        """光の組み方と質感（陰影の 3 段階）。つやの強さだけは、ほかの GPU と同じく表示の設定（in_specular）も掛かる"""
        self._shade(); return dict(VS.LOOK.get(self.shadeLevel, VS.LOOK["ふつう"]))

    def _vrClipUniform(self, plane):
        """影の計算に、今の切断面を伝える（切り取った所は光をさえぎらない）。plane: (中心, 残す側の法線)（RAS）/ None = 切っていない / False = 影なし（切断面が 2 枚以上の時）"""
        sp = getattr(self, "_vrShaderOn", None); node = getattr(self, "vrNode", None)
        if sp is None: return
        if plane is False: v = (0.0, 0.0, 0.0, -1e30)
        elif plane is None or node is None: v = (0.0, 0.0, 0.0, 1.0)
        else:
            M = vtk.vtkMatrix4x4(); node.GetIJKToRASMatrix(M); A = np.array([[M.GetElement(r, c) for c in range(4)] for r in range(3)]); c, n = np.array(plane[0], float), np.array(plane[1], float)
            w = n @ A[:, :3]; d = float(n @ (A[:, 3] - c)) - 0.5 * float(w.sum()); v = tuple(float(x) for x in w) + (d,)      # 画素の中心は +0.5 の所（テクスチャの座標 × 画素の数）
        v = tuple(round(x, 5) if abs(x) < 1e20 else x for x in v)
        if getattr(self, "_vrClipV", None) != (id(sp), v): sp.GetFragmentCustomUniforms().SetUniform4f("cvClip", v); self._vrClipV = (id(sp), v)

    # ---- 表示する臓器
    VR_HEART = ("lv", "la", "rv", "ra", "myo", "heart")

    def _vrShownPts(self):
        """VR に今出ている臓器の点（RAS）。心臓が出ている時は心臓だけ（体幹の CT でも心臓が小さくならない）。vrFit = "all" なら全部。VR を出していない・材料が無い時は None"""
        s = getattr(self, "_vrSrc", None)
        if s is None or not getattr(self, "vrOn", False) or getattr(self, "on4D", False): return None
        v = self._vrVisible(); P = {k: p for k, p in s.pts.items() if v.get(k, True)}
        if getattr(self, "vrFit", "heart") != "all": P = {k: p for k, p in P.items() if k in self.VR_HEART} or P
        return np.concatenate(list(P.values())) if P else None

    def vrNotes(self):
        """VR の絵で気をつけること（画面の左上に出す）: AI の形で補った部屋・厚いスライス"""
        s = getattr(self, "_vrSrc", None); out = []
        if s is None: return out
        v = self._vrVisible(); nm = {k: n for k, n, *_ in self.VR_ORGANS}; ai = [nm[k] for k in s.info.get("ai", []) if v.get(k, True)]
        if ai: out.append("造影が薄い " + "・".join(ai) + " は AI の形で補っています")
        if s.view is not None and s.view[3]: out.append("心臓のまわりだけを細かく描いています（「全体表示」で全部）")
        if s.sp0[0] >= 2.5: out.append(f"スライス間隔 {s.sp0[0]:.1f} mm: 間はつないだ絵です（細かい形は出ません）")
        return out

    def _vrVisible(self):
        """臓器の鍵 → 出すか。骨は、はじめは出さない"""
        v = getattr(self, "vrVis", None)
        if v is None: v = self.vrVis = {}
        return {**{k: k != "bone" for k in [o[0] for o in self.VR_ORGANS] + [e[0] for e in self.VR_EXTRA]}, **v}

    def setVRVisible(self, keys=None, only=None, status=lambda m: None):
        """出す臓器を変える。keys: {鍵: 出すか} / only: この鍵だけを出す（"all" = 骨のほか全部）"""
        old = self._vrVisible()
        if only is not None: v = {k: (k != "bone" if only == "all" else k in only) for k in old}
        else: v = {**old, **(keys or {})}
        self.vrVis = v
        if v != old: self._vrRefresh(status)
        return v != old

    def setVRColor(self, c, status=lambda m: None):
        self._vrColor = c if c in ("organ", "natural") else "organ"
        try: qt.QSettings().setValue(self.VR_COLOR_KEY, self._vrColor)
        except Exception: pass
        self._vrRefresh(status)

    def _vrRefresh(self, status=lambda m: None):
        """色・表示する臓器が変わった時: VR を出している時だけ、すぐ作り直す（出していない時は、次に出す時に）"""
        if getattr(self, "vrOn", False) and getattr(self, "vrDisplay", None) is not None:
            self.setupVR(status); self._refrac()
            if not getattr(self, "on4D", False):
                try: self._tuneVR()                                                     # 焼く範囲が変わると画素の数も変わる → その大きさで測った画質に（初めての大きさの時だけ測る）
                except Exception as e: print("tuneVR:", e)
            self._view().scheduleRender()
        else: self.vrDisplay = None

    VR_CACHE_VER = "2"

    def _vrSig(self):
        """VR の色の元（CT・表示する臓器・色・パッチの色と形）。同じなら作り直さない"""
        import hashlib
        src = getattr(self, "sourceVolume", None); s = getattr(self, "_vrSrc", None)
        parts = [self.VR_CACHE_VER, src.GetID() if src is not None else "", repr(s.sig) if s is not None else "", self.vrColor(), repr(sorted(self._vrVisible().items())), self._vrStyle(), repr(self._vrWindow(s)) if s is not None else ""]
        if getattr(s, "plan", None) is not None and not self._vrFits(s, self._vrNeed(s.plan, s.sig[5], bool(self._vrVisible().get("bone", False)))): parts.append("ほかの材料が要る")
        for n in slicer.util.getNodesByClass("vtkMRMLModelNode"):
            tc = n.GetAttribute("CV.vrTint"); pd = n.GetPolyData()
            if tc and pd is not None and pd.GetNumberOfPoints(): parts.append(f"{n.GetName()}|{tc}|{pd.GetNumberOfPoints()}|" + ",".join(f"{x:.1f}" for x in pd.GetBounds()))
        for t in getattr(self, "vrTints", None) or []:
            m = t.get("mask"); parts.append(f"mask|{int(m.sum()) if m is not None else 0}|{t.get('color')}")
        return hashlib.md5("\n".join(parts).encode("utf-8")).hexdigest()

    def _reuseVR(self):
        """今ある VR が、今の CT・臓器の選び方・色・パッチと同じなら、作り直さずに使う"""
        node = slicer.mrmlScene.GetFirstNodeByName("CV VR"); s = getattr(self, "_vrSrc", None)
        if s is None or s.view is None or node is None or not node.IsA("vtkMRMLVectorVolumeNode") or node.GetImageData() is None or node.GetAttribute("CV.vrSig") != self._vrSig(): return False
        self.vrNode, self.vrDisplay = node, self._vrDisplayFor(node); self.vrScale = (s.myo, s.fat, s.bL); self.setVRWindow(); return True

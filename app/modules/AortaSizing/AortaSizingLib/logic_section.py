# -*- coding: utf-8 -*-
"""大動脈サイジング: 断面の輪郭（外周・内腔）と径・径の推移
AortaSizingLogic の一部（SectionMixin）。元の AortaSizing.py の中身をそのまま移したもの。"""
from .common import *


class SectionMixin:

    # ---------------------------------------------------------------- 断面（表面を平面で切る）
    def _cutter(self, mode):
        c = self._cutters.get(mode)
        if c is None:
            pl = vtk.vtkPlane(); cut = vtk.vtkCutter(); cut.SetInputData(self.surf[mode]); cut.SetCutFunction(pl)
            con = vtk.vtkPolyDataConnectivityFilter(); con.SetInputConnection(cut.GetOutputPort()); con.SetExtractionModeToClosestPointRegion()
            st = vtk.vtkStripper(); st.SetInputConnection(con.GetOutputPort()); st.JoinContiguousSegmentsOn()
            c = self._cutters[mode] = (pl, con, st)
        return c

    def _section(self, k, mode=None, path=None):
        """断面の輪郭（2D 座標、mm）。手直しがあればそれ。無ければ AI ラベルの輪郭を目安に、元の CT 上で縁を正確化"""
        mode = mode or self.mode; path = path or self.path
        key = (path, mode, int(k))
        ov = self.override.get(key)
        if ov is not None: return ov
        if key in self.cache: return self.cache[key]
        xy = None
        if getattr(self, "precise", True):
            try:
                gl = self._sectionSurf(k, "lumen", path); go = self._sectionSurf(k, "outer", path)
                both = self._edgeContour(int(k), path, "both", gl, go)
                if both is not None:
                    for md, v in zip(("lumen", "outer"), both):
                        kk = (path, md, int(k))
                        if kk not in self.cache and v is not None: self.cache[kk] = v
                    xy = both[0] if mode == "lumen" else both[1]
            except Exception as e:
                print("edge:", e); xy = None
        if xy is None: xy = self._sectionSurf(k, mode, path); self.cache[("q", path, mode, int(k))] = 0.0
        self.cache[key] = xy
        return xy

    def edgeQ(self, k, mode=None, path=None):
        """その断面の輪郭を、どう決めたか → ("手直し" / "CT" / "一部 AI" / "AI" / "なし", CT で縁が取れた向きの割合 0〜1)。AI = ラベルの輪郭のまま（CT で縁が見つからなかった）"""
        mode = mode or self.mode; path = path or self.path
        if (path, mode, int(k)) in self.override: return "手直し", float("nan")
        if self._section(k, mode, path) is None: return "なし", 0.0
        q = self.cache.get(("q", path, mode, int(k)), float("nan")); return ("AI" if q == 0 else "CT" if q >= 0.9 else "一部 AI"), q

    def _sectionSurf(self, k, mode, path):
        """AI ラベルから作った血管表面を、中心線に直交する面で切った輪郭（目安）"""
        key = ("surf", path, mode, int(k))
        if key in self.cache: return self.cache[key]
        F = self.frames[path]; P, T, N, B = F["P"][k], F["T"][k], F["N"][k], F["B"][k]
        pl, con, st = self._cutter(mode)
        pl.SetOrigin(*P); pl.SetNormal(*T); con.SetClosestPoint(*P)
        cut = con.GetInputAlgorithm(); cut.Update(); xy = None
        if cut.GetOutput().GetNumberOfPoints() == 0:                       # 何も切れない（その面に血管表面が無い）→ VTK の警告を出さない
            self.cache[key] = None; return None
        st.Update(); pd = st.GetOutput()
        if pd.GetNumberOfLines():
            from vtk.util.numpy_support import vtk_to_numpy
            pts = vtk_to_numpy(pd.GetPoints().GetData()); ids = vtk.vtkIdList(); best = None
            lines = pd.GetLines(); lines.InitTraversal()
            while lines.GetNextCell(ids):
                idx = [ids.GetId(i) for i in range(ids.GetNumberOfIds())]
                if best is None or len(idx) > len(best): best = idx
            q = pts[best] - P
            xy = _resample(np.c_[q @ B, q @ N])
            if xy is not None and (np.hypot(*xy.mean(0)) > 25 or _polyMetrics(xy)["dmax"] > self.MAX_D): xy = None
        self.cache[key] = xy
        return xy

    # ---------------------------------------------------------------- 正確な輪郭: 元の CT 上で、中心から放射状に「濃さが一番急に変わる所」を探す（サブピクセル）
    NRAY = 120
    RAY_DR = 0.15
    WALL_HU = 40.0                                                            # 壁（と壁在血栓）の CT 値の目安。内腔と外周の縁は、これと両側の中間の値で決める
    MAX_D = 110.0                                                             # これより大きい輪郭は信用しない（斜めに切れた断面・隣の血管とつながった断面）。前は 80 mm で、大きい瘤の最大径が前後の値で埋められていた

    def _ensureArrF(self):
        """元の CT の 3 次スプラインの係数（断面の縁・伸ばした画像・画像の書き出しで使う）と、体の座標 → 格子の行列。今の CT（self.vol）について 1 回だけ作る。
        前は行列を 1 度作ると作り直さず、別の症例を開いた後も前の症例の行列で CT を読んでいた（断面の縁・径がずれる）。
        また CT の float32 の写し（4 バイト/画素）と float64 の係数（8 バイト/画素）を持っていた（1 mm・600 枚の CT で約 1.9 GB）→ 写しは持たず、係数は float32（約 0.6 GB）"""
        if getattr(self, "arrF", None) is None or getattr(self, "_arrFor", None) is not self.vol:
            from scipy import ndimage
            self.arr = slicer.util.arrayFromVolume(self.vol)                    # 写さない（しきい値の比べにだけ使う）
            self.arrF = _splineCoef(self.arr)                                  # CPU の数だけ同時に（前は 1 つで約 16 秒。値は 1 ビットも同じ）
            self._rasToIjk = np.linalg.inv(self._ijk2ras()); self._arrFor = self.vol

    @staticmethod
    def _polar(xy, c, th):
        q = xy - c; a = np.arctan2(q[:, 1], q[:, 0]); r = np.hypot(q[:, 0], q[:, 1])
        o = np.argsort(a); a, r = a[o], r[o]
        return np.interp(th, a, r, period=2 * np.pi)

    def _mapF(self, coords, order):
        """CT の係数（arrF）を点 coords (3, m) で読む = ndimage.map_coordinates(arrF, coords, order, prefilter=False, mode="nearest")。
        径の推移をまとめて計算している間（_profile がメインのスレッドで作ったプール）は、点を分けて同時に読む（点ごとに別の計算なので値は同じ）"""
        from scipy import ndimage
        pool = getattr(self, "_mapPool", None); m = coords.shape[1]; n = min(getattr(self, "_mapPoolN", 1), m // 4000)
        if pool is None or n < 2:
            return ndimage.map_coordinates(self.arrF, coords, order=order, prefilter=False, mode="nearest")
        out = np.empty(m, self.arrF.dtype); edges = [m * i // n for i in range(n + 1)]
        def job(i):                                                          # ワーカーは scipy.ndimage だけ（行列の計算はしない）
            out[edges[i]:edges[i + 1]] = ndimage.map_coordinates(self.arrF, coords[:, edges[i]:edges[i + 1]], order=order, prefilter=False, mode="nearest")
        list(pool.map(job, range(n)))
        return out

    def _rays(self, P, B, N, c, th, R):
        from scipy import ndimage
        d = np.c_[np.cos(th), np.sin(th)]                                   # 断面内の向き
        X = c[None, None, :] + R[None, :, None] * d[:, None, :]              # (ray, r, 2)
        W = P + X[..., :1] * B + X[..., 1:] * N                              # 世界座標
        A = self._rasToIjk; H = W.reshape(-1, 3) @ A[:3, :3].T + A[:3, 3]
        prof = self._mapF(np.array([H[:, 2], H[:, 1], H[:, 0]]), 3).reshape(len(th), len(R))
        return ndimage.gaussian_filter(prof, (0.8, 1.0)), d

    def _cleanRadii(self, r, ref):
        from scipy import ndimage
        med = ndimage.median_filter(r, size=9, mode="wrap")
        bad = np.abs(r - med) > np.maximum(1.5, 0.15 * med)
        r = np.where(bad, med, r)
        r = ndimage.gaussian_filter1d(r, 1.2, mode="wrap")
        return np.clip(r, 0.3 * ref.min(), None)

    def _blobGuide(self, P, B, N, c0, rlim):
        """元の CT で、中心線のそばの造影された塊（内腔）を直接さがして目安の円にする（ラベルが細い・ずれている時）"""
        from scipy import ndimage
        h = 0.25; u = np.arange(-rlim, rlim + 1e-6, h); UU, VV = np.meshgrid(u, u)
        W = P + (c0[0] + UU)[..., None] * B + (c0[1] + VV)[..., None] * N
        A = self._rasToIjk; H = W.reshape(-1, 3) @ A[:3, :3].T + A[:3, 3]
        img = self._mapF(np.array([H[:, 2], H[:, 1], H[:, 0]]), 1).reshape(UU.shape)
        # 注: arrF は 3 次スプラインの係数（縁が強調された像）で、CT の値そのものではない。CT の値（self.arr）で読む案も試した（2026-11-25）:
        #     違いはほとんど腸骨の数断面で 1 mm 前後、大きいのは腸骨の分かれ目（測る場所ではない）だけ。輪郭を重ねた絵を見て、変えないと決めた（今の読み方のまま）
        m = ndimage.binary_opening((img > self.thr) & (img < 1200) & (UU ** 2 + VV ** 2 <= rlim ** 2), iterations=2)
        lab, n = ndimage.label(m)
        if n == 0: return None
        ii = np.argwhere(m); d2 = (UU[m] ** 2 + VV[m] ** 2)
        j = int(np.argmin(d2))
        if d2[j] > 6.0 ** 2: return None                                    # 中心線から 6 mm 以内に造影の塊が無い
        comp = lab == lab[tuple(ii[j])]
        area = comp.sum() * h * h
        cx, cy = UU[comp].mean() + c0[0], VV[comp].mean() + c0[1]
        return np.array([cx, cy]), math.sqrt(area / math.pi), area

    def _edgeContour(self, k, path, mode, gl, go):
        """gl / go: AI ラベル由来の内腔 / 外周の輪郭（目安）。戻り値: 正確化した輪郭 (NPOLY, 2) か None"""
        from scipy.special import erfc
        self._ensureArrF()
        F = self.frames[path]; P, B, N = F["P"][k], F["B"][k], F["N"][k]
        ref = gl if gl is not None else go
        c0 = ref.mean(0) if ref is not None else np.zeros(2)
        rg = math.sqrt(_polyMetrics(ref)["area"] / math.pi) if ref is not None else 0.0
        bl = self._blobGuide(P, B, N, c0, float(min(max(2.5 * rg + 8.0, 14.0), 30.0)))
        if bl is not None:
            cb, rb, ab = bl
            small = rg < 6.0                                                   # 腸骨など細い所はラベルが細く・ずれやすい
            use = gl is None or (small and (ab > 1.6 * math.pi * rg * rg or np.linalg.norm(cb - c0) > max(1.5, 0.4 * rg)))
            if use and (gl is None or ab < 5.0 * math.pi * rg * rg + 60.0):     # ラベルより造影の塊を信じる（大きすぎる塊＝骨などは除く）
                t = np.linspace(-np.pi, np.pi, NPOLY, endpoint=False)
                gl = cb + rb * np.c_[np.cos(t), np.sin(t)]
                if go is None or _polyMetrics(go)["area"] < 1.1 * ab: go = cb + (rb + 1.0) * np.c_[np.cos(t), np.sin(t)]
        if gl is None: return None
        th = np.linspace(-np.pi, np.pi, self.NRAY, endpoint=False)
        c = gl.mean(0)
        rgl = self._polar(gl, c, th); rgo = self._polar(go, c, th) if go is not None else rgl * 1.15
        rmax = float(min(1.5 * max(rgo.max(), rgl.max()) + 6.0, 75.0))
        R = np.arange(0.0, rmax, self.RAY_DR)
        prof, d = self._rays(P, B, N, c, th, R)
        dr = self.RAY_DR
        center = prof[:, R < max(1.0, 0.35 * rgl.min())]
        Ilum = float(np.median(center)) if center.size else float(np.median(prof[:, :5]))
        calcT = Ilum + max(150.0, 0.35 * abs(Ilum))
        rl = rgl.copy(); okL = np.zeros(len(th), bool); sg = []; cj = []
        # 探す窓: R は昇順なので、(R >= lo) & (R <= hi) の番号 = searchsorted の [左, 右) と同じ（前は光線ごとに R 全体を比べていた。値は同じ）
        LO = np.searchsorted(R, 0.3 * rgl, "left"); HI = np.searchsorted(R, 1.35 * rgl + 3.0, "right")
        for j in range(len(th)):                                             # 内腔: 半値（内腔とすぐ外の組織の中間）を最初に下回る所
            a = int(LO[j])
            if HI[j] - a < 4: continue
            pj = prof[j, a:HI[j]]
            T0 = 0.5 * (Ilum + 60.0)
            cal = np.where(pj > calcT)[0]; bel = np.where(pj < T0)[0]; r = self._thinCalc(pj, Ilum, int(bel[0]) if len(bel) else len(pj), calcT)
            if r is not None: rl[j] = R[a] + r * dr; okL[j] = True; cj.append(j); continue
            if len(cal) and (not len(bel) or cal[0] < bel[0]):              # 先に石灰化に当たる → 立ち上がりの中点が内腔の縁
                ic = cal[0]; peak = pj[ic:ic + int(2.0 / dr)].max(); half = 0.5 * (Ilum + peak)
                rise = np.where(pj[:ic + 1] >= half)[0]
                if len(rise):
                    i = rise[0]
                    if i > 0: rl[j] = R[a + i - 1] + (half - pj[i - 1]) / max(pj[i] - pj[i - 1], 1e-6) * dr
                    else: rl[j] = R[a + i]
                    okL[j] = True
                continue
            if not len(bel): continue
            ri = R[a + bel[0]]
            outside = prof[j, np.searchsorted(R, ri + 1.0, "left"):np.searchsorted(R, ri + 2.5, "right")]
            Iout = float(min(max(_median1(outside), self.WALL_HU), 150.0)) if outside.size else 60.0   # 内腔のすぐ外は、いつも壁。外が脂肪・肺でも壁より低くしない（前は肺に接する所で内腔の径が 1.7 mm 大きく出た。版 31 で模型の CT で確かめた）
            if Ilum - Iout < 80.0: continue                                  # コントラストが足りない → 目安のまま
            T = 0.5 * (Ilum + Iout); b2 = np.where(pj < T)[0]
            if not len(b2): continue
            i = b2[0]
            if i > 0: rl[j] = R[a + i - 1] + (pj[i - 1] - T) / max(pj[i - 1] - pj[i], 1e-6) * dr   # 線形補間でサブピクセル
            else: rl[j] = R[a + i]
            okL[j] = True
            if i > 1 and i + 1 < len(pj): g = (pj[i - 2] - pj[i + 1]) / (3 * dr); sg.append((Ilum - Iout) / g / 2.5066 if g > 1.0 else 9.0)   # 縁のなだらかさ → CT のぼけ（標準偏差 mm）
        if okL.mean() < 0.4: return None if mode != "both" else None
        for j in cj:                                                         # 石灰化の端（薄くなって見分けられない向き）: となりの石灰化の向きより外へはみ出した分は、となりに合わせる（弧の長さで 2 mm まで）
            n = min(int(2.0 / max(rl[j] * 2 * np.pi / len(th), 0.1)) + 1, 15)
            for s in (-1, 1):
                for i in range(1, n + 1):
                    jj = (j + s * i) % len(th)
                    if jj in cj: break
                    if okL[jj] and rl[jj] > rl[j] + 0.5: rl[jj] = rl[j]
        rl = self._cleanRadii(np.where(okL, rl, rgl), rgl)
        lum = _resample(c + rl[:, None] * d); self.cache[("q", path, "lumen", int(k))] = float(okL.mean())
        if mode == "lumen": return lum
        ro = rgo.copy(); okO = np.zeros(len(th), bool); n1, n2 = int(1.2 / dr), int(2.6 / dr); raw = prof; sig = float(np.clip(_median1(np.array(sg)), 0.3, 1.2)) if sg else 0.6; prof, rb, Ib = self._unglow(prof, R, rl, Ilum, sig)
        for j in range(len(th)):
            lo, hi = rl[j] + 0.3, max(rgo[j], rl[j] + 1.0) + 2.5               # 目安（ラベル）から 2.5mm 以内だけ探す
            a = int(np.searchsorted(R, lo, "left")); b = int(np.searchsorted(R, hi, "right"))
            if b - a < 4: continue
            pj = prof[j, a:b]; cand = np.where((pj[:-1] >= 0.0) & (pj[1:] < 0.0))[0] + 1   # 壁から脂肪・肺（0 HU より下）へ落ちる所
            if pj[0] < 0.0: cand = np.concatenate(([0], cand))
            if len(cand): cand = cand[[bool(raw[j, a + int(x):a + int(x) + n2 + 1].min() < -20.0) for x in cand]]   # 本当に脂肪・肺の値まで下がる所だけ（金属・石灰化のにじみを引いた後の、見かけのマイナスは除く）
            if not len(cand): continue                                       # 外が筋肉・食道・静脈など（壁と差が無い）→ CT では決められない
            i = int(cand[np.argmin(np.abs(R[a + cand] - rgo[j]))]); q = raw[j, a + i:a + i + n2 + 1]; mn = float(q.min()); md = float(_median1(q[n1:])) if len(q) > n1 else mn
            Iout = md if md < mn + 30.0 else mn                              # すぐ外（1.2〜2.6 mm）の値。薄い脂肪の層なら、その底
            if Iout > -20.0: continue
            if rb[j] > rl[j]:                                                 # 石灰化のある向き: 石灰化の外に壁が残っていなければ、石灰化の外側の縁が外周（残っていれば、下の ふつうの決め方）
                h = 0.5 * (Ib[j] + Iout); b2 = np.where(raw[j, a:b + n2] >= h)[0]; r2 = R[a + int(b2[-1])] + 0.5 * dr if len(b2) else 0.0
                if r2 and r2 < hi and R[a + i] - r2 < 1.5:                    # （AI の輪郭に近い縁が、石灰化のすぐ外にある時だけ。金属の横の暗い筋を脂肪と見ない）
                    w = slice(np.searchsorted(R, r2 + 0.3, "left"), np.searchsorted(R, r2 + 2.0, "right")); res = raw[j, w] - (Ib[j] - Iout) * 0.5 * erfc((R[w] - r2) / (1.41421356 * sig))
                    if len(res) and float(res.max()) < 0.5 * (self.WALL_HU + Iout) + 10.0: ro[j] = r2; okO[j] = True; continue
            T = 0.5 * (self.WALL_HU + Iout); m = a + i                       # 外周の縁 = 壁と外の中間の値になる所（前は変化がいちばん急な所に引かれて、薄い壁では内腔の縁を拾い、外周の径が 1.2〜1.6 mm 小さく出た）
            while m < len(R) - 1 and prof[j, m] > T: m += 1
            while m > a + 1 and prof[j, m - 1] <= T: m -= 1
            p0, p1 = prof[j, m - 1], prof[j, m]; ro[j] = R[m - 1] + (min(max((p0 - T) / (p0 - p1), 0.0), 1.0) * dr if p0 > p1 else 0.0); okO[j] = True
        self.cache[("q", path, "outer", int(k))] = float(okO.mean()) if okO.mean() >= 0.4 else 0.0
        if okO.mean() < 0.4: out = _resample(c + np.maximum(rgo, rl + 0.5)[:, None] * d) if go is not None else None
        else:
            off = float(np.clip(np.median((ro - rgo)[okO]), -2.0, 2.0))      # CT で縁が見えた向きで分かった、AI の輪郭のかたより。見えない向き（筋肉などに接する所）の AI の輪郭も、その分だけ直す
            ro = self._cleanRadii(np.where(okO, ro, rgo + off), rgo)
            out = _resample(c + np.maximum(ro, rl + 0.3)[:, None] * d)
        return (lum, out) if mode == "both" else out

    def _thinCalc(self, pj, Ilum, e, calcT):
        """内腔の縁のすぐ外の、薄い石灰化を見分ける → 内腔の縁（pj の番号・小数）。無ければ None。
        1 mm ほどの石灰化は、ぼけて内腔より少し明るいだけに見え（350 HU の内腔で 450〜500 HU）、間の薄い壁もうもれる。前は内腔の続きと見て、石灰化の外側までを内腔に数えていた（径で 3.5 mm 大きい。版 31 で模型の CT で確かめた）。
        e: 内腔が終わる所（壁の値まで下がる最初の番号）。見るのは、e のすぐ手前（1.5 mm 以内）にある、幅 4 mm までの、内腔より明るい帯だけ（内腔の中のむら・隣の腔を石灰化と見ない）"""
        dr = self.RAY_DR; H = max(80.0, 0.25 * abs(Ilum)); q = pj[:e]
        if e < 6 or float(q.max()) <= Ilum + H: return None
        hot = np.where(q > Ilum + H)[0]; i1 = int(hot[-1])
        if (e - 1 - i1) * dr > 1.5: return None
        cold = np.where(q[:i1] <= Ilum + 0.5 * H)[0]; i0 = int(cold[-1]) + 1 if len(cold) else 0; pk = float(q[i0:i1 + 1].max())
        if i0 == 0 or ((i1 - i0) * dr > 4.0 and pk <= calcT): return None
        b = max(0, i0 - int(3.0 / dr)); im = b + int(np.argmin(q[b:i0 + 1])); mn = float(q[im])
        if mn < Ilum - 60.0:                                                 # 石灰化との間に、壁のくぼみが見える → くぼみへ下りる坂の中間
            T = 0.5 * (Ilum + mn); up = np.where(q[:im] >= T)[0]
            if not len(up): return None
            i = int(up[-1]) + 1; return i - 1 + float((q[i - 1] - T) / max(q[i - 1] - q[i], 1e-6))
        T = 0.5 * (Ilum + pk); i = i0
        while i < i1 and q[i] < T: i += 1
        return i - 1 + float((T - q[i - 1]) / max(q[i] - q[i - 1], 1e-6)) if q[i] > q[i - 1] else float(i)

    def _unglow(self, prof, R, rl, Ilum, sig):
        """外周の縁を決める前に、明るい物（造影された内腔・壁の石灰化）の にじみ を引く。薄い壁では、にじみが壁の外まで届き、外周の径が 0.5〜1 mm（石灰化では 1.5 mm ほど）大きく出る。
        sig = CT のぼけ（標準偏差 mm。内腔の縁のなだらかさから）。光線ごとに、いちばん外の明るい物の縁から先の裾（誤差関数）を引いて、壁 → 外 の段だけにする"""
        from scipy.special import erfc
        rb = rl.copy(); Ib = np.full(len(rl), float(Ilum)); a = np.searchsorted(R, rl + 0.3, "left"); n = int(5.0 / self.RAY_DR)
        for j in range(len(rl)):                                             # 石灰化: 内腔の縁から 5 mm までに、いったん下がってから（または内腔より明るく）盛り上がる所
            q = prof[j, a[j]:a[j] + n]
            if len(q) < 4: continue
            i = int(np.argmax(q)); pk = float(q[i])
            if pk < 130.0 or not (pk > Ilum + 50.0 or (i > 0 and pk > float(q[:i].min()) + 40.0)): continue
            h = 0.5 * (pk + self.WALL_HU); b = np.where(q[i:] < h)[0]
            if len(b): rb[j] = R[a[j] + i + int(b[0])]; Ib[j] = pk
        return prof - (Ib - self.WALL_HU)[:, None] * 0.5 * erfc((R[None, :] - rb[:, None]) / (1.41421356 * sig)), rb, Ib

    def _metK(self, k, mode=None, path=None):
        xy = self._section(k, mode, path)
        m = _polyMetrics(xy) if xy is not None else None
        if m is not None:
            m["xy"] = xy; m["edited"] = (path or self.path, mode or self.mode, int(k)) in self.override
        return m

    def _k(self, s=None, path=None):
        F = self.frames[path or self.path]
        return int(min(max(round((self.curS if s is None else s) / STEP), 0), len(F["P"]) - 1))

    def outerAt(self, ks, path=None):
        """断面の番号 ks の外周の (面積, Deq, Dmax, Dmin)。画面が内腔の表示でも、見ていない側の経路でも、いつも外周（2 mm ごとの断面で）。取れない所は nan"""
        path = path or self.path; K = len(self.frames[path]["P"]); ks = np.clip(4 * np.round(np.asarray(ks) / 4.0).astype(int), 0, K - 1); got = {}
        if path == self.path and self.mode == "outer" and self.prof is not None and len(self.prof) == K: return self.prof[ks]
        for k in np.unique(ks): m = self._metK(int(k), "outer", path); got[int(k)] = [np.nan] * 4 if m is None else [m["area"], m["deq"], m["dmax"], m["dmin"]]
        return np.array([got[int(k)] for k in ks])

    def metricsAt(self, s=None, path=None):
        if not self.frames or self.path is None: return None
        path = path or self.path
        if path not in self.frames: return None
        m = self._metK(self._k(s, path), None, path)
        if m is None: return None
        return dict(area=m["area"], deq=m["deq"], dmax=m["dmax"], dmin=m["dmin"], edited=m["edited"])

    def rel(self, s):
        return float(s) - (self.baseS if self.baseS is not None else 0.0)

    MEAS_VER = 2                                                              # 径の測り方の版（2: 版 31 から。外周・内腔の縁の決め方を直した）。値が変わる直しをしたら 1 つ上げる。CSV と症例の記録に残す

    def _profile(self, reuse=None):
        K = len(self.s); ks = np.arange(0, K, 4)
        res = np.full((K, 4), np.nan)
        g = self.__dict__.pop("_profGiven", None)                              # 症例の記録から戻す時: 保存した時の径をそのまま使う（中心線を一部直した後は、測り直すと補間の位置が変わって 0.01 mm ほどずれる）
        if g is not None and g[:2] == (self.path, self.mode) and g[2].shape == res.shape: self._profileShow(g[2]); return
        if reuse is not None:                                          # 局所の修正: 変わっていない所は前の値をそのまま使う
            old, a, b, shift = reuse
            res[:a] = old[:a]; res[b + 1:] = old[b + 1 - shift:]
            ks = np.arange(a - a % 4, b + 1, 4)
        n = _nThreads(); pool = None
        if n > 1 and len(ks) > 8:                                       # CT の係数を読む所（_mapF）だけ同時に。プールはここ（メインのスレッド）で作る
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(n); self._mapPool = pool; self._mapPoolN = n
        try:
            for k in ks:
                m = self._metK(int(k))
                if m: res[k] = (m["area"], m["deq"], m["dmax"], m["dmin"])
        finally:
            if pool is not None: self._mapPool = None; pool.shutdown()
        for i in range(4):                                             # 2 mm ごとの値を 0.5 mm に補間（グラフ用）
            ok = ~np.isnan(res[:, i])
            if ok.sum() > 1: res[:, i] = np.interp(self.s, self.s[ok], res[ok, i])
        self._profileShow(res)

    def _profileShow(self, res):
        """径の推移（K × 面積・Deq・Dmax・Dmin）を覚えて、グラフに出す"""
        self.prof = res
        tbl = slicer.mrmlScene.GetFirstNodeByName("SA 径の推移") or slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTableNode", "SA 径の推移")
        from vtk.util.numpy_support import numpy_to_vtk
        vt = vtk.vtkTable()                                                    # 列を消してから足すとグラフが一瞬「列なし」になり警告が出るので、表ごと差し替える
        for name, data in (("s", self.s), ("Max", res[:, 2]), ("Min", res[:, 3]), ("Deq", res[:, 1])):
            a = numpy_to_vtk(np.ascontiguousarray(np.nan_to_num(data[::4], nan=0.0), dtype=np.float32), deep=True); a.SetName(name)
            vt.AddColumn(a)
        tbl.SetAndObserveTable(vt)
        chart = slicer.mrmlScene.GetFirstNodeByName("SA 径グラフ") or slicer.mrmlScene.AddNewNodeByClass("vtkMRMLPlotChartNode", "SA 径グラフ")
        if chart.GetNumberOfPlotSeriesNodes() == 0:
            for n in list(slicer.util.getNodesByClass("vtkMRMLPlotSeriesNode")):
                if n.GetAttribute("SA"): slicer.mrmlScene.RemoveNode(n)
            for col, rgb in (("Max", (0.85, 0.25, 0.2)), ("Min", (0.2, 0.45, 0.85)), ("Deq", (0.45, 0.45, 0.45))):
                ps = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLPlotSeriesNode", col); ps.SetAttribute("SA", col)
                ps.SetAndObserveTableNodeID(tbl.GetID()); ps.SetXColumnName("s"); ps.SetYColumnName(col)
                ps.SetPlotType(ps.PlotTypeScatter); ps.SetMarkerStyle(ps.MarkerStyleNone); ps.SetLineStyle(ps.LineStyleSolid); ps.SetColor(*rgb); ps.SetLineWidth(2)
                chart.AddAndObservePlotSeriesNodeID(ps.GetID())
            chart.SetXAxisTitle("Distance from origin (mm)"); chart.SetYAxisTitle("Diameter (mm)")
        chart.SetLegendVisibility(False); chart.SetXAxisRangeAuto(False); chart.SetXAxisRange(0.0, max(self.length, 1.0)); chart.SetYAxisRangeAuto(True)
        chart.SetTitle(f"{PATH_EN.get(self.path, '')}  {'outer' if self.mode == 'outer' else 'lumen'}   red=Max  blue=Min  gray=Deq")
        tbl.Modified(); self.chart = chart

    def setMode(self, mode):
        self.mode = mode
        if self.prof is not None: self._profile(); self._showContour()

    def undoContour(self):
        self.override.pop((self.path, self.mode, self._k()), None)
        self._refreshK(self._k())

    def _refreshK(self, k):
        m = self._metK(k)
        if m and self.prof is not None: self.prof[k] = (m["area"], m["deq"], m["dmax"], m["dmin"])
        self._showContour()

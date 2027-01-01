# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 大動脈の壁・血栓・剥離の膜・ステントの範囲と、その切り口・長軸の断面（版 28）
CardiacViewLogic の一部（AortaMixin）。
前の「大動脈」は、造影された血液の面（中の詰まった 1 枚の面）と人工物だけだった。ステントの凹凸が血液の面に混ざって全体を覆い、切っても中（血栓・膜・ステントの内側）が
見えなかった → 心臓と同じように「壁・内膜・切り口の塗り」で作る。
壁の厚みは CT では測れない（1〜2 mm）ので、内腔・血栓の外側に決まった厚みで付けた見せかけ。厚みの計測には使えない"""
from .common import *
from . import common          # 色合いで置き換わる名前は common.名前 で今の値を読む


def _erodeMM(m, r, sp):
    """m の縁から r mm より内側"""
    return m & ~_withinMM(~m, r, sp)


def _closeMM(m, r, sp):
    """半径 r mm の球でふさぐ（配列の縁で欠けないように余白を付ける）"""
    p = [int(math.ceil(r / s)) + 2 for s in sp]; q = np.pad(m, [(k, k) for k in p])
    q = _erodeMM(_withinMM(q, r, sp), r, sp)
    return q[tuple(slice(k, -k) for k in p)] | m


def _keepBig(m, minVox, touch=None, frac=0.0, core=None):
    """minVox 以上のかたまりだけ残す（touch があれば、frac より多くがその中にあるものだけ。core があれば、それを含むものだけ）"""
    from scipy import ndimage
    lab, n = ndimage.label(m, structure=np.ones((3, 3, 3)))
    if n == 0: return m
    c = np.bincount(lab.ravel(), minlength=n + 1); keep = c >= minVox; keep[0] = False
    if touch is not None: keep &= np.bincount(lab[touch & m], minlength=n + 1) > frac * c
    if core is not None: keep &= np.bincount(lab[core & m], minlength=n + 1) > 0
    return keep[lab]


def _aroundLumen(metal, lum, sp, info=None):
    """内腔を囲んでいる金属だけを残す（ステント・人工弁の輪）。大動脈の外に並ぶクリップ・プラグなどは外す
    （実際の術前の CT で、大動脈のすぐ外の金属がステントと数えられていた）。近い金属どうしを 1 組にして、その凸包の中に内腔が 1 mL 以上・3 割以上あるものを「囲んでいる」とする"""
    from scipy import ndimage
    from scipy.spatial import ConvexHull
    out = np.zeros_like(metal); m = metal & _withinMM(lum, 3.0, sp)
    if not m.any(): return out
    lab, n = ndimage.label(_withinMM(m, 6.0, sp), structure=np.ones((3, 3, 3))); lab = np.where(m, lab, 0); ml = float(np.prod(sp)) / 1000.0
    for i, bx in enumerate(ndimage.find_objects(lab, max_label=n), 1):
        if bx is None: continue
        g = lab[bx] == i; q = np.argwhere(g) * sp
        if len(q) < 8 or min(np.ptp(q, axis=0)) <= 0: continue
        try: h = ConvexHull(q)
        except Exception: continue                                                     # 1 つの面に並んでいて、囲めない
        r = np.argwhere(lum[bx]); st = max(1, len(r) // 20000); r = r[::st] * sp; ins = np.ones(len(r), bool)
        for e in np.unique(np.round(h.equations, 6), axis=0): ins &= r[:, 0] * e[0] + r[:, 1] * e[1] + r[:, 2] * e[2] + e[3] <= 1e-6
        v = float(ins.sum() * st * ml); f = v / max(1e-6, h.volume / 1000.0)
        if info is not None: info.append((round(h.volume / 1000.0, 1), round(v, 1), round(f, 2), int(len(q))))
        if v >= 1.0 and f >= 0.3: out[bx] |= g
    return out


SMOOTH_MM = 1.8         # AI の大動脈のラベル（3 mm の格子）をならす幅


def aortaParts(arr, lab, other, metal, sp, bloodLo, bloodMed, wallHU=45.0, lv=None):
    """大動脈の中を分ける（画面・Slicer なしの計算。配列はどれも同じ格子で、大動脈のまわりだけに切り出したもの）。
    arr: CT 値 / lab: AI の大動脈（枝を含む）/ other: 心腔・静脈・肺動脈など（無ければ None）/ metal: 金属（無ければ None）/ sp: (z, y, x) mm / lv: 左室（大動脈弁の弁尖を膜としないため。無ければ None）
    戻り値 dict: lumen 内腔（造影された血液。真腔・偽腔の区別はしない）/ thr 血栓・瘤の中（造影されない厚み）/ flap 内腔を仕切る薄い膜 / wall 壁（膜を含む）/ stent 内腔を囲む金属（ステント・人工弁）から 7 mm 以内 / thrHU 内腔のしきい値"""
    from scipy import ndimage
    sp = np.asarray(sp, float); h = float(sp.min()); vox = float(np.prod(sp)); W = max(1.6, 2.0 * h); tMax = 1200.0
    lab = np.asarray(lab, bool); arr = np.asarray(arr)
    L = _gauss(lab.astype(np.float32), SMOOTH_MM / sp) > 0.5                                # AI のラベルは 3 mm の格子でカクカク → ならす
    L |= _keepBig(lab & ~_withinMM(L, 1.5, sp), 1) if (lab & ~L).any() else False      # ならすと消える細い枝は残す
    near = _withinMM(L, 2.5, sp)
    if other is not None: near &= ~(np.asarray(other, bool) & ~L)                       # 隣の心腔・静脈へはみ出さない
    b = float(bloodMed) if bloodMed else 0.0; contrast = b - wallHU >= 80.0
    if metal is None: metal = np.zeros(lab.shape, bool)
    if not contrast:                                                                   # 造影が無い・薄い CT: 内腔と血栓は分けられない → 壁だけ
        lum = _erodeMM(L, W, sp); T = None; thr = np.zeros_like(L); flap = np.zeros_like(L)
    else:
        T = float(max(bloodLo, 0.5 * (b + wallHU)))                                    # 内腔の縁 = 血液と壁の真ん中の CT 値
        hi = min(tMax, max(650.0, b + 250.0))
        dense = near & (metal | (arr >= hi)); dn = _withinMM(dense & metal, 1.2, sp) | _withinMM(dense, 0.8, sp)   # 金属・石灰化と、そのにじみ
        lum = (arr >= T) & near & ~dn
        # 金属・石灰化のにじみで欠けた所は、まわりの内腔のなめらかな続きで埋める（ステントの凹凸を内腔の形に入れない）。膜（フラップ）は金属から離れているので埋まらない
        if dn.any():
            d2 = _withinMM(dense, 2.6, sp)
            lum &= ~d2 | _withinMM(_erodeMM(lum, 1.5, sp), 1.5, sp)                      # にじみの明るい縁（薄い殻）は内腔に数えない（壁が外へくぼんで見える）
            lum |= _closeMM(lum, 4.0, sp) & d2 & near
            lum = _gauss(lum.astype(np.float32), np.where(np.ones(3, bool), 0.8, 0) / sp) > 0.5 if metal.any() else lum
        else: d2 = dn
        lum = _keepBig(lum, 100.0 / vox, touch=L, frac=0.5)                               # 半分より多くが AI の大動脈の中にあるかたまりだけ（すぐ隣の背骨の骨を入れない）
        # 膜: 明るい内腔の中の、まわりより暗い薄いシート（厚み 3 mm まで）。部分容積で T を下回らない薄い膜も拾う
        k = [max(3, 2 * int(round(2.2 / s)) + 1) for s in sp]; a = _gauss(np.clip(arr, -100, hi).astype(np.float32), 0.5 / sp)
        a[_withinMM((arr >= T) & ~lum & ~dn, 1.2, sp) & ~lum] = wallHU                 # 背骨・隣の心腔の明るさは使わない（それと内腔に挟まれた壁が、膜に見えてしまう）
        def par(fn, src):
            out = np.empty_like(src); pad = k[0]
            def job(ab):
                c, d = max(0, ab[0] - pad), min(src.shape[0], ab[1] + pad); out[ab[0]:ab[1]] = fn(src[c:d], size=k)[ab[0] - c:ab[1] - c]
            _parMap(job, _slabs(0, src.shape[0], pad)); return out
        cl = par(ndimage.minimum_filter, par(ndimage.maximum_filter, a))               # = grey_closing
        body = _erodeMM(_closeMM(lum, 2.0, sp), 1.6, sp)                              # 内腔の縁（壁との境）は膜にしない
        flap = (cl - a > 0.28 * (b - wallHU)) & (cl >= T) & body & ~d2
        flap = _keepBig(_closeMM(flap, 1.0, sp) & body & ~d2, 300.0 / vox)                 # 枝の根元の小さな壁は膜としない（壁としては残る）
        if lv is not None and lv.any() and flap.any(): flap = _keepBig(flap, 1, touch=~_withinMM(lv, 15.0, sp))   # 左室から 15 mm 以内だけの膜は大動脈弁の弁尖（公開の CT 8 例中 3 例で出た。どれも 11 mm 以内）
        lum &= ~flap
        # 血栓・瘤の中: AI の大動脈の中で、造影されない厚みのある所（壁の分 W を残す。薄い残りは壁とみなす）。空気・脂肪は入れない
        soft = _gauss(np.clip(arr, -300, 300).astype(np.float32), 0.8 / sp) > -10.0
        inner = _erodeMM(L & (soft | lum | dn), W, sp) & ~lum & ~flap & ~(metal & dn)
        core = _erodeMM(inner, 1.4, sp); thr = _withinMM(core, 1.4 + 0.5 * h, sp) & inner
        # AI の大動脈は実際より 1〜2 mm 大きいことがある（正常でも内腔の外に薄い残りができる）→ 厚みが 4 mm 以上の芯を持つかたまりだけを血栓とする
        thr = _keepBig(thr, 400.0 / vox, core=_keepBig(_erodeMM(inner, 2.0, sp), 60.0 / vox))
        gap = _closeMM(lum | thr | flap, 1.5, sp) & ~(lum | thr | flap); lum |= gap & d2; flap |= gap & _withinMM(flap, 1.2, sp)
    solid = lum | thr | flap
    outer = _withinMM(solid, W, sp)
    wall = outer & ~(lum | thr)                                                        # 膜は壁と同じ層（切り口が続いて見える）
    ring = _aroundLumen(metal, lum, sp) if metal.any() else metal
    stent = _withinMM(ring, 7.0, sp) if ring.any() else np.zeros_like(L)
    return dict(lumen=lum, thr=thr, flap=flap, wall=wall, stent=stent, thrHU=T, wallMM=W)


class AortaMixin:
    AORTA_LAYERS = ("大動脈壁", "大動脈血栓")                                            # 層の名前（シーンでは「CV 大動脈壁」「CV 大動脈血栓」）
    AORTA_OTHER = ("heart", "atrial appendage", "vena cava", "brachiocephalic vein", "subclavian vein", "jugular vein", "pulmonary vein", "portal vein", "azygos", "iliac vena", "vertebrae", "sacrum", "rib", "sternum", "clavicula")

    def buildAorta(self, status=lambda m: None):
        """大動脈の壁（外側・内膜・膜・ステントの範囲を塗り分け）と血栓の面を作る。戻り値: 作れたか"""
        t0 = time.time(); work = self.workVolume; segNode = self._findSegmentation(); self.aortaStats = {}
        for k in self.AORTA_LAYERS:
            old = slicer.mrmlScene.GetFirstNodeByName(f"CV {k}")
            if old: slicer.mrmlScene.RemoveNode(old)
            self.layerModels.pop(k, None); self.visible.pop(k, None)
        if work is None or work.GetImageData() is None or segNode is None: return False
        full = slicer.util.arrayFromVolume(work); sp = np.array(work.GetSpacing(), float)[::-1]
        lab = self._segmentMaskArray(segNode, work, common.VESSEL_GROUPS[0][1])
        if lab is None or lab.sum() * float(np.prod(sp)) < 3000.0: return False           # 大動脈がほとんど写っていない
        bb = _bbox3(lab, int(math.ceil(9.0 / sp.min()))); lab = lab[bb]; arr = full[bb]
        other = self._segmentMaskArray(segNode, work, self.AORTA_OTHER); other = None if other is None else other[bb]
        hc = self._findChambers(); lv = None
        if hc is not None:
            lv = self._segmentMaskArray(hc, work, ("left ventricle",)); lv = None if lv is None else lv[bb]
            m = self._segmentMaskArray(hc, work, ("ventricle", "atrium", "myocardium", "pulmonary artery"))
            if m is not None: other = m[bb] if other is None else (other | m[bb])
        metal = self._metalInWork(work, bb, lab.shape)
        c = self._cal(); core = _erodeMM(lab, 3.0, sp)
        if metal is not None: core &= ~_withinMM(metal, 3.0, sp)
        v = arr[core] if core.sum() > 200 else arr[lab]; v = v[(v >= c["blood_lo"]) & (v < 1200)]
        med = float(np.median(v)) if len(v) > 200 and len(v) > 0.05 * max(1, int(core.sum())) else None
        p = aortaParts(arr, lab, other, metal, sp, c["blood_lo"], med, lv=lv); del other, core, lv
        for k in ("lumen", "thr", "flap", "wall", "stent"): p[k] = np.pad(p[k], 1)       # 撮影範囲の端で切れた所も閉じた面にする（開いていると切り口が塗れない）
        i0 = (bb[2].start - 1, bb[1].start - 1, bb[0].start - 1); box = self._boxVol(work, *i0)
        col = common.PALETTES.get(common.CUR_PALETTE, common.PALETTES["リアル"])
        m = self._surfaceFromBinary(np.ascontiguousarray(p["wall"]).astype(np.uint8), box, "大動脈壁", col["aorta"], 1)
        if m.GetPolyData() is None or m.GetPolyData().GetNumberOfPoints() == 0: slicer.mrmlScene.RemoveNode(m); return False
        self.layerModels["大動脈壁"] = m; self.visible["大動脈壁"] = False; m.GetDisplayNode().SetVisibility(False)
        self._classifyAorta(m, p, box)
        self._styleAorta()
        if p["thr"].any():
            t = self._surfaceFromBinary(np.ascontiguousarray(p["thr"]).astype(np.uint8), box, "大動脈血栓", common.THROMBUS_COLOR, 1)
            t.GetDisplayNode().SetVisibility(False); self.layerModels["大動脈血栓"] = t; self.visible["大動脈血栓"] = False
            self._classifyAorta(t, p, box, thr=True); self._styleAorta()
        ml = float(np.prod(sp)) / 1000.0
        self.aortaStats = dict(lumen_ml=round(float(p["lumen"].sum() * ml), 1), thr_ml=round(float(p["thr"].sum() * ml), 1), flap_ml=round(float(p["flap"].sum() * ml), 2),
                               stent=bool(p["stent"].any()), thrHU=None if p["thrHU"] is None else round(p["thrHU"]), wall_mm=round(p["wallMM"], 1), s=round(time.time() - t0, 1))
        print("大動脈:", self.aortaStats)
        return True

    def _metalInWork(self, work, bb, shape):
        """人工物の面（元の CT の細かい画素で作ったもの）の点を、作業用の画像の切り出しの中のマスクにする。保存した症例でも同じに使える。無ければ None"""
        from vtk.util.numpy_support import vtk_to_numpy
        n = self.layerModels.get("人工物"); pd = n.GetPolyData() if n is not None else None
        if pd is None or pd.GetNumberOfPoints() == 0: return None
        P = vtk_to_numpy(pd.GetPoints().GetData()).astype(float); M = vtk.vtkMatrix4x4(); work.GetRASToIJKMatrix(M)
        A = np.array([[M.GetElement(r, c) for c in range(4)] for r in range(4)])
        q = np.rint((np.c_[P, np.ones(len(P))] @ A.T)[:, 2::-1]).astype(int) - np.array([b.start for b in bb])
        q = q[np.all((q >= 0) & (q < np.array(shape)), axis=1)]
        if len(q) == 0: return None
        out = np.zeros(shape, bool); out[q[:, 0], q[:, 1], q[:, 2]] = True
        return out

    def _classifyAorta(self, node, p, box, thr=False):
        """壁の面の点ごとの種類: 0 外側 / 1 内膜 / 2 ステントの範囲の内側 / 3 膜。血栓の面（thr）: 4 血栓 / 2 ステントの範囲の内側。面に持たせる（AortaClass。症例と一緒に保存される）"""
        from vtk.util.numpy_support import vtk_to_numpy, numpy_to_vtk
        from scipy import sparse, ndimage
        pd = node.GetPolyData(); P = vtk_to_numpy(pd.GetPoints().GetData()).astype(float); N = vtk_to_numpy(pd.GetPointData().GetNormals()).astype(float)
        M = vtk.vtkMatrix4x4(); box.GetRASToIJKMatrix(M); A = np.array([[M.GetElement(r, c) for c in range(4)] for r in range(4)]); sh = np.array(p["wall"].shape)
        def look(mask, d):
            q = np.rint((np.c_[P + N * d, np.ones(len(P))] @ A.T)[:, 2::-1]).astype(int); ok = np.all((q >= 0) & (q < sh), axis=1)
            v = np.zeros(len(P), bool); v[ok] = mask[q[ok, 0], q[ok, 1], q[ok, 2]]; return v
        inside = p["lumen"] if thr else (p["lumen"] | p["thr"])
        cls = np.zeros(len(P), np.int8); cls[look(inside, 0.8) | look(inside, 1.6) | look(inside, 2.4)] = 1
        if p["stent"].any(): cls[(cls == 1) & look(p["stent"], 0.8)] = 2
        if thr: cls[cls != 2] = 4
        elif p["flap"].any(): cls[look(ndimage.binary_dilation(p["flap"], iterations=1), -0.6) & (cls > 0)] = 3
        tri = vtk_to_numpy(pd.GetPolys().GetConnectivityArray()).reshape(-1, 3); e = np.r_[tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]   # まだらを防ぐ: 面の近所で多数決
        G = sparse.coo_matrix((np.ones(2 * len(e), np.float32), (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])), shape=(len(P), len(P))).tocsr() + sparse.identity(len(P), dtype=np.float32, format="csr")
        F = np.stack([(cls == q).astype(np.float32) for q in range(5)], 1)
        for _ in range(6): F = G @ F; F /= F.sum(1, keepdims=True)
        a = numpy_to_vtk(np.argmax(F, axis=1).astype(np.uint8), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR); a.SetName("AortaClass"); pd.GetPointData().AddArray(a)

    def _styleAorta(self):
        """今の色合いで、壁の種類ごとの色（AortaRGB）を塗る。色合いを変えた時・症例を開いた時にも呼ぶ"""
        from vtk.util.numpy_support import vtk_to_numpy, numpy_to_vtk
        p = common.PALETTES.get(common.CUR_PALETTE, common.PALETTES["リアル"]); n = 0
        cols = np.array([p["aorta"], p["endo"], common.STENT_IN_COLOR, common.FLAP_COLOR, common.THROMBUS_COLOR], float)
        for k in self.AORTA_LAYERS:
            node = self.layerModels.get(k); pd = node.GetPolyData() if node is not None else None; a = pd.GetPointData().GetArray("AortaClass") if pd is not None else None
            if a is None or node.GetDisplayNode() is None: continue
            rgb = numpy_to_vtk(np.ascontiguousarray((cols[vtk_to_numpy(a).astype(int)] * 255).round().astype(np.uint8)), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR); rgb.SetName("AortaRGB")
            pd.GetPointData().RemoveArray("AortaRGB"); pd.GetPointData().AddArray(rgb); pd.Modified()
            d = node.GetDisplayNode(); d.SetActiveScalarName("AortaRGB"); d.SetScalarRangeFlag(slicer.vtkMRMLDisplayNode.UseDirectMapping); d.SetScalarVisibility(True)
            d.SetSpecular(p["spec"] if k == "大動脈壁" else 0.08); d.SetPower(p["power"] if k == "大動脈壁" else 8); d.SetDiffuse(p["dif"])
            try: d.SetBackfaceColorHSVOffset(0.0, 0.0, 0.0)
            except Exception: pass
            n += 1
        return n > 0

    @staticmethod
    def _keepAortaClass(old, dec):
        """間引いた面（dec の出力）に、前の面のいちばん近い点の種類（AortaClass）を写す"""
        from vtk.util.numpy_support import vtk_to_numpy, numpy_to_vtk
        from scipy.spatial import cKDTree
        pd = vtk.vtkPolyData(); pd.DeepCopy(dec.GetOutput()); a = old.GetPointData().GetArray("AortaClass")
        if a is not None and pd.GetNumberOfPoints():
            i = cKDTree(vtk_to_numpy(old.GetPoints().GetData())).query(vtk_to_numpy(pd.GetPoints().GetData()))[1]
            b = numpy_to_vtk(vtk_to_numpy(a)[i].copy(), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR); b.SetName("AortaClass"); pd.GetPointData().AddArray(b)
        t = vtk.vtkTrivialProducer(); t.SetOutput(pd); return t

    # ---------------------------------------------------------------- 切り口
    def _aortaCaps(self):
        c = common.PALETTES.get(common.CUR_PALETTE, common.PALETTES["リアル"])
        return (("大動脈壁", "CV 大動脈壁断面", c.get("aoCut", (0.93, 0.80, 0.74)), 0.6), ("大動脈血栓", "CV 大動脈血栓断面", common.THROMBUS_CUT_COLOR, 0.5))

    def updateAortaCaps(self):
        """大動脈の壁・血栓の切り口を塗る（内腔は空けたまま）。切っていない時・その層を出していない時・VR と 4D の途中は消す"""
        for key, name, col, off in self._aortaCaps():
            m = self.layerModels.get(key); cap = slicer.mrmlScene.GetFirstNodeByName(name)
            show = m is not None and self._layerShown(key) and self.cutAxis is not None and self.cutPlane is not None and not getattr(self, "on4D", False) and not getattr(self, "vrOn", False)
            pd = self._capPolyData(m, off) if show else None
            if pd is None or pd.GetNumberOfPolys() == 0:
                if cap is not None and cap.GetDisplayNode() is not None: cap.GetDisplayNode().SetVisibility(False)
                continue
            if cap is None:
                cap = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLModelNode", name); cap.CreateDefaultDisplayNodes(); self._put(cap)
            cap.SetAndObservePolyData(pd); d = cap.GetDisplayNode()
            d.SetScalarVisibility(False); d.SetColor(*col); d.SetBackfaceCulling(False); d.SetAmbient(0.80); d.SetDiffuse(0.25); d.SetSpecular(0.0); d.SetOpacity(1.0)
            d.SetVisibility2D(False); d.SetVisibility(True)

    def _capPolyData(self, model, off):
        """今の切断面での model の切り口を三角形で塗った面（カメラ側へ off mm ずらす。法線はカメラ向き）"""
        from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy, numpy_to_vtkIdTypeArray
        o = [0, 0, 0]; n = [0, 0, 0]; self.cutPlane.GetCenter(o); self.cutPlane.GetNormal(n); n = np.array(n, float); n /= np.linalg.norm(n)
        plane = vtk.vtkPlane(); plane.SetOrigin(*o); plane.SetNormal(*n); geo = vtk.vtkPolyData(); geo.SetPoints(model.GetPolyData().GetPoints()); geo.SetPolys(model.GetPolyData().GetPolys())
        cut = vtk.vtkCutter(); cut.SetInputData(geo); cut.SetCutFunction(plane)
        st = vtk.vtkStripper(); st.SetInputConnection(cut.GetOutputPort()); st.JoinContiguousSegmentsOn(); st.SetMaximumLength(10 ** 7)
        tri = vtk.vtkContourTriangulator(); tri.SetInputConnection(st.GetOutputPort())
        tf = vtk.vtkTransform(); tf.Translate(*(n * off * (1.0 if self.cutSign > 0 else -1.0)))
        tp = vtk.vtkTransformPolyDataFilter(); tp.SetInputConnection(tri.GetOutputPort()); tp.SetTransform(tf); tp.Update()
        out = vtk.vtkPolyData(); out.DeepCopy(tp.GetOutput())
        if out.GetNumberOfPolys() == 0: return out
        vpn = np.array(self._camera().GetCamera().GetViewPlaneNormal(), float)
        P = vtk_to_numpy(out.GetPoints().GetData()).astype(float); t = vtk_to_numpy(out.GetPolys().GetConnectivityArray()).reshape(-1, 3).copy()   # 三角形の向きを見る側にそろえる（逆だと灰色に暗くなる）
        bad = np.cross(P[t[:, 1]] - P[t[:, 0]], P[t[:, 2]] - P[t[:, 0]]) @ vpn < 0; t[bad] = t[bad][:, [0, 2, 1]]
        ca = vtk.vtkCellArray(); ca.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(t) + 1, 3, dtype=np.int64), deep=True), numpy_to_vtkIdTypeArray(t.ravel().astype(np.int64), deep=True)); out.SetPolys(ca)
        na = numpy_to_vtk(np.tile(vpn, (out.GetNumberOfPoints(), 1)).astype(np.float32), deep=True); na.SetName("Normals"); out.GetPointData().SetNormals(na)
        return out

    # ---------------------------------------------------------------- 長軸の断面
    def aortaPlane(self):
        """大動脈の長軸がいちばん長く入る面: (中心, 法線)。法線は見る側（体の左前）。壁の内側の点に面を当てはめ、ステントの範囲と膜の点を重くする"""
        from vtk.util.numpy_support import vtk_to_numpy
        node = self.layerModels.get("大動脈壁"); pd = node.GetPolyData() if node is not None else None
        if pd is None or pd.GetNumberOfPoints() < 100: return None
        P = vtk_to_numpy(pd.GetPoints().GetData()).astype(float); a = pd.GetPointData().GetArray("AortaClass"); c = vtk_to_numpy(a).astype(int) if a is not None else np.ones(len(P), int)
        w = np.array([0.0, 1.0, 3.0, 3.0])[c]
        if w.sum() < 100: w = np.ones(len(P))
        k = max(1, len(P) // 60000); P, w = P[::k], w[::k]; cen = (P * w[:, None]).sum(0) / w.sum(); Q = P - cen
        n = np.linalg.eigh((Q * w[:, None]).T @ Q)[1][:, 0]
        if n @ np.array([-1.0, 0.6, 0.0]) < 0: n = -n
        return cen, n / np.linalg.norm(n)

    def aortaCut(self):
        """大動脈の長軸の面で切り、その面を正面から見る（心臓の四腔断面と同じ考え）。戻り値は切断位置（0..1）/ None"""
        r = self.aortaPlane()
        if r is None: return None
        cen, n = r; lo, hi = self._visibleBounds(); rad = float(np.linalg.norm(hi - lo) / 2); up = np.array([0, 0, 1.0]); up = up - n * (up @ n)
        if np.linalg.norm(up) < 0.2: up = np.array([0, 1.0, 0]) - n * n[1]
        cn = self._camera(); self.flying = False
        cn.SetFocalPoint(*cen); cn.SetPosition(*(cen + n * rad * 2.2)); cn.SetViewUp(*(up / np.linalg.norm(up)))
        cn.GetCamera().SetViewAngle(30)
        try: self._fitParallel(recenter=True)                                      # 大動脈は縦に長い → 真ん中へ寄せて全体を収める
        except Exception as e: print("fit:", e)
        cn.ResetClippingRange()
        cor = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) @ n
        frac = float(np.clip((cor.max() - cen @ n) / max(cor.max() - cor.min(), 1e-6), 0, 1)); self.cutSign = 1.0
        self.setCut("VIEW", frac); self._view().forceRender()
        return frac

# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: VR（ボリュームレンダリング）の表示: 造影・心内・外観・窓・切断との同期・動かす間だけ粗く（VR の元の画像は logic_vrbake.py）
CardiacViewLogic の一部（VRMixin）。元の CardiacView.py の中身をそのまま移したもの。"""
from .common import *
from . import common          # 色合いで置き換わる名前は common.名前 で今の値を読む


class VRMixin:
    # ---------------------------------------------------------------- VR（ボリュームレンダリング）: 心内構造を見る
    VR_MODES = {"blood": "造影（血液の鋳型）", "tissue": "心内構造（弁・乳頭筋・中隔・血管の壁）", "outer": "外観（心臓・血管の外側）"}
    # 不透明度の決め方（目盛り t は logic_vrbake の約束: 40 脂肪・100 心筋・200 血液・255 金属と石灰化）: 中心・幅・濃さ・濃さの単位（mm。小さいほど、もやが減って面がくっきり）
    VR_WIN = {"blood": (150.0, 40.0, 0.90, 0.5), "tissue": (112.0, 84.0, 0.85, 0.8), "outer": (80.0, 24.0, 0.92, 0.5)}

    def _installVRClip(self):
        """3D 画面を描く直前に、切断面（と自由切断面）を VR の GPU 切り取り面へ写す（アプリ全体で 1 つ）"""
        try:
            rw = self._view().renderWindow()
            reg = getattr(slicer, "_cvVRClip", None)
            if reg and reg[0] is rw: return
            if reg:
                try: reg[0].RemoveObserver(reg[1])
                except Exception: pass
            def cb(c=None, e=None):
                L = _cvCur()
                if L is not None:
                    try: L._clipSync()
                    except Exception as ex: print("clip sync:", ex)
            slicer._cvVRClip = (rw, rw.AddObserver(vtk.vtkCommand.StartEvent, cb))
        except Exception as e: print("vr clip install:", e)

    def _activePlanes(self):
        """いま効いている切断面: [(中心, 残す側の法線)]"""
        planes = []
        clip = self.clip if (self.clip is not None and slicer.mrmlScene.IsNodePresent(self.clip)) else None
        if clip is None: return planes, None
        for i in range(clip.GetNumberOfClippingNodes()):
            nd = slicer.mrmlScene.GetNodeByID(clip.GetNthClippingNodeID(i))
            if nd is None or not hasattr(nd, "GetNormal"): continue
            st = clip.GetClippingNodeState(nd)
            if st == clip.ClipOff: continue
            c = [0.0, 0.0, 0.0]; n = [0.0, 0.0, 1.0]
            try: nd.GetOriginWorld(c)
            except Exception: c = list(nd.GetCenter())
            try: nd.GetNormalWorld(n)
            except Exception: n = list(nd.GetNormal())
            sgn = -1.0 if st == clip.ClipNegativeSpace else 1.0           # ClipNegativeSpace = 法線側を取り除く（実測）→ 残すのは逆側
            planes.append((tuple(round(x, 3) for x in c), tuple(round(sgn * x, 5) for x in n)))
        return planes, clip

    def _noPlanes(self):
        e = getattr(self, "_emptyPlanes", None)                  # 空の入れ物（None を渡すと vtk の引数が曖昧でエラーになる）
        if e is None: e = self._emptyPlanes = vtk.vtkPlaneCollection()
        return e

    def _planeColl(self, attr, planes):
        coll = getattr(self, attr, None)
        if coll is None: coll = vtk.vtkPlaneCollection(); setattr(self, attr, coll)
        key = tuple(planes)
        if getattr(self, attr + "Key", None) != key or coll.GetNumberOfItems() != len(planes):
            coll.RemoveAllItems()
            for c, n in planes:
                pl = vtk.vtkPlane(); pl.SetOrigin(*c); pl.SetNormal(*n); coll.AddItem(pl)
            setattr(self, attr + "Key", key)
        return coll

    def _clipSync(self):
        """切断面 1 枚の時は、VR も面も GPU の「切り取り面」で切る（面を動かしても CPU で作り直さない＝なめらか）。
        2 枚以上（自由切断面を足した時）は Slicer 標準（交わった所だけ切る）に任せる。切り口の蓋を塗るレイヤーも Slicer 標準"""
        planes, clip = self._activePlanes()
        gpu = len(planes) == 1
        if getattr(self, "_vrShaderOn", None) is not None and getattr(self, "vrOn", False): self._vrClipUniform(planes[0] if gpu else (False if planes else None))
        # ---- VR
        dn = getattr(self, "vrDisplay", None)
        if dn is not None and getattr(self, "vrOn", False):
            m = self._vrMapper()
            if m is not None: self._vrSample(m)
            if gpu or not planes:
                if dn.GetClipping(): dn.SetClipping(False)
                if m is not None:
                    if planes:
                        coll = self._planeColl("_vrPlanes", planes)
                        if m.GetClippingPlanes() is not coll: m.SetClippingPlanes(coll)
                    elif m.GetClippingPlanes() is not None and m.GetClippingPlanes().GetNumberOfItems(): m.SetClippingPlanes(self._noPlanes())
            else:
                if m is not None and m.GetClippingPlanes() is not None and m.GetClippingPlanes().GetNumberOfItems(): m.SetClippingPlanes(self._noPlanes())
                if clip is not None and not dn.GetClipping():
                    dn.SetAndObserveClipNodeID(clip.GetID()); dn.SetClipping(True)
        # ---- 4D の VR（1 枚なら GPU で切る）
        d4 = getattr(self, "vr4D", None)
        if d4 is not None and getattr(self, "on4D", False):
            m4 = self._mapperOf(d4)
            if gpu or not planes:
                if d4.GetClipping(): d4.SetClipping(False)
                if m4 is not None:
                    want = self._planeColl("_vr4Planes", planes) if planes else self._noPlanes()
                    if m4.GetClippingPlanes() is not want: m4.SetClippingPlanes(want)
            elif clip is not None:
                if m4 is not None: m4.SetClippingPlanes(self._noPlanes())
                if not d4.GetClipping(): d4.SetAndObserveClipNodeID(clip.GetID()); d4.SetClipping(True)
        # ---- 面のレイヤー
        try: dm = self._view().displayableManagerByClassName("vtkMRMLModelDisplayableManager")
        except Exception: dm = None
        coll = self._planeColl("_mdPlanes", planes) if gpu else None
        for n in list(self.layerModels.values()):
            d = n.GetDisplayNode() if n else None
            if d is None: continue
            want = d.GetAttribute("CV.clipWant") == "1" and bool(planes)                  # パッチも他の面と同じに切る（切らないと浮いて見える）
            useGpu = want and gpu and d.GetAttribute("CV.cap") != "1"
            slicerClip = want and not useGpu
            if bool(d.GetClipping()) != slicerClip: d.SetClipping(slicerClip)
            a = dm.GetActorByID(d.GetID()) if dm is not None else None
            mp = a.GetMapper() if a is not None else None
            if mp is None: continue
            if useGpu:
                if mp.GetClippingPlanes() is not coll: mp.SetClippingPlanes(coll)
            elif mp.GetClippingPlanes() is not None and mp.GetClippingPlanes().GetNumberOfItems():
                mp.SetClippingPlanes(self._noPlanes())

    def _vrDefaults(self, mode): return self.VR_WIN.get(mode, self.VR_WIN["tissue"])[:2]

    def _vrHU(self, v):
        """目盛り → 左心系の CT 値（画面に出す W/L 用）"""
        from .logic_vrbake import tToHU
        return tToHU(float(v), *(getattr(self, "vrScale", None) or (80.0, -80.0, 350.0)))

    def _sliceDisp(self, nm):
        """断面 nm に出ている CT の表示ノード（ウィンドウを持つもの）"""
        try: d = slicer.mrmlScene.GetNodeByID(slicer.app.layoutManager().sliceWidget(nm).mrmlSliceCompositeNode().GetBackgroundVolumeID() or "").GetDisplayNode()
        except Exception: return None
        return d if hasattr(d, "SetWindowLevel") else None

    def _stdSliceWL(self):
        """断面のウィンドウを心臓用の値（脂肪〜造影血液が見える幅）に: 元の CT・4D の CT・断面に出ている CT"""
        D = {}
        for v in (getattr(self, "sourceVolume", None), getattr(self, "proxy4D", None) if getattr(self, "on4D", False) else None):
            try: d = v.GetDisplayNode(); D[d.GetID()] = d
            except Exception: pass
        for nm in ("Red", "Yellow", "Green"):
            d = self._sliceDisp(nm)
            if d is not None: D[d.GetID()] = d
        try: c = self._cal(); lo = float(c.get("fat", -80)) - 60; hi = float(c.get("blood", 350)) + 250; self._wlBase = (hi - lo, (hi + lo) / 2)
        except Exception: self._wlBase = None
        for d in D.values():
            d.SetAutoWindowLevel(self._wlBase is None)
            if self._wlBase is not None: d.SetWindowLevel(*self._wlBase)

    def windowChanged(self, view="3d"):
        """この画面のウィンドウを、最初の値から変えてあるか（「ウィンドウを戻す」を出すかどうか）。view: "3d" か断面の名前"""
        try:
            if view != "3d":
                b = getattr(self, "_wlBase", None); d = self._sliceDisp(view)
                return b is not None and d is not None and max(abs(d.GetWindow() - b[0]), abs(d.GetLevel() - b[1])) > 1.0
            if getattr(self, "on4D", False):
                w = (getattr(self, "win4DMap", None) or {}).get(getattr(self, "mode4D", "blood"))
                if w is None: return False
                lo, hi = self._base4D(getattr(self, "mode4D", "blood")); return max(abs(w[0] - (lo + hi) / 2), abs(w[1] - (hi - lo))) > 1.0
            w = getattr(self, "vrWin", None)
            if not getattr(self, "vrOn", False) or w is None: return False
            b = self._vrDefaults(getattr(self, "vrMode", "tissue")); return max(abs(w[0] - b[0]), abs(w[1] - b[1])) > 0.3
        except Exception: return False

    def resetWindow(self, view=None):
        """ウィンドウを最初の値に戻す。view: "3d" = 3D だけ（VR は部屋ごとの標準）、断面の名前 = 断面だけ、None = 全部"""
        if view in (None, "3d"):
            if getattr(self, "vrDisplay", None) is not None and (view is None or not getattr(self, "on4D", False)):
                self.vrWin = None; self.setVRWindow()
            if getattr(self, "on4D", False): self.win4DMap = {}; self._tf4D()
        if view != "3d": self._stdSliceWL()
        try: self._vrLabel()
        except Exception: pass
        self._view().scheduleRender()

    def setVRWindow(self, center=None, width=None):
        dn = getattr(self, "vrDisplay", None)
        if dn is None: return
        mode = getattr(self, "vrMode", "tissue")
        if self.vrWin is None: self.vrWin = self._vrDefaults(mode)
        c0, w0 = self.vrWin
        c0 = c0 if center is None else float(center); w0 = max(6.0, w0 if width is None else float(width))
        self.vrWin = (c0, w0)
        vp = dn.GetVolumePropertyNode().GetVolumeProperty()
        a, b = c0 - w0 / 2, c0 + w0 / 2; e = max(3.0, 0.15 * w0)
        op, unit = self.VR_WIN.get(mode, self.VR_WIN["tissue"])[2:]
        if mode != "tissue": pts = [(0, 0), (max(1, a), 0), (min(252, b), op), (255, 1.0)]
        else: b = min(b, 232.0 - e); pts = [(0, 0), (max(1, a - e), 0), (a + e, op), (b - e, op), (b + e, 0), (238, 0), (248, 0.95), (255, 1.0)]   # 血液は透明、壁・心筋と、金属・石灰化（255）だけ
        xs = []                                                   # x が重なると点が減るので、必ず少しずつ増やす
        for x, y in pts: xs.append(max(float(x), xs[-1] + 0.01) if xs else float(x))
        pts = [(x, y) for x, (_, y) in zip(xs, pts)]
        otf = vp.GetScalarOpacity()
        if getattr(self, "_vrOtfProp", None) is vp and getattr(self, "_vrOtfMode", None) == mode and otf is not None and otf.GetSize() == len(pts):
            # ドラッグ中は今ある関数の点だけ動かす（作り直すと描画のしくみごと作り直しになり 3 倍重い）
            for _ in range(3):                                          # 点は並べ替えられるので、狙いどおりになるまで（大きく動かした時も）2〜3 回で揃う
                for i, (x, y) in enumerate(pts): otf.SetNodeValue(i, [x, y, 0.5, 0.0])
                cur = []
                for i in range(otf.GetSize()):
                    v_ = [0.0] * 4; otf.GetNodeValue(i, v_); cur.append((v_[0], v_[1]))
                if all(abs(a_[0] - b_[0]) < 1e-3 and abs(a_[1] - b_[1]) < 1e-3 for a_, b_ in zip(cur, pts)): break
        else:
            vp.IndependentComponentsOff()
            otf = vtk.vtkPiecewiseFunction()
            for x, y in pts: otf.AddPoint(x, y)
            vp.SetScalarOpacity(otf)
            vp.ShadeOn(); vp.SetInterpolationTypeToLinear()
            sh = self._shade(); vp.SetAmbient(sh["vamb"]); vp.SetDiffuse(sh["vdif"]); vp.SetSpecular(sh["vspec"]); vp.SetSpecularPower(30)   # 陰影の設定どおり
            vp.SetScalarOpacityUnitDistance(unit)
            self._vrOtfProp, self._vrOtfMode = vp, mode
        self._vrLabel()

    def _vrLabel(self):
        if getattr(self, "on4D", False): return                               # 4D の時は 4D のウィンドウを出している
        try:
            v = self._view(); ca = v.cornerAnnotation()
            if getattr(self, "vrOn", False) and self.vrWin is not None:
                c0, w0 = self.vrWin
                lo, hi = self._vrHU(c0 - w0 / 2), self._vrHU(c0 + w0 / 2)
                self._setUR(f"<b>VR</b>　W {hi - lo:.0f} / L {(lo + hi) / 2:.0f}\n<span style='color:#9aa3ad'>{lo:.0f} – {hi:.0f} HU</span>")
            else: self._setUR("")
            ca.GetTextProperty().SetColor(1, 0.9, 0.5); v.scheduleRender()
        except Exception: pass

    VR_KEEP = ("パッチ",)                                                  # VR の中でも面で出すもの（VR は CT 値で透けるので、薄い布が見えなくなる）

    def _layerShown(self, k):
        """層 k の面を今の画面に出すか。self.visible（層のチェック）と VR・4D の状態から決める（面をどこで作り直しても同じ決まりで出す）。
        4D の途中は動かない面（STATIC_4D）だけ。VR の途中は VR_KEEP と、VR の途中で先生がチェックを入れた層（_vrExtra）だけ（VR が面に隠れないように）"""
        if not self.visible.get(k, False): return False
        if getattr(self, "on4D", False): return k in self.STATIC_4D
        if getattr(self, "vrOn", False): return k in self.VR_KEEP or k in (getattr(self, "_vrExtra", None) or ())
        return True

    def _applyLayerVis(self):
        """面の出し方を「今の層の選び方」（self.visible）と VR の状態に合わせる（_layerShown）。
        前は VR を消した時に「VR を出した時の控え」に戻していたので、VR の途中で層のチェックを変えると、画面とチェックが食い違った"""
        vr = bool(getattr(self, "vrOn", False))
        for k, n in self.layerModels.items():
            if n and n.GetDisplayNode(): n.GetDisplayNode().SetVisibility(self._layerShown(k))
        self._laterShow()                                                    # まだ作っていない骨・軟部組織を出すことになったら、ここで作る
        if vr:
            for nm in CAP_NODES:
                cap = slicer.mrmlScene.GetFirstNodeByName(nm)
                if cap and cap.GetDisplayNode(): cap.GetDisplayNode().SetVisibility(False)
        else: self.updateMyoCap()

    def showVR(self, on, mode=None):
        if mode is not None and mode in self.VR_MODES and mode != getattr(self, "vrMode", None):
            st0 = self._vrStyle(); self.vrMode = mode; self.vrWin = None
            if self._vrStyle() != st0: self.vrDisplay = None                      # 色・影の決め方が違う表示 → 作り直す（1 秒ほど）
            elif getattr(self, "vrDisplay", None) is not None: self.setVRWindow()
        first = on and getattr(self, "vrDisplay", None) is None
        if first:                                                             # 初めての VR で Slicer がカメラを戻してしまうので、今の向き・大きさを保つ
            c = self._camera(); st = (c.GetPosition(), c.GetFocalPoint(), c.GetViewUp(), c.GetParallelScale())
            reused = False
            try: reused = self._reuseVR()
            except Exception as e: print("VR reuse:", e)
            if not reused: self.setupVR()
            gen0 = getattr(self, "_camGen", 0)
            def _back(c=c, st=st, gen0=gen0):
                if getattr(self, "_camGen", 0) != gen0: return                # その間に向きを変えた（パッチの正面など）ならそのまま
                try: c.SetPosition(*st[0]); c.SetFocalPoint(*st[1]); c.SetViewUp(*st[2]); c.SetParallelScale(st[3]); c.ResetClippingRange()
                except Exception: pass
            _back(); qt.QTimer.singleShot(0, _back); qt.QTimer.singleShot(150, _back)
        if not (on and getattr(self, "vrOn", False)): self._vrExtra = set()   # VR を消す時・新しく出す時は「VR の途中で出した層」を忘れる（VR の色の切り替えでは覚えたまま）
        self.vrOn = bool(on)
        d4 = bool(getattr(self, "on4D", False))                              # 4D の途中は、動く VR が画面を持つ。ここでは「VR を出したいか」だけ覚えて、4D を終えた時（show4D）に合わせる
        if getattr(self, "vrDisplay", None) is not None: self.vrDisplay.SetVisibility(self.vrOn and not d4)
        if not d4: self._applyLayerVis()
        try:
            ren = self._view().renderWindow().GetRenderers().GetFirstRenderer(); vs = ren.GetVolumes(); vs.InitTraversal()
            for _ in range(vs.GetNumberOfItems()): vs.GetNextVolume().GetMapper().SetUseJittering(d4)     # 4D の VR は、OFF だと木目状の細かい線が出る。ふつうの VR は、ON だと切り口のふちに点々が出る
        except Exception: pass
        try: self._applyVRShade()
        except Exception as e: print("VR shade:", e)
        if on and not d4: self._vrShaderCheck()
        if on and not d4 and (first or getattr(self, "vrStillQ", None) is None):
            try: self._tuneVR()
            except Exception as e: print("tuneVR:", e)
        self._refrac(); self.installMouse(); self._installPerfMon(); self._vrLabel(); self._view().forceRender()

    def _mapperOf(self, dn):
        """その VR 表示の GPU マッパー（4D 表示中は、見えている VR が 4D のもの）"""
        try:
            dm = self._view().displayableManagerByClassName("vtkMRMLVolumeRenderingDisplayableManager")
            a = dm.GetVolumeActor(dn) if hasattr(dm, "GetVolumeActor") else None
            if a is not None and a.GetMapper() is not None: return a.GetMapper()
        except Exception: pass
        try:
            ren = self._view().renderWindow().GetRenderers().GetFirstRenderer(); vs = ren.GetVolumes(); vs.InitTraversal()
            dims = tuple(self.proxy4D.GetImageData().GetDimensions()) if getattr(self, "proxy4D", None) is not None else None
            for _ in range(vs.GetNumberOfItems()):
                v = vs.GetNextVolume(); m = v.GetMapper()
                if m is None or not v.GetVisibility(): continue
                try:
                    inp = m.GetInput()
                    if dims is not None and inp is not None and tuple(inp.GetDimensions()) != dims: continue
                except Exception: pass
                return m
        except Exception: pass
        return None

    def _vrMapper(self):
        try:
            ren = self._view().renderWindow().GetRenderers().GetFirstRenderer(); vs = ren.GetVolumes(); vs.InitTraversal()
            for _ in range(vs.GetNumberOfItems()):
                m = vs.GetNextVolume().GetMapper()
                if m is not None and m.IsA("vtkGPUVolumeRayCastMapper"): return m
        except Exception: pass
        return None

    def _vrFast(self, fast=True):
        """VR は動かしている間だけ「描く点を粗く」（解像度だけ下げる）、止まったら細かく。
        自動画質（Adaptive）は動かす時と止まった時で光の通り方が変わって、離した瞬間に暗く見えるので使わない"""
        if not getattr(self, "vrOn", False) or not self._mine() or (not fast and getattr(self, "_mv", None) is not None): return     # 動いている途中（余韻・視点の移動）は、止まった時の画質にしない
        self._vrPick(); vn = self._viewNode(); still = max(1, int(getattr(self, "vrStillQ", None) or 1))
        q = 1 if fast else still
        if vn.GetVolumeRenderingQuality() != q: vn.SetVolumeRenderingQuality(q)
        m = self._vrMapper()
        if m is not None:
            isd = float(getattr(self, "vrFastISD", 1.5) or 1.5) if fast else float(getattr(self, "_vrStillISD", None) or 1.0)
            self._vrMoving = bool(fast)
            if getattr(self, "_vrCineOn", False): self._vrAA(not fast)
            if m.GetAutoAdjustSampleDistances(): m.AutoAdjustSampleDistancesOff()
            if abs(m.GetImageSampleDistance() - isd) > 1e-3: m.SetImageSampleDistance(isd)

    def _vrAA(self, on):
        """強い GPU: 止まっている時は、1 画素に 4 本までの光の線（ふちをなめらかに。本数は _tuneCine が決める）"""
        sp = getattr(self, "_vrShaderOn", None); v = (id(sp), float(getattr(self, "_vrRays", 4)) if on else 0.0)
        if sp is not None and getattr(self, "_vrAAV", None) != v: sp.GetFragmentCustomUniforms().SetUniformf("cvAA", v[1]); self._vrAAV = v

    def _vrSample(self, m):
        """光の影つきの描き方（強い GPU）の時の、光の線の刻み。Slicer の「最高」は 1 画素に 10〜20 点で、細かい格子では無駄が多い（1 コマ 25 ms → 3 ms。絵は同じ）→ 1 画素に 4 点"""
        if not getattr(self, "_vrCineOn", False): return
        n = getattr(self, "vrNode", None); d = float(np.clip((0.5 if getattr(self, "_vrMoving", False) else 0.25) * min(n.GetSpacing()), 0.05, 0.3)) if n is not None else 0.15
        if m.GetLockSampleDistanceToInputSpacing(): m.SetLockSampleDistanceToInputSpacing(False)
        if m.GetAutoAdjustSampleDistances(): m.AutoAdjustSampleDistancesOff()
        if abs(m.GetSampleDistance() - d) > 1e-4: m.SetSampleDistance(d)

    def _vrSettle(self):
        if not getattr(self, "vrOn", False): return
        t = getattr(self, "_vrTimer", None)
        if t is None:
            t = self._vrTimer = qt.QTimer(); t.setSingleShot(True); t.setInterval(300)
            t.connect("timeout()", lambda: (self._vrFast(False), self._view().scheduleRender()))
        t.start()

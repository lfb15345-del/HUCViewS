# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: なめらかな動き（視点の移動・回した余韻・カーソルへ向かう拡大・押した所へ寄る）、没入（遠近のある 3D）、中に入る（血管・心臓の中を進む）
CardiacViewLogic の一部（ImmerseMixin）。全画面と下の操作の帯は ui_immerse.py、道すじの計算は vr_path.py"""
from .common import *
from . import vr_path as VP
import time as _time


def _motionTick():
    """動きの 1 コマ（アプリ全体で 1 つのタイマー。今の画面のロジックへ届ける。ロジックはつかまない）"""
    L = _cvCur()
    if L is None or not hasattr(L, "_mvTick") or getattr(L, "_mv", None) is None: slicer._cvMotion.stop(); return
    L._mvTick()


def _motionTimer():
    t = getattr(slicer, "_cvMotion", None)
    if t is None or getattr(slicer, "_cvMotionFn", None) is not _motionTick:
        if t is not None: t.stop()
        t = slicer._cvMotion = qt.QTimer(); t.setInterval(8); t.connect("timeout()", _motionTick); slicer._cvMotionFn = _motionTick
    return t


class ImmerseMixin:
    SMOOTH_KEY = "CardiacView/smooth"
    IM_FOV, IN_FOV = 38.0, 82.0                                                            # 没入の視野角（遠近がはっきり出て、形はゆがみすぎない）・中に入った時の視野角（内視鏡くらい）
    ROUTES = [("ao", "大動脈 → 左室", ("ao", "lv")), ("left", "左房 → 左室", ("la", "lv")), ("right", "大静脈 → 右心 → 肺動脈", ("vc", "ra", "rv", "pa"))]

    # ---------------------------------------------------------------- 動きの土台
    def _smoothOn(self):
        v = getattr(self, "_smooth", None)
        if v is None:
            try: v = str(qt.QSettings().value(self.SMOOTH_KEY, "1")) not in ("0", "False", "false")
            except Exception: v = True
            self._smooth = v
        return v

    def setSmooth(self, on):
        """なめらかな動き（視点の移動・回した余韻・ホイールの拡大）を使うか。PC ごとに覚える"""
        self._smooth = bool(on); self._mvStop()
        try: qt.QSettings().setValue(self.SMOOTH_KEY, "1" if on else "0")
        except Exception: pass

    def _mvStart(self, step, end=None, **k):
        """step(始めてからの秒, 前のコマからの秒) → 続けるか。end: 終わった時（止められた時も）"""
        self._mvStop(settle=False); t = _time.perf_counter()
        vt = getattr(self, "_vrTimer", None)
        if vt is not None: vt.stop()                                                     # 動いている途中で、止まった時の（重い）画質に戻さない
        self._mv = dict(step=step, end=end, t0=t, t=t, **k); self._vrFast(True); _motionTimer().start(); return self._mv

    def _mvStop(self, settle=True):
        mv = getattr(self, "_mv", None); self._mv = None
        if mv is None: return
        if getattr(slicer, "_cvMotion", None) is not None: slicer._cvMotion.stop()
        if mv["end"] is not None:
            try: mv["end"]()
            except Exception: import traceback; traceback.print_exc()
        if settle: self._vrSettle()

    def _mvTick(self):
        mv = self._mv; t = _time.perf_counter(); dt = min(t - mv["t"], 0.1); mv["t"] = t
        try: go = bool(mv["step"](t - mv["t0"], dt))
        except Exception: import traceback; traceback.print_exc(); go = False
        self._view().forceRender()
        if self._mv is mv and not go: self._mvStop()

    def _camGet(self):
        c = self._camera(); q = c.GetCamera(); return dict(p=np.array(c.GetPosition()), f=np.array(c.GetFocalPoint()), u=np.array(c.GetViewUp()), s=float(q.GetParallelScale()), a=float(q.GetViewAngle()))

    def _camSet(self, S):
        c = self._camera(); w = c.StartModify()
        try:
            c.SetPosition(*S["p"]); c.SetFocalPoint(*S["f"]); c.SetViewUp(*S["u"]); q = c.GetCamera()
            if abs(q.GetParallelScale() - S["s"]) > 1e-9: c.SetParallelScale(S["s"])
            if abs(q.GetViewAngle() - S["a"]) > 1e-9: q.SetViewAngle(S["a"])
        finally: c.EndModify(w)
        self._ren0().ResetCameraClippingRange()

    def _ren0(self): return self._view().renderWindow().GetRenderers().GetFirstRenderer()

    def _persp(self): return not self._camera().GetCamera().GetParallelProjection()

    def _glide(self, fn, ms=450):
        """fn が動かしたカメラへ、今の位置からなめらかに移る（fn の途中の絵は出さない）"""
        v = self._view()
        if not self._smoothOn() or not v.visible or getattr(self, "_mv", None) is not None and self._mv.get("fly"): return fn()
        self._mvStop(settle=False); a = self._camGet(); on = v.renderEnabled; v.renderEnabled = False
        try: r = fn(); b = self._camGet()
        finally: v.renderEnabled = on
        self._tween(a, b, ms); return r

    def _tween(self, a, b, ms=450, then=None):
        self._camSet(a)
        def step(t, dt):
            k = min(1.0, 1000.0 * t / ms); self._camSet(b if k >= 1.0 else VP.between(a, b, k * k * (3.0 - 2.0 * k))); return k < 1.0
        def end(): self._camSet(b); self._hist = []; then and then()
        self._mvStart(step, end)

    # ---------------------------------------------------------------- 画面の点 → 体の中の点
    def _unproject(self, x, y, z):
        r = self._ren0(); r.SetDisplayPoint(float(x), float(y), float(z)); r.DisplayToWorld(); q = r.GetWorldPoint(); return np.array(q[:3]) / (q[3] or 1.0)

    def _focalPlanePoint(self, x, y):
        """カーソルの下の、見ている点と同じ深さの点"""
        S = self._camGet(); a, b = self._unproject(x, y, 0.0), self._unproject(x, y, 1.0); n = S["f"] - S["p"]; n = n / (float(np.linalg.norm(n)) or 1.0); d = float((b - a) @ n); return a + (b - a) * (float((S["f"] - a) @ n) / d) if abs(d) > 1e-9 else S["f"]

    def _pickVR(self, x, y):
        """VR に見えている面の、カーソルの下の点（RAS）。何も無い所・VR でない時は None。GPU に聞かず、画像の上を 1 本たどる（1 ms ほど）"""
        node = getattr(self, "vrNode", None); dn = getattr(self, "vrDisplay", None)
        if node is None or dn is None or not getattr(self, "vrOn", False) or getattr(self, "on4D", False) or node.GetImageData() is None: return None
        from vtk.util.numpy_support import vtk_to_numpy
        img = node.GetImageData(); nx, ny, nz = img.GetDimensions(); V = vtk_to_numpy(img.GetPointData().GetScalars()).reshape(nz, ny, nx, 4); M = vtk.vtkMatrix4x4(); node.GetRASToIJKMatrix(M); T = np.array([[M.GetElement(r, c) for c in range(4)] for r in range(4)])
        a, b = self._unproject(x, y, 0.0), self._unproject(x, y, 1.0); ln = float(np.linalg.norm(b - a)); mm = 0.5 * float(min(node.GetSpacing()))
        p, q = T[:3, :3] @ a + T[:3, 3], T[:3, :3] @ b + T[:3, 3]; d = q - p; t0, t1 = 0.0, 1.0
        for i, n in enumerate((nx, ny, nz)):                                             # 画像の箱に入る所だけ
            if abs(d[i]) < 1e-9:
                if not 0 <= p[i] <= n - 1: return None
                continue
            u, v = sorted(((0.0 - p[i]) / d[i], (n - 1.0 - p[i]) / d[i])); t0, t1 = max(t0, u), min(t1, v)
        if t1 <= t0: return None
        t = np.arange(t0, t1, mm / max(ln, 1e-6)); I = np.rint(p + t[:, None] * d).astype(int); I = np.clip(I, 0, (nx - 1, ny - 1, nz - 1)); s = V[I[:, 2], I[:, 1], I[:, 0], 3]; W = a + t[:, None] * (b - a); keep = np.ones(len(t), bool)
        for c, n in self._activePlanes()[0]: keep &= (W - np.array(c)) @ np.array(n) > 0.0
        vp = dn.GetVolumePropertyNode().GetVolumeProperty(); op = vp.GetScalarOpacity(); lut = np.array([op.GetValue(i) for i in range(256)]); o = np.where(keep, np.clip(lut[s], 0.0, 0.999), 0.0); acc = np.cumsum(-np.log(1.0 - o)) * (mm / max(float(vp.GetScalarOpacityUnitDistance()), 1e-3)); k = np.nonzero(acc > 0.7)[0]
        return W[k[0]] if len(k) else None

    # ---------------------------------------------------------------- 回す・寄る
    def _pivot(self):
        """拡大している時は、画面の真ん中に見えている面を回転の中心にする（絵は変わらない。前は、遠くの心臓の真ん中を中心に回って、見ている所が画面の外へ逃げた）"""
        need = getattr(self, "_fitNeed", None)
        if need is None or getattr(self, "_fly", None) is not None: return
        S = self._camGet(); D = float(np.linalg.norm(S["p"] - S["f"])); ps = self._persp(); half = D * math.tan(math.radians(S["a"] / 2.0)) if ps else S["s"]
        if half > 0.6 * need: return
        W, H = self._view().renderWindow().GetSize(); P = self._pickVR(W / 2.0, H / 2.0)
        if P is None: return
        n = (S["f"] - S["p"]) / (D or 1.0); z = float((P - S["p"]) @ n); f = S["p"] + n * z
        if ps:
            if z > 5.0: self._camSet(dict(S, f=f))
        else: self._camSet(dict(S, f=f, p=f - n * D))

    def _histAdd(self):
        """左ドラッグの途中のカメラの向き（離した時の速さを測る）"""
        H = self.__dict__.setdefault("_hist", []); S = self._camGet(); H.append((_time.perf_counter(), VP.frame(S["p"], S["f"], S["u"]), S["f"])); del H[:-14]

    def _fling(self):
        """回しながら離した時: 同じ向きに、少しずつ遅くなりながら回り続ける（次に押せば止まる）。ゆっくり離した時・切る面が画面に合わせて動く時は、ぴたりと止まる"""
        H, self._hist = getattr(self, "_hist", []), []
        if not self._smoothOn() or len(H) < 3 or self.cutAxis == "VIEW" or getattr(self, "_fly", None) is not None: return False
        now = _time.perf_counter(); S = self._camGet(); F = VP.frame(S["p"], S["f"], S["u"]); g = float(np.median(np.diff([q[0] for q in H[-6:]])))      # g: 1 コマの間隔。重い画面（1 コマ 55 ms から）では、決まった時間だけを見ると、いつも「止めてから離した」になって余韻が出なかった
        old = [q for q in H if now - q[0] < min(max(0.11, 3.5 * g), 0.5)]
        if len(old) < 2 or now - old[-1][0] > min(max(0.05, 1.8 * g), 0.18) or float(np.linalg.norm(old[0][2] - S["f"])) > 0.5: return False
        ax, an = VP.turn(old[0][1], F); w = an / max(now - old[0][0], 1e-3)
        if w < math.radians(70.0): return False
        w = min(w, math.radians(420.0)); tau = 0.42
        def step(t, dt): k = w * math.exp(-t / tau); self._spin(ax, k * dt); return k > math.radians(5.0)
        self._mvStart(step, self._onViewInteractionEnd); return True

    def _spin(self, axis, ang):
        S = self._camGet(); R = VP.rot(axis, ang); self._camSet(dict(S, p=S["f"] + R @ (S["p"] - S["f"]), u=R @ S["u"]))

    def orbit(self, on=True, deg=16.0):
        """ゆっくり回し続ける（説明・カンファレンス用）。押せば止まる"""
        mv = getattr(self, "_mv", None)
        if not on or (mv is not None and mv.get("orbit")): self._mvStop(); return False
        up = self._camGet()["u"]; ax = np.array((0.0, 0.0, 1.0)) if abs(up[2]) > 0.5 else up; self._mvStart(lambda t, dt: self._spin(ax, math.radians(deg) * min(1.0, t / 0.6) * dt) or True, self._onViewInteractionEnd, orbit=True); return True

    def _zoomBy(self, P, k):
        """P（体の中の点）を画面の同じ所に保ったまま k 倍に"""
        S = self._camGet()
        if self._persp():
            d = float(np.linalg.norm(S["p"] - P)); k = min(k, d / 8.0) if k > 1.0 else max(k, d / 4000.0)
            if d < 8.0 and k >= 1.0: return
            self._camSet(dict(S, p=P + (S["p"] - P) / k, f=P + (S["f"] - P) / k))
        else: k = float(np.clip(k, S["s"] / 1500.0, S["s"] / 2.0)); f = P + (S["f"] - P) / k; self._camSet(dict(S, s=S["s"] / k, f=f, p=S["p"] + f - S["f"]))

    def _wheelZoom(self, xy, d):
        """ホイール = カーソルの下へ向かって、なめらかに拡大・縮小"""
        mv = getattr(self, "_mv", None); z = mv.get("zoom") if mv is not None else None
        if z is None or abs(z["xy"][0] - xy[0]) + abs(z["xy"][1] - xy[1]) > 16:
            P = self._pickVR(*xy) if self._persp() else None; z = dict(left=0.0, xy=tuple(xy), P=self._focalPlanePoint(*xy) if P is None else P)
            def step(t, dt): e = z["left"] * (1.0 - math.exp(-dt / 0.055)); z["left"] -= e; self._zoomBy(z["P"], math.exp(e)); return abs(z["left"]) > 0.003
            self._mvStart(step, zoom=z)
        z["left"] = float(np.clip(z["left"] + 0.17 * d, -1.5, 1.5)); return True

    def focusAt(self, x, y):
        """ダブルクリック: 見えている面の上 = そこを画面の真ん中へ寄せて、回転の中心にする。何も無い所 = 全体に戻す"""
        P = self._pickVR(x, y)
        if P is None: self._glide(lambda: self._fitParallel(recenter=True)); return None
        S = self._camGet(); v = S["p"] - S["f"]; D = float(np.linalg.norm(v)); k = 0.6
        b = dict(S, f=P, p=P + v * (max(k * D, 25.0) / D)) if self._persp() else dict(S, f=P, p=P + v, s=max(k * S["s"], 8.0))
        if self._smoothOn(): self._tween(S, b, 420)
        else: self._camSet(b); self._view().scheduleRender()
        return P

    # ---------------------------------------------------------------- 没入（遠近のある 3D・奥行きのある背景）
    def immerse(self, on):
        """3D を遠近のある見え方にする / 元に戻す（画面の枠を隠すのは ui_immerse.py）"""
        on = bool(on)
        if on == (getattr(self, "_im", None) is not None): return
        vn = self._viewNode(); self._mvStop(settle=False); S = self._camGet()
        if on:
            self._im = dict(scale=bool(getattr(self, "scaleOn", True)), a=S["a"], ssao=bool(self._ren0().GetUseSSAO())); half = S["s"] if not self._persp() else float(np.linalg.norm(S["p"] - S["f"])) * math.tan(math.radians(S["a"] / 2.0)); self.setScale(False)
            n = S["p"] - S["f"]; n = n / (float(np.linalg.norm(n)) or 1.0); self._camSet(dict(S, p=S["f"] + n * (half / math.tan(math.radians(self.IM_FOV / 2.0))), a=self.IM_FOV))
            if self._bg() != 2: vn.SetBackgroundColor(0.012, 0.013, 0.018); vn.SetBackgroundColor2(0.085, 0.095, 0.115)      # 上が少し明るい（白い背景を選んでいる時はそのまま）
            if getattr(self, "vrOn", False): self._ren0().SetUseSSAO(False)               # 面のくぼみの影（SSAO）は VR では使わない。入れたままだと背景が 1 色になる
        else:
            self.leaveInside(back=False); q, self._im = self._im, None; S = self._camGet(); half = float(np.linalg.norm(S["p"] - S["f"])) * math.tan(math.radians(S["a"] / 2.0)); self.setScale(q["scale"]); S = self._camGet()
            n = S["p"] - S["f"]; n = n / (float(np.linalg.norm(n)) or 1.0); d = half / math.tan(math.radians(q["a"] / 2.0)); self._camSet(dict(S, s=half, a=q["a"], p=S["f"] + n * d)); self.setBackground(self._bg(), remember=False); self._ren0().SetUseSSAO(q["ssao"])
        self._vrSettle(); self._view().scheduleRender()

    # ---------------------------------------------------------------- 中に入る
    def insideRoutes(self):
        """この症例で通れる道 [(鍵, 名前)]"""
        s = getattr(self, "_vrSrc", None)
        if s is None: return []
        return [(k, n) for k, n, q in self.ROUTES if sum(x in s.key and x in s.present for x in q) >= (1 if k == "ao" else 2)]

    def _insidePath(self, key):
        """道すじ（RAS）。同じ材料の間は 1 回だけ計算"""
        s = self._vrSrc; C = s.__dict__.setdefault("_paths", {})
        if key not in C:
            q = [s.key[x] for x in next(r[2] for r in self.ROUTES if r[0] == key) if x in s.key and x in s.present]; r = VP.route(s.lab, s.C, s.h, q, {s.key[k]: v for k, v in s.level.items() if k in s.key}, s.myo)
            if r is not None:
                M = self._vrMatrix(self.sourceVolume, s.origin, (s.h,) * 3); A = np.array([[M.GetElement(i, j) for j in range(4)] for i in range(3)]); r["mm"] = r["P"]; I = r["P"][:, ::-1] / s.h; r["P"] = I @ A[:, :3].T + A[:, 3]; nm = {i: n for i, k, _ in s.organs for kk, n, *_ in self.VR_ORGANS if kk == k}; r["name"] = [nm[q[i]] for i in r["stage"]]
            C[key] = r
        return C[key]

    def enterInside(self, key, status=lambda m: None):
        """血管・心臓の中へ。血液を透明にして、手もとの灯りで壁を照らし、道の始まりへ飛ぶ。できたら True"""
        if getattr(self, "on4D", False) or getattr(self, "_vrSrc", None) is None: return False
        status("中を通る道を探しています…"); self.leaveInside(back=False); ins = getattr(self, "inset", None); cam = self._camGet(); keep = dict(cam=cam, mode=getattr(self, "vrMode", None), cut=self.cutAxis, frac=getattr(self, "cutFrac", 0.5), fit=getattr(self, "vrFit", "heart"), vis=dict(getattr(self, "vrVis", None) or {}))
        self.vrVis = {**self._vrVisible(), **{x: True for x in next(q[2] for q in self.ROUTES if q[0] == key)}}; self.vrFit = "all" if key != "left" else keep["fit"]
        try: self._vrPrepare(status, bool(self._vrVisible().get("bone", False))); r = self._insidePath(key)      # 道の全部が入っている材料で探す
        except Exception as e: print("道:", e); r = None
        if r is None:
            self.vrFit = keep["fit"]; self.vrVis = keep["vis"] or None
            try: self._vrPrepare(lambda m: None, bool(self._vrVisible().get("bone", False)))
            except Exception as e: print("道:", e)
            status("この症例では、その道をつなげませんでした"); return False
        if self.cutAxis is not None: self.setCut(None, keep["frac"])
        self.vrMode = "tissue" if keep["mode"] != "tissue" else keep["mode"]
        if keep["mode"] != "tissue": self.vrWin = None
        if self.vrNode is None or self.vrNode.GetAttribute("CV.vrSig") != self._vrSig(): self._vrRefresh(status)
        else: self.setVRWindow()
        box = self._vrSrc.view; lo = np.array(box[0]) + 3.0; hi = np.array(box[0]) + (np.array(box[2]) - 1) * box[1] - 3.0; ok = np.nonzero(((r["mm"] >= lo) & (r["mm"] <= hi)).all(1))[0]      # 描いている範囲の中だけ
        if len(ok) < 15: self._insideKeep = keep; self.leaveInside(); status("道が、描いている範囲に入っていません"); return False
        a, b = int(ok[0]), int(ok[-1]) + 1; P = r["P"][a:b]; T, U = VP.frames(P, (0.0, 0.0, 1.0)); self._insideKeep = keep
        self._fly = dict(key=key, P=P, T=T, U=U, r=r["r"][a:b], name=r["name"][a:b], pos=0.0, want=0.0, yaw=0.0, pitch=0.0, auto=False); self.flying = True; self._vrLamp(True); self._applyVRShade()
        if ins is not None: self._inVis = bool(ins.ren.GetDraw()); ins.setVisible(True); ins.inside(True)
        self._tween(cam, self._flyCam(), 1100, self._flyLabel); status("中に入りました。ホイールで進む・戻る、ドラッグで見回す、Esc で外へ"); return True

    def _flyCam(self):
        """今の位置での、カメラ"""
        q = self._fly; n = len(q["P"]); x = float(np.clip(q["pos"], 0.0, n - 1.0)); i = int(min(x, n - 2)); w = x - i; g = lambda A: A[i] * (1.0 - w) + A[i + 1] * w; p, t, u = g(q["P"]), g(q["T"]), g(q["U"]); F = VP.frame(p - t, p, u)
        F = F @ VP.rot((0, 1, 0), q["yaw"]) @ VP.rot((1, 0, 0), q["pitch"]); return dict(self._camGet(), p=p, f=p - F[:, 2] * 20.0, u=F[:, 1], a=self.IN_FOV)

    def _flyLabel(self):
        q = getattr(self, "_fly", None)
        if q is None: self._setUL("4_fly", ""); return
        nm = q["name"][int(np.clip(round(q["pos"]), 0, len(q["name"]) - 1))]
        if q.get("lab") != nm: q["lab"] = nm; self._setUL("4_fly", f"<b>{nm}</b>の中")

    def _flyGo(self):
        mv = getattr(self, "_mv", None)
        if mv is not None and mv.get("fly"): return
        q = self._fly
        def step(t, dt):
            if q["auto"]:
                q["want"] += dt * float(np.clip(2.2 * q["r"][int(np.clip(round(q["pos"]), 0, len(q["r"]) - 1))], 8.0, 32.0))       # 広い所は速く、細い所はゆっくり
                if q["want"] >= len(q["P"]) - 1: q["auto"] = False
            q["want"] = float(np.clip(q["want"], 0.0, len(q["P"]) - 1.0)); q["pos"] += (q["want"] - q["pos"]) * (1.0 - math.exp(-dt / 0.14)); self._camSet(self._flyCam()); self._flyLabel(); return q["auto"] or abs(q["want"] - q["pos"]) > 0.05
        self._mvStart(step, fly=True)

    def flyBy(self, mm):
        """道にそって進む（+）・戻る（−）"""
        q = getattr(self, "_fly", None)
        if q is None: return
        q["auto"] = False; q["want"] = float(np.clip(q["want"] + mm, 0.0, len(q["P"]) - 1.0)); self._flyGo()

    def flyTo(self, frac):
        q = getattr(self, "_fly", None)
        if q is not None: q["auto"] = False; q["want"] = float(np.clip(frac, 0.0, 1.0)) * (len(q["P"]) - 1.0); self._flyGo()

    def flyAuto(self, on=None):
        """自動で進む / 止める"""
        q = getattr(self, "_fly", None)
        if q is None: return False
        q["auto"] = (not q["auto"]) if on is None else bool(on)
        if q["auto"] and q["pos"] > len(q["P"]) - 3: q["pos"] = q["want"] = 0.0           # 終わりまで来ていたら、始めから
        if q["auto"]: self._flyGo()
        else: q["want"] = q["pos"]
        return q["auto"]

    def flyLook(self, yaw, pitch):
        """見回す（ラジアン）"""
        q = self._fly; q["yaw"] = float((yaw + math.pi) % (2.0 * math.pi) - math.pi); q["pitch"] = float(np.clip(pitch, -1.5, 1.5)); mv = getattr(self, "_mv", None)
        if mv is None or not mv.get("fly"): self._camSet(self._flyCam()); self._view().scheduleRender()

    def leaveInside(self, back=True):
        """中から出て、入る前の見え方（表示・切る面・視点）に戻す"""
        k = getattr(self, "_insideKeep", None)
        if k is None: return
        self._mvStop(settle=False); cam = self._camGet(); self._fly = None; self._insideKeep = None; self.flying = False; self._flyLabel(); self._vrLamp(False)
        self.vrFit = k["fit"]; self.vrVis = k["vis"] or getattr(self, "vrVis", None)
        if self.vrMode != k["mode"]: self.vrMode = k["mode"]; self.vrWin = None
        if self.vrNode is not None and self.vrNode.GetAttribute("CV.vrSig") != self._vrSig(): self._vrRefresh()
        else: self.setVRWindow()
        self._applyVRShade(); ins = getattr(self, "inset", None)
        if ins is not None:
            ins.inside(False)
            if not getattr(self, "_inVis", True): ins.setVisible(False)
        self._camSet(k["cam"])
        if k["cut"] is not None: self.setCut(k["cut"], k["frac"]); self._syncCutUI()
        if back and self._smoothOn(): self._tween(cam, k["cam"], 900)
        else: self._vrSettle(); self._view().scheduleRender()

    # ---------------------------------------------------------------- 中にいる時のマウス・キー
    def _flyPress(self, it, b):
        q = self._fly; self._flyDrag = (b, it.GetEventPosition(), q["yaw"], q["pitch"], q["want"]); self._vrFast(True); mv = getattr(self, "_mv", None)
        if b == "L" and mv is not None and not mv.get("fly"): self._mvStop(settle=False)

    def _flyMove(self, it):
        d = getattr(self, "_flyDrag", None)
        if d is None: return
        b, (x0, y0), yaw, pitch, w = d; x, y = it.GetEventPosition(); H = max(200, self._view().renderWindow().GetSize()[1]); k = math.radians(self.IN_FOV) / H      # つかんだ所が、指についてくる
        if b == "L": self.flyLook(yaw + (x - x0) * k, pitch - (y - y0) * k)
        else: self._fly["auto"] = False; self._fly["want"] = float(np.clip(w + (y - y0) * 0.25, 0.0, len(self._fly["P"]) - 1.0)); self._flyGo()

    def _imKey(self, it):
        """没入の時のキー: スペース = 回す（中では自動で進む）、↑↓ = 進む・戻る（外では拡大・縮小）、←→ = 見回す（外では回す）"""
        if getattr(self, "_im", None) is None or not self._mine(): return
        k = it.GetKeySym() or ""; fly = getattr(self, "_fly", None)
        if k == "space": self.flyAuto() if fly is not None else self.orbit()
        elif k in ("Up", "Down"):
            s = 1 if k == "Up" else -1
            if fly is not None: self.flyBy(6.0 * s)
            else: W, H = self._view().renderWindow().GetSize(); self._wheelZoom((W // 2, H // 2), s)
        elif k in ("Left", "Right"):
            s = 1 if k == "Left" else -1
            if fly is not None: self.flyLook(fly["yaw"] + 0.12 * s, fly["pitch"])
            else: self._mvStop(settle=False); self._spin(self._camGet()["u"], -0.10 * s); self._vrFast(True); self._vrSettle(); self._view().scheduleRender()
        else: return
        self._mAbort(it)

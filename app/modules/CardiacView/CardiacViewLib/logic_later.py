# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 後から作る面（骨・軟部組織）（版 30）
CardiacViewLogic の一部（LaterMixin）。この 2 つは VR（ふだんの表示）では使わないのに、3D を作る時間の 3 割を占めていた。
3D を作る時は「どう作るか」だけを作業用の画像に書いておき（症例と一緒に保存される）、初めて「出す」時に作る。できる面は、前の版で作っていた物と同じ"""
from .common import *
from . import common          # 色合いで置き換わる名前は common.名前 で今の値を読む
import json


class LaterMixin:
    LATER = ("骨", "軟部組織"); LATER_KEY = "CardiacView.later"

    # ---------------------------------------------------------------- どう作るか（作業用の画像に付けた覚え書き）
    def _laterPlan(self, work, spacing, soft, bone, body):
        """3D を作る途中で呼ぶ: 後で面を作るのに要る数だけを覚える。soft: 軟部組織の条件（無ければ None）・bone: 骨の面を作る症例か・body: 体の範囲"""
        d = dict(mm=float(spacing), bone=bool(bone), soft=None if soft is None else dict(lo=float(soft["lo"]), hi=float(soft["hi"]), smooth=int(soft["smooth"]), color=[float(c) for c in soft["color"]]), box=None)
        bb = _bbox3(body) if body is not None else None
        if bb is not None:                                                    # 体の範囲（切る範囲・視点の中心を、面がある時と同じにするため）。体の範囲は 1 画素ふくらませてあるので、その分は戻す（画像の端に付いている所は、そのまま）
            M = vtk.vtkMatrix4x4(); work.GetIJKToRASMatrix(M); A = np.array([[M.GetElement(r, c) for c in range(4)] for r in range(3)]); lim = [(s.start + (s.start > 0), s.stop - 1 - (s.stop < n)) for s, n in zip(bb, body.shape)]
            z, y = np.nonzero(body.any(axis=2)); nx = body.shape[2]; rows = body[z, y]; x = np.r_[rows.argmax(1), nx - 1 - rows[:, ::-1].argmax(1)]      # 各行の体の両端。斜めに置かれた CT では、箱の角で測ると大きく出るので、端の点そのもので測る
            I = [np.clip(v, *l).astype(float) for v, l in zip((np.r_[z, z], np.r_[y, y], x), lim)]; P = [a[0] * I[2] + a[1] * I[1] + a[2] * I[0] + a[3] for a in A]; d["box"] = [[float(p.min()) for p in P], [float(p.max()) for p in P]]
        work.SetAttribute(self.LATER_KEY, json.dumps(d))
        for k in self.LATER: self.visible.pop(k, None)
        for k in self._laterMissing(): self.visible[k] = False

    def _laterInfo(self):
        w = getattr(self, "workVolume", None)
        try: return json.loads((w.GetAttribute(self.LATER_KEY) if w is not None else None) or "{}")
        except Exception: return {}

    def _laterMissing(self):
        """まだ作っていない（これから作れる）面の名前"""
        d = self._laterInfo(); return [k for k, on in (("骨", d.get("bone")), ("軟部組織", d.get("soft"))) if on and self.layerModels.get(k) is None]

    def _laterBox(self):
        """まだ作っていない面の範囲（最小, 最大）。面を作ってある・前の版の症例なら None"""
        b = self._laterInfo().get("box"); return b if b and self._laterMissing() else None

    # ---------------------------------------------------------------- 作る
    def _laterShow(self, names=None):
        """出すことになっている（_layerShown）のに、まだ無い面を作る。面の出し方を変える所から呼ぶ。
        names: 今チェックを変えた層だけを見る（ほかの層は、続けて外されるかもしれない）。_laterHold の間は作らない（VR から面へ移る途中。出す層はこの後に決まるので、いらない面のために待たせない）"""
        if getattr(self, "_laterHold", False): return
        for k in self._laterMissing():
            if (names is None or k in names) and self._layerShown(k): self.buildLater(k)

    def _laterSay(self, msg):
        """今の画面の下の文に出す（画面が無い時は出さない）。操作は受け付けない（作る途中で層や場面を変えられないように）"""
        try:
            w = slicer.modules.cardiacview.widgetRepresentation().self()
            if w.logic is self: w.statusLabel.text = msg; paintStatus(w.statusLabel, msg); slicer.app.processEvents(qt.QEventLoop.ExcludeUserInputEvents)
        except Exception: print("[CardiacView]", msg)

    def buildLater(self, name):
        """骨・軟部組織の面を、ここで 1 回だけ作る。→ できたか。できない時は、その層のチェックを外した状態にする"""
        if self.layerModels.get(name) is not None: return True
        if name not in self._laterMissing() or getattr(self, "_laterBusy", False): return False
        self._laterBusy = True; t0 = time.time(); qt.QApplication.setOverrideCursor(qt.Qt.WaitCursor)
        try:
            self._laterSay(f"「{name}」の面を作っています…（初めて出す時だけ。数十秒かかることがあります）")
            d = self._laterInfo(); work = self.workVolume; seg = self._findSegmentation(); arr = slicer.util.arrayFromVolume(work); mm = float(d["mm"])
            boneMask = self._boneMaskArray(seg, work) if d.get("bone") and seg is not None else None; body = self._bodyMask(arr)
            if name == "骨":
                if boneMask is None: raise RuntimeError("骨の AI ラベルがありません")
                try: wires = self.findWires(work, seg)
                except Exception as e: print("wires:", e); wires = None
                self._boneSurface(arr, work, mm, seg, boneMask, body, wires)
            else: self._softSurface(arr, work, mm, d["soft"], boneMask, body)
            self._applySurfAmbient(); self._updateBounds()
            if self.cutAxis is not None: self._applyClipToModels(True)
            m = self.layerModels[name]; m.GetDisplayNode().SetVisibility(self._layerShown(name))
            if not getattr(self, "vrOn", False) and not getattr(self, "on4D", False):          # 面の表示が遅い PC では、ここでも間引く（3D を作った直後・面を初めて出した時と同じ）
                qt.QTimer.singleShot(0, lambda: self.tunePerformance() if _cvCur() is self and not getattr(self, "vrOn", False) else None)
            self._laterSay(f"「{name}」の面を作りました（{time.time() - t0:.0f} 秒。症例を保存すると、次からはすぐ出ます）"); return True
        except Exception as e:
            import traceback; traceback.print_exc(); self.visible[name] = False; self.__dict__.setdefault("_vrExtra", set()).discard(name)
            self._laterSay(f"⚠ 「{name}」の面を作れませんでした: {(str(e) or type(e).__name__)[:80]}"); return False
        finally: self._laterBusy = False; qt.QApplication.restoreOverrideCursor()

    def _softSurface(self, arr, work, spacing, sp, boneMask, body):
        """軟部組織の面（半透明）。格子を 1/2 にして作る"""
        b = ((arr >= sp["lo"]) & (arr <= sp["hi"])).astype(np.uint8)
        if boneMask is not None: b[boneMask] = 0
        if body is not None: b[~body] = 0
        m = self._surfaceFromBinary(self._cleanBinary(b, spacing), work, "軟部組織", tuple(sp["color"]), int(sp["smooth"]), step=2); self.layerModels["軟部組織"] = m
        d = m.GetDisplayNode(); d.SetOpacity(0.18); d.SetColor(0.80, 0.72, 0.66); d.SetSpecular(0.05)      # 他の組織を覆い隠さないよう半透明・控えめな色に

    def _boneSurface(self, arr, work, spacing, segNode, boneMask, body, wires=None):
        """骨の面。AI の骨ラベルは 3mm 格子でカクカク → 形は CT 値（≥200HU）で取り、ラベルは「どこが骨か」の目印にだけ使う。胸骨ワイヤー（wires）は抜く"""
        from scipy import ndimage
        bm = (arr >= 200) & _withinMM(boneMask, 3.0, spacing)
        if body is not None: bm &= body
        if segNode is not None:
            vv = self._segmentMaskArray(segNode, work, ("aorta", "vena cava", "pulmonary", "heart", "atrial appendage", "brachiocephalic", "subclavian", "carotid", "iliac", "kidney"))
            if vv is not None: bm &= ~ndimage.binary_dilation(vv, iterations=1)
        if wires is not None: bm &= ~wires["workMask"]
        bm = self._cleanBinary(ndimage.binary_closing(bm, iterations=1).astype(np.uint8), spacing, minVox=150)
        self.layerModels["骨"] = self._surfaceFromBinary(bm, work, "骨", common.BONE_COLOR, 2)

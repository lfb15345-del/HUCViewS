# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 表示の操作（4D の再生・層・切断・VR・補う・ふた・場面の切り替え）
CardiacViewWidget の一部（ViewUIMixin）。元の CardiacView.py の中身をそのまま移したもの。"""
from .common import *


class ViewUIMixin:
    def _sync4D(self):
        L = self.logic; n = L.n4D() if hasattr(L, "n4D") else 0
        self.box4D.setVisible(n >= 2)
        if n < 2: return
        self.phaseSlider.blockSignals(True); self.phaseSlider.maximum = n - 1; self.phaseSlider.value = max(0, L.phase4D()); self.phaseSlider.blockSignals(False)
        self._label4D()

    def _label4D(self):
        L = self.logic; i = max(0, L.phase4D()); n = L.n4D(); labs = getattr(L, "labels4D", []) or []
        lab = labs[i] if i < len(labs) and labs[i] else f"{i + 1}"
        self.phaseLabel.setText(f"{lab}  ({i + 1}/{n})")
        try:
            L._setUL("1_4d", f"<span style='color:#f5cd5f'><b>4D</b>　{lab}（{i + 1}/{n}）</span>" if getattr(L, "on4D", False) else "")
        except Exception: pass

    def _onLayerCheck(self, name, on):
        L = self.logic; L.setLayerVisible(name, on, user=True)
        if on and name in L.LATER and not L.visible.get(name, False):         # 面を作れなかった（理由は下の文に出ている）: チェックを戻す
            cb = self.layerChecks[name]; cb.blockSignals(True); cb.checked = False; cb.blockSignals(False); return
        if getattr(L, "on4D", False) and on and not any(k in L.STATIC_4D for k in L._namesFor(name)):
            self._status(f"4D 中は「{name}」の面は出しません（動く心臓と重なるため）。「4D を終了」で表示されます。骨・軟部組織・人工物は 4D でも一緒に出せます。")

    def _onPlay4D(self, on):
        L = self.logic
        if on:
            L.show4D(True); L.play4D(True, self.fpsSpin.value); self.play4DButton.setText("❚❚ 止める"); self._t4D.start()
            self._status("4D 再生中: 回す・切る・4画面はそのまま使えます。スライダーで 1 位相ずつ。")
        else:
            L.play4D(False); self.play4DButton.setText("▶ 再生"); self._t4D.stop(); self._sync4D()

    def _onPhase4D(self, v):
        L = self.logic
        if self.play4DButton.checked: self.play4DButton.checked = False
        L.show4D(True); L.set4DPhase(int(round(v))); self._label4D()

    def _onFps4D(self, v):
        qt.QSettings().setValue("CardiacView/fps4D", float(v))
        if self.play4DButton.checked: self.logic.play4D(True, v)

    def _tick4D(self):
        L = self.logic
        if not L.has4D(): self._t4D.stop(); return
        self.phaseSlider.blockSignals(True); self.phaseSlider.value = max(0, L.phase4D()); self.phaseSlider.blockSignals(False)
        self._label4D()

    def _end4D(self):
        if self.play4DButton.checked: self.play4DButton.checked = False
        self.logic.show4D(False); self._label4D()
        self._status("4D を終了しました（" + ("VR" if getattr(self.logic, "vrOn", False) else "AI の面") + " の表示に戻りました）")

    def _applyCut(self):
        axis = CUT_MODES[self.cutCombo.currentIndex][1]
        if self.logic.cutAxis == "LOCK" and axis == "VIEW":                # 固定中はスライダーで固定した面を動かす
            self.logic.setCut("LOCK", self.cutSlider.value / 100.0); return
        if self.lockCheck.checked:
            self.lockCheck.blockSignals(True); self.lockCheck.checked = False; self.lockCheck.blockSignals(False); self.logic._lockN = None
        self.logic.setCut(axis, self.cutSlider.value / 100.0)

    def _onLock(self, on):
        L = self.logic
        if on:
            if L.cutAxis is None:                                           # まだ切っていなければ「画面の正面から」で切ってから固定
                self.cutCombo.setCurrentIndex(1); L.setCut("VIEW", self.cutSlider.value / 100.0)
            ok = L.lockCut(True)
            if ok:
                self.cutSlider.blockSignals(True); self.cutSlider.value = L.cutFrac * 100; self.cutSlider.blockSignals(False)
                self._status("断面を固定しました。左ドラッグで回しても切り口はそのまま。ホイールで面を平行移動。")
            else:
                self.lockCheck.blockSignals(True); self.lockCheck.checked = False; self.lockCheck.blockSignals(False)
        else:
            L.lockCut(False); self._status("固定を外しました（切る面はまた画面の正面に合わせます）。")

    def _updateStepLabels(self):
        mm = self.stepSpin.value
        self.cutMinus.setText("◀"); self.cutPlus.setText("▶")
        self.cutMinus.setToolTip(f"{mm:g} mm 戻す"); self.cutPlus.setToolTip(f"{mm:g} mm 進める")

    def _onStepChanged(self, v):
        self._updateStepLabels()
        qt.QSettings().setValue("CardiacView/stepMM", float(v))   # 次回も同じ刻みで

    # ---------------------------------------------------------------- VR が主役（版 28）
    VR_SCENES = {"heart": ("tissue", "all", "heart"), "aorta": ("tissue", ("ao", "br", "metal", "calc"), "all"), "vessels": ("blood", "all", "all"), "body": ("blood", "all+bone", "all")}   # 見たいもの → (見え方, 出す臓器, 画面に収める範囲)
    VR_FIRST_KEY = "HUCViewS/firstView"

    def _isVRFirst(self):
        """見たいもの・症例を開いた時に VR を出すか（既定）。False なら前の版と同じ AI の面"""
        v = getattr(self, "vrFirst", None)
        if v is None:
            try: v = str(qt.QSettings().value(self.VR_FIRST_KEY) or "vr") != "surface"
            except Exception: v = True
            self.vrFirst = v
        return v

    def _onSurfFirst(self, on):
        self.vrFirst = not on
        try: qt.QSettings().setValue(self.VR_FIRST_KEY, "surface" if on else "vr")
        except Exception: pass
        self._status("見たいもの・開いた時の表示: " + ("AI の面" if on else "VR"))

    def _vrPreset(self, scene):
        """場面に合わせて、VR の見え方・出す臓器・画面に収める範囲を決める（まだ描かない）"""
        L = self.logic; mode, org, fit = self.VR_SCENES[scene]; old = L._vrVisible(); m0 = getattr(L, "vrMode", None); f0 = getattr(L, "vrFit", None)
        L.vrVis = {k: (k != "bone" or org == "all+bone") if isinstance(org, str) else k in org for k in old}; L.vrFit = fit; L.vrMode = mode
        if mode != m0: L.vrWin = None
        if mode != m0 or L.vrVis != old or fit != f0: L.vrDisplay = None                     # 次に出す時に、今の VR がそのまま使えるか（_reuseVR）を確かめて、違えば作り直す
        return mode

    def _syncVR(self):
        """VR のボタン・臓器のチェック・注意書き・切る位置のスライダーを、今の状態に合わせる"""
        L = self.logic; on = bool(getattr(L, "vrOn", False)); mode = getattr(L, "vrMode", None)
        for k, b in self.vrButtons.items(): b.blockSignals(True); b.setChecked(on and k == mode); b.blockSignals(False)
        col = L.vrColor(); self.vrColorButtons[col].setChecked(True); org = L.vrOrgans() if getattr(L, "_vrSrc", None) is not None else []; key = (tuple(o[0] for o in org), col)
        if key != self._organShown:                                            # この症例にある臓器だけを、2 列に並べる
            for k, cb in self.organChecks.items(): self._organGrid.removeWidget(cb); self._organGrid.removeWidget(self.organOnly[k]); cb.hide(); self.organOnly[k].hide()
            for i, (k, _, cc) in enumerate(org):
                cb, b = self.organChecks[k], self.organOnly[k]; self._organGrid.addWidget(cb, i // 2, i % 2 * 2); self._organGrid.addWidget(b, i // 2, i % 2 * 2 + 1); cb.show(); b.show()
                px = qt.QPixmap(12, 12); px.fill(qt.QColor.fromRgbF(*[float(x) for x in cc])); cb.setIcon(qt.QIcon(px) if col == "organ" or k in ("bone", "metal", "calc") else qt.QIcon())
            self._organShown = key
        vis = L._vrVisible()
        for k, cb in self.organChecks.items(): cb.blockSignals(True); cb.setChecked(bool(vis.get(k, True))); cb.blockSignals(False)
        notes = L.vrNotes() if on else []; self.vrNoteLabel.setText("⚠ " + "。".join(notes) + "。" if notes else ""); self.vrNoteLabel.setVisible(bool(notes))
        try: L._setUL("3_vr", "".join(f"<span style='color:#d9a860'>{'⚠ ' if i == 0 else '　 '}{t}</span>" + ("<br>" if i < len(notes) - 1 else "") for i, t in enumerate(notes)))
        except Exception as e: print("VR notes:", e)
        if L.cutAxis is not None: self.cutSlider.blockSignals(True); self.cutSlider.value = float(getattr(L, "cutFrac", 0.5)) * 100; self.cutSlider.blockSignals(False)

    def _vrDo(self, f, done=None):
        """VR の作り直しを、待ちのカーソルを出して行う。失敗したら理由を画面に出す。戻り値: できたか"""
        qt.QApplication.setOverrideCursor(qt.Qt.WaitCursor); ok = False
        try:
            f(); ok = True
            if done: self._status(done)
        except Exception as e:
            import traceback; traceback.print_exc(); self._status(f"VR エラー: {e}")
        finally:
            qt.QApplication.restoreOverrideCursor()
            try: self._syncVR()
            except Exception as e: print("VR sync:", e)
        return ok

    VR_MSG = {"blood": "VR 造影（血液の形）", "tissue": "VR 心内（血液を透明に: 弁・乳頭筋・壁・血栓・ステント）", "outer": "VR 外観（外側の形）"}

    def _onVR(self, mode):
        L = self.logic; on = self.vrButtons[mode].checked or self._isVRFirst()   # VR が主役の時は、押されているボタンをもう一度押しても VR のまま（面は「設定」の「AI の面」から）
        if getattr(L, "on4D", False): self._end4D()                         # 前は「VR を出す」時だけ 4D を終えていた → 4D の途中で VR を消すと、動く VR の上に面が重なり、4D を終えると消したはずの VR が戻った
        ok = self._vrDo(lambda: L.showVR(on, mode if on else None), self.VR_MSG[mode] + "。左右ボタン同時ドラッグで濃さ（横=幅、縦=中心）、ホイールで切る位置。" if on else "面の表示に戻しました")
        if not ok and getattr(L, "vrDisplay", None) is None and getattr(L, "vrOn", False): L.vrOn = False; L._applyLayerVis(); self._syncVR()                    # 作れなかった: 何も無い画面にしない

    def _onVRColor(self, c):
        if c != self.logic.vrColor(): self._vrDo(lambda: self.logic.setVRColor(c, self._status), "VR の色: " + ("臓器ごと" if c == "organ" else "自然な色"))

    def _applyOrgans(self):
        """臓器のチェックのとおりに VR を作り直す"""
        L = self.logic; want = {k: bool(cb.checked) for k, cb in self.organChecks.items()}
        if want == L._vrVisible(): return
        if not getattr(L, "vrOn", False) and getattr(L, "_vrSrc", None) is None: L.vrVis = want; return
        self._vrDo(lambda: L.setVRVisible(want, status=self._status), "VR に出す臓器を変えました")

    def _onOrganOnly(self, k):
        """この臓器だけ（もう一度押すと全部）"""
        L = self.logic; self.organTimer.stop(); v = L._vrVisible(); only = k != "all" and not ([x for x, on in v.items() if on and x in self.organChecks] == [k])
        name = next((n for kk, n, *_ in L.VR_ORGANS + L.VR_EXTRA if kk == k), ""); self._vrDo(lambda: L.setVRVisible(only=(k,) if only else "all", status=self._status), f"{name}だけを出しています（「全部出す」で戻る）" if only else "全部の臓器を出しています")

    def _onSynthToggled(self, on):
        self.logic.showSynth = bool(on)
        if self.logic.layerModels.get("心臓壁") is not None: self.logic.colorWallEpiEndo()

    def _onFillToggled(self, on):
        L = self.logic
        if L.layerModels.get("心臓壁") is None: return
        L.wallFill = bool(on); self._toSurfaces()                             # 作り直した壁を見せる（VR・4D の途中だと隠れたまま）
        self._status("壁を作り直しています…（約5秒）"); slicer.app.processEvents()
        qt.QApplication.setOverrideCursor(qt.Qt.WaitCursor)
        try:
            L.rebuildWall()
            L._applyClipToModels(L.cutAxis is not None)
            if L.cutAxis is not None: L.setCut(L.cutAxis, getattr(L, "cutFrac", 0.5))
            L.setCapOpacity(self.capSlider.value / 100.0)
        except Exception as e:                                               # 前は、失敗すると「壁を作り直しています…」のまま止まっていた
            import traceback; traceback.print_exc(); self._status(f"エラー: 壁を作り直せませんでした（{e}）"); return
        finally:
            qt.QApplication.restoreOverrideCursor()
        self._status("壁の補完: " + ("ON（グレーが補った所）" if on else "OFF（CT 値だけの壁）"))

    def _onCapChanged(self, v):
        self.logic.setCapOpacity(v / 100.0)
        qt.QSettings().setValue("CardiacView/capOpacityV2", float(v))

    def _nudge(self, mm):
        frac = self.logic.nudgeCut(mm)
        if frac is not None:
            self.cutSlider.blockSignals(True); self.cutSlider.value = frac * 100; self.cutSlider.blockSignals(False)

    def _showOnly(self, names):
        for name, cb in self.layerChecks.items():
            on = name in names
            cb.blockSignals(True); cb.checked = on; cb.blockSignals(False)
            self.logic.setLayerVisible(name, on)

    SCENES = {"aorta": ("大動脈壁", "大動脈血栓", "人工物", "石灰化", "パッチ"),
              "vessels": ("血管:", "人工物", "石灰化", "胸骨ワイヤー", "パッチ"),
              "body": ("血管:", "骨", "人工物", "石灰化", "胸骨ワイヤー", "パッチ")}

    def onScene(self, key, remember=True):
        """見たいものをワンクリックで: 心臓（四腔断面）/ 大動脈 / 血管すべて / 骨と血管"""
        L = self.logic
        for k, b in self.sceneButtons.items(): b.setChecked(k == key)
        if remember: qt.QSettings().setValue("CardiacView/scene", key)
        if getattr(L, "on4D", False): self._end4D()
        if not L.layerModels: return
        if self._isVRFirst() and self._vrScene(key): return
        if getattr(L, "vrOn", False):
            L._laterHold = True                                              # 出す層は下で決める（それまで骨の面を作らない）
            try: L.showVR(False)
            finally: L._laterHold = False
        for d in slicer.util.getNodesByClass("vtkMRMLVolumeRenderingDisplayNode"): d.SetVisibility(False)   # 残っている VR も必ず消す
        self._syncVR()
        try: L._vrLabel()
        except Exception: pass
        if key == "heart":
            self._fourChamberSurf() if L._findChambers() is not None else self.onVSD()
            try: L.updateInset()
            except Exception: pass
            return
        L.capBlood = False
        if L.cutAxis == "LOCK" or self.lockCheck.checked:
            self.lockCheck.blockSignals(True); self.lockCheck.checked = False; self.lockCheck.blockSignals(False); L._lockN = None
        self.cutCombo.blockSignals(True); self.cutCombo.currentIndex = 0; self.cutCombo.blockSignals(False)
        L.setCut(None, getattr(L, "cutFrac", 0.5))                      # 切らずに全体
        want = self.SCENES[key]
        if key == "aorta" and "大動脈壁" not in L.layerModels:               # 前の版で作った症例: ここで 1 回だけ作る（数秒）
            ok = False
            try:
                qt.QApplication.setOverrideCursor(qt.Qt.WaitCursor); self._status("大動脈の壁・血栓を作っています…"); slicer.app.processEvents(); ok = L.buildAorta(self._status)
            except Exception as e:
                import traceback; traceback.print_exc(); print("aorta:", e)
            finally: qt.QApplication.restoreOverrideCursor()
            if not ok: want = ("血管:大動脈系", "人工物", "石灰化", "胸骨ワイヤー", "パッチ")   # 作れない時は、前と同じ血液の面で
        shown = []
        for k in list(L.layerModels.keys()) + L._laterMissing():
            on = any(k == w or (w.endswith(":") and k.startswith(w)) for w in want)
            L.setLayerVisible(k, on)
            if on: shown.append(k)
        if key == "aorta" and "血管:大動脈系" not in L.layerModels:
            self._status("大動脈のモデルがありません（AI ラベルに大動脈がない撮影範囲です）")
        groups = {"血液・血管": any(k.startswith("血管") for k in shown), "骨": "骨" in shown, "人工物・石灰化": any(k in shown for k in ("人工物", "石灰化", "胸骨ワイヤー")), "パッチ": "パッチ" in shown, "大動脈の壁・血栓": "大動脈壁" in shown}
        for name, cb in self.layerChecks.items():
            cb.blockSignals(True); cb.checked = bool(groups.get(name, False)); cb.blockSignals(False)
        L.setView("A", self.fovSlider.value)
        frac = None
        if key == "aorta" and "大動脈壁" in shown:                             # 長軸の面で切って、中（内膜・ステント・血栓・膜）を見せる
            try: frac = L.aortaCut()
            except Exception as e: print("aorta cut:", e)
            if frac is not None:
                self.cutCombo.blockSignals(True); self.cutCombo.currentIndex = 1; self.cutCombo.blockSignals(False)
                self.cutSlider.blockSignals(True); self.cutSlider.value = frac * 100; self.cutSlider.blockSignals(False)
        try: L.updateInset()
        except Exception: pass
        if key == "aorta": self._status(("大動脈を長軸で切って中を見せています。ホイールで切る位置、「切る」の「切らない」で外側。" if frac is not None else "大動脈を表示しています。") + "径を測るときは「大動脈サイジング」を使ってください。")

    def _vrScene(self, key):
        """見たいものを VR で出す。できたら True。VR を作れない症例（元の CT や AI のラベルが無い）は False（→ AI の面で出す）"""
        L = self.logic; mode = self._vrPreset(key); L._vrExtra = set()
        def go():
            L.vrOn = True                     # 先に「VR を出している」ことにして、下の準備の間に AI の面が一瞬出ないようにする
            try:
                want = ("心臓壁", "心筋", "人工物", "石灰化", "胸骨ワイヤー", "パッチ") if key == "heart" else self.SCENES[key]
                for k in list(L.layerModels) + L._laterMissing(): L.visible[k] = any(k == w or (w.endswith(":") and k.startswith(w)) for w in want)      # 層の選び方も場面に合わせておく（面に切り替えた時・切る範囲）
                names = {n: any(L.visible.get(k, False) for k in L._namesFor(n)) for n in self.layerChecks}
                for n, cb in self.layerChecks.items(): cb.blockSignals(True); cb.checked = names[n]; cb.blockSignals(False)
                L._applyLayerVis(); L.capBlood = False
                if L.cutAxis == "LOCK" or self.lockCheck.checked: self.lockCheck.blockSignals(True); self.lockCheck.checked = False; self.lockCheck.blockSignals(False); L._lockN = None
                L._vrPrepare(self._status, bool(L._vrVisible().get("bone", False)))      # 範囲（どこを画面に収めるか）を先に決める
                L.setCut(None, getattr(L, "cutFrac", 0.5)); L.setView("A", self.fovSlider.value); frac = None
                if key == "heart": frac = L.fourChamber()
                elif key == "aorta":
                    if "大動脈壁" not in L.layerModels: self._status("大動脈の長軸を探しています…"); L.buildAorta(self._status)
                    L.visible["大動脈壁"] = "大動脈壁" in L.layerModels; frac = L.aortaCut()
                if key == "heart" and frac is None: frac = 0.5; L.setCut("VIEW", frac)          # 心腔のラベルが無い: 正面から半分で切る
                self.cutCombo.blockSignals(True); self.cutCombo.currentIndex = 1 if frac is not None else 0; self.cutCombo.blockSignals(False)
                L.showVR(True, mode); self._sceneFrac = frac
            except BaseException:
                L.vrOn = False; L.vrDisplay = None; L._applyLayerVis(); raise
        if not self._vrDo(go): print("[CardiacView] VR を出せないので AI の面で表示します"); return False
        try: L.updateInset()
        except Exception: pass
        f = self._sceneFrac is not None
        self._status({"heart": "心臓（VR）: 四腔断面。ホイールで切る位置、「切る」の「切らない」で全体。" if L._findChambers() is not None else "心臓（VR）。心腔のラベルが無いので、正面から切っています。",
                      "aorta": ("大動脈（VR）: 長軸で切って中を見せています。ホイールで切る位置、「切る」の「切らない」で外側。" if f else "大動脈（VR）。") + "径を測るときは「大動脈サイジング」を使ってください。",
                      "vessels": "全血管（VR 造影）。いらない臓器は「出す臓器」で外せます。", "body": "骨と血管（VR 造影）。いらない臓器は「出す臓器」で外せます。"}[key])
        return True

    def onFourChamber(self):
        """四腔断面: VR の心内で（VR を作れない症例・「AI の面」を選んでいる時は、面で）"""
        L = self.logic
        if self._isVRFirst() and L.layerModels:
            for k, b in self.sceneButtons.items(): b.setChecked(k == "heart")
            if getattr(L, "on4D", False): self._end4D()
            if self._vrScene("heart"): return
        self._fourChamberSurf()

    def _fourChamberSurf(self):
        self.onVSD()
        frac = self.logic.fourChamber()
        if frac is not None:
            self.cutCombo.blockSignals(True); self.cutCombo.currentIndex = 1; self.cutCombo.blockSignals(False)
            self.cutSlider.blockSignals(True); self.cutSlider.value = frac * 100; self.cutSlider.blockSignals(False)
        else:
            self._status("心腔モデルがないため四腔断面を計算できません")

    def onLumen(self):
        self._toSurfaces(True)
        self.logic.capBlood = False
        self._showOnly(("心臓壁",))
        self.logic.setView("A", self.fovSlider.value)
        self._applyCut()

    def onHeartOnly(self):
        self._toSurfaces(True)
        self.logic.capBlood = False
        self._showOnly(("血液・血管", "人工物・石灰化", "パッチ"))
        self.logic.setView("A", self.fovSlider.value)
        self._applyCut()

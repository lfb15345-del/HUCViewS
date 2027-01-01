# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 没入（3D だけの全画面と、下の操作の帯）・中に入るの入口
CardiacViewWidget の一部（ImmerseUIMixin）。3D の動きは logic_immerse.py"""
from .common import *

STRIP_STYLE = """QFrame#cvStrip { background:rgba(16,18,23,205); border:1px solid rgba(120,130,150,70); border-radius:14px; }
QFrame#cvStrip QPushButton { color:#d5dae2; background:transparent; border:none; border-radius:8px; padding:6px 10px; font-size:13px; }
QFrame#cvStrip QPushButton:hover { background:rgba(255,255,255,28); color:#ffffff; }
QFrame#cvStrip QPushButton:checked { background:rgba(76,200,240,70); color:#ffffff; }
QFrame#cvStrip QPushButton:disabled { color:#646b76; }
QFrame#cvStrip QPushButton::menu-indicator { image:none; width:0; }
QFrame#cvStrip QLabel { color:#6d7683; background:transparent; }
QFrame#cvStrip QSlider::groove:horizontal { height:4px; background:rgba(255,255,255,45); border-radius:2px; }
QFrame#cvStrip QSlider::handle:horizontal { width:14px; height:14px; margin:-5px 0; border-radius:7px; background:#4cc8f0; }
"""
IDLE_MS = 2600                                                                     # マウスが止まってから帯を隠すまで


class ImmerseUIMixin:
    _imm = None                                                                    # 没入の間だけ: 隠した物の控え

    def _buildImmerse(self):
        """ボタン・キーをつなぐ（setup の最後に 1 回）"""
        for k in ("_cvF11", "_cvEsc"):
            o = getattr(slicer, k, None)
            if o is not None:
                try: o.setParent(None); o.deleteLater()
                except Exception: pass
        mw = slicer.util.mainWindow()
        def key(seq, name):
            sc = qt.QShortcut(qt.QKeySequence(seq), mw); sc.setContext(qt.Qt.ApplicationShortcut); sc.connect("activated()", lambda: _call(name)); return sc
        slicer._cvF11 = key("F11", "toggleImmersive"); slicer._cvEsc = key("Esc", "_immEsc"); slicer._cvEsc.setEnabled(False)      # Esc は没入の間だけ
        self.immButton.connect("clicked()", lambda: _call("toggleImmersive")); self.insideButton.setMenu(self._insideMenu(self.insideButton))
        self.smoothCheck.checked = self.logic._smoothOn(); self.smoothCheck.connect("toggled(bool)", lambda on: self.logic.setSmooth(on))

    def _insideMenu(self, parent):
        """「中に入る」の行き先（この症例で通れる道だけ）"""
        m = qt.QMenu(parent); m.setStyleSheet(TB_STYLE); m.connect("aboutToShow()", lambda m=m: _call("_fillInside", m)); return m

    def _fillInside(self, m):
        m.clear(); R = self.logic.insideRoutes() if getattr(self.logic, "vrOn", False) else []
        for k, n in R: m.addAction(n).connect("triggered()", lambda k=k: _call("enterInside", k))
        if not R: m.addAction("（VR と AI のラベルがある症例で使えます）").setEnabled(False)

    def enterInside(self, key):
        """中に入る（没入でなければ、先に没入にする）"""
        L = self.logic
        if getattr(L, "on4D", False): self._end4D()
        was = self._imm is not None
        if not was: self.toggleImmersive()
        r = {}
        self._vrDo(lambda: r.update(ok=L.enterInside(key, self._status)))
        if not r.get("ok"):
            L._flash(self.statusLabel.text or "中に入れませんでした")
            if not was: self.leaveImmersive()
        self._stripSync(); self._immPoke(); return bool(r.get("ok"))

    def toggleImmersive(self):
        if self._imm is not None: self.leaveImmersive(); return
        try:
            if slicer.util.selectedModule() != "CardiacView": return
        except Exception: pass
        try: self._enterImmersive()
        except Exception:
            import traceback; traceback.print_exc(); self.leaveImmersive()           # 途中で失敗しても、画面の枠は必ず戻す

    def _enterImmersive(self):
        L = self.logic; mw = slicer.util.mainWindow(); K = self._imm = dict(state=mw.windowState(), lay=getattr(L, "layoutKind", "3d"), hid=[], w=0, max=getattr(L, "_maxPrev", None), inset=bool(getattr(L, "inset", None) is not None and L.inset.ren.GetDraw()))
        if K["lay"] != "3d" or K["max"] is not None: L.setLayout("3d")
        for cls in (qt.QDockWidget, qt.QToolBar):
            for w in mw.findChildren(cls):
                if w.visible and w.parentWidget() is mw:
                    if w.objectName == "PanelDockWidget": K["w"] = w.width
                    K["hid"].append(w); w.hide()
        for w in (mw.statusBar(), mw.menuBar(), getattr(slicer, "_hvPanelBtn", None)):
            if w is not None and w.visible: K["hid"].append(w); w.hide()
        mw.showFullScreen(); L.immerse(True); K["im"] = L._im
        if K["inset"] and L.cutAxis is None: L.inset.setVisible(False)
        self._buildStrip(); slicer._cvEsc.setEnabled(True)
        try: L._view().setFocus()
        except Exception: pass
        L._flash("ドラッグで回す・ホイールで近づく・ダブルクリックでそこへ寄る　　Esc で戻る"); self._immPoke(); qt.QTimer.singleShot(350, lambda: _call("_immPlace"))

    def leaveImmersive(self):
        """元の画面に戻す（どこで失敗しても、隠した枠は全部出す）"""
        K, self._imm = self._imm, None
        if K is None: return
        try: slicer._cvEsc.setEnabled(False)
        except Exception: pass
        s, self._strip = getattr(self, "_strip", None), None
        try:
            if s is not None: self._immTimer.stop(); s.hide(); s.setParent(None); s.deleteLater()
        except Exception as e: print("strip:", e)
        L = self.logic; mw = slicer.util.mainWindow()
        if getattr(L, "_im", None) is None: L._im = K.get("im")                       # 没入の間に症例が替わった: 前の画面の控えで、見え方（遠近・背景）も戻す
        for f in (lambda: L.immerse(False), lambda: mw.showMaximized() if int(K["state"]) & int(qt.Qt.WindowMaximized) else mw.showNormal()):
            try: f()
            except Exception: import traceback; traceback.print_exc()
        for w in K["hid"]:
            try: w.show()
            except Exception: pass
        try:
            d = mw.findChild(qt.QDockWidget, "PanelDockWidget")
            if d is not None and K["w"]: mw.resizeDocks([d], [int(K["w"])], qt.Qt.Horizontal)
        except Exception: pass
        try:
            if K["lay"] != "3d": L.setLayout(K["lay"])
            if K["inset"] and getattr(L, "inset", None) is not None: L.inset.setVisible(True)
            self._syncVR(); self._tbSync(); L._lastSize = None; L._view().scheduleRender()
        except Exception as e: print("immersive leave:", e)

    def _immEsc(self):
        """Esc: 中にいれば外へ、外なら元の画面へ"""
        if self._imm is None: return
        if getattr(self.logic, "_fly", None) is not None: self._vrDo(lambda: self.logic.leaveInside()); self._stripSync()
        else: self.leaveImmersive()

    # ---------------------------------------------------------------- 下の操作の帯（マウスが止まると消える）
    def _buildStrip(self):
        v = self.logic._view(); s = self._strip = qt.QFrame(v); s.setObjectName("cvStrip"); s.setStyleSheet(STRIP_STYLE); h = qt.QHBoxLayout(s); h.setContentsMargins(10, 6, 10, 6); h.setSpacing(2); self._sb = {}
        def B(key, text, tip, cb, check=False):
            b = qt.QPushButton(text); b.setToolTip(tip); b.setCheckable(check); b.setFocusPolicy(qt.Qt.NoFocus); b.setCursor(qt.QCursor(qt.Qt.PointingHandCursor)); b.connect("clicked()", cb); h.addWidget(b); self._sb[key] = b; return b
        def bar(key): l = qt.QLabel("│"); h.addWidget(l); self._sb["|" + key] = l
        for lab, k in (("前", "A"), ("左", "L"), ("右", "R"), ("上", "S"), ("後", "P"), ("術者", "SURG")): B("v_" + k, lab, self.viewButtons[k].toolTip, lambda k=k: _call("_immView", k))
        bar("v")
        for lab, k in (("外観", "outer"), ("造影", "blood"), ("心内", "tissue")): B("m_" + k, lab, self.vrButtons[k].toolTip, lambda k=k: _call("_immVR", k), True)
        bar("m"); B("nat", "自然な色", "実物に近い色 ⇔ 臓器ごとの色", lambda: _call("_immColor"), True); B("cut", "切る", "今の向きで切る（ホイールで奥へ・手前へ。もう一度押すと切らない）", lambda: _call("_immCut"), True)
        bar("c"); B("orbit", "ゆっくり回す", "自動で回し続ける（スペース。押すと止まる）", lambda: self.logic.orbit()); b = B("in", "中に入る", "血管・心臓の中を進む", lambda: None); b.setMenu(self._insideMenu(b))
        B("auto", "▶ 進む", "自動で進む・止める（スペース）", lambda: (self.logic.flyAuto(), self._stripSync()), True)
        q = self._flyBar = qt.QSlider(qt.Qt.Horizontal); q.setRange(0, 1000); q.setFixedWidth(260); q.setFocusPolicy(qt.Qt.NoFocus); q.setToolTip("道のどこにいるか"); q.connect("sliderMoved(int)", lambda i: self.logic.flyTo(i / 1000.0)); h.addWidget(q)
        B("fwd", "前を向く", "見回した向きを、進む向きに戻す（ダブルクリックでも）", lambda: self.logic.flyLook(0.0, 0.0)); bar("x"); B("out", "外へ出る", "入る前の見え方に戻る（Esc）", lambda: _call("_immEsc")); B("end", "戻る", "元の画面に戻る（Esc・F11）", lambda: _call("leaveImmersive"))
        t = getattr(self, "_immTimer", None)
        if t is None: t = self._immTimer = qt.QTimer(); t.setSingleShot(True); t.setInterval(IDLE_MS); t.connect("timeout()", lambda: _call("_immHide"))
        self._stripSync()

    def _stripSync(self):
        """帯のボタンを、今の状態に合わせる"""
        s = getattr(self, "_strip", None)
        if s is None: return
        L = self.logic; fly = getattr(L, "_fly", None); ins = {"auto", "fwd", "out", "|x"}; vr = bool(getattr(L, "vrOn", False))
        for k, b in self._sb.items(): b.setVisible((k in ins) == (fly is not None))
        self._flyBar.setVisible(fly is not None)
        for k in ("outer", "blood", "tissue"): self._sb["m_" + k].setChecked(vr and getattr(L, "vrMode", None) == k)
        self._sb["nat"].setChecked(L.vrColor() == "natural"); self._sb["cut"].setChecked(L.cutAxis is not None); self._sb["in"].setEnabled(vr and bool(L.insideRoutes()))
        if fly is not None:
            a = bool(fly["auto"]); self._sb["auto"].setChecked(a); self._sb["auto"].setText("❚❚ 止める" if a else "▶ 進む")
            if not self._flyBar.sliderDown: self._flyBar.setValue(int(1000 * fly["pos"] / max(1, len(fly["P"]) - 1)))
        self._immPlace()

    def _immPlace(self):
        s = getattr(self, "_strip", None)
        if s is None: return
        v = self.logic._view(); s.adjustSize(); s.move(max(4, (v.width - s.width) // 2), max(4, v.height - s.height - 18)); s.raise_()

    def _immPoke(self):
        """マウスが動いた: 帯を出して、止まったら隠す"""
        s = getattr(self, "_strip", None)
        if s is None: return
        if not s.visible: s.show(); self._immPlace()
        self._immTimer.start()

    def _immHide(self):
        s = getattr(self, "_strip", None)
        if s is None: return
        r = _hud().items.get(("3d", "rst"))
        if s.underMouse() or (r is not None and r.visible and r.underMouse()) or self._flyBar.sliderDown or qt.QApplication.activePopupWidget() is not None: self._immTimer.start(); return
        s.hide(); _hud().set("3d", "rst", None)

    # ---- 帯のボタン
    def _immView(self, k):
        L = self.logic
        def go(): L.setView(k, L.IM_FOV); L._fitParallel(recenter=True)
        L._glide(go, 650)

    def _immVR(self, k): self.vrButtons[k].checked = True; self._onVR(k); self._stripSync()

    def _immColor(self): self._onVRColor("organ" if self.logic.vrColor() == "natural" else "natural"); self._stripSync()

    def _immCut(self):
        L = self.logic; on = L.cutAxis is None; L.setCut("VIEW" if on else None, 0.5 if on else getattr(L, "cutFrac", 0.5)); L._syncCutUI()
        if getattr(L, "inset", None) is not None and self._imm is not None and self._imm["inset"]: L.inset.setVisible(on)
        L._vrSettle(); self._stripSync()


def _call(name, *a):
    """今の画面（読み直した後も）の関数を呼ぶ"""
    try: w = slicer.modules.cardiacview.widgetRepresentation().self()
    except Exception: return None
    f = getattr(w, name, None); return f(*a) if f is not None else None

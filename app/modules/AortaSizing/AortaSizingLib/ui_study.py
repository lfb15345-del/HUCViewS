# -*- coding: utf-8 -*-
"""大動脈サイジング: 6 研究の「測り比べ」の画面（版 31）。AortaSizingWidget の一部（StudyUIMixin）。中身は logic_study.py・study_stats.py"""
from .common import *
from . import study_stats as SS


class StudyUIMixin:
    ST_KEY = "HUCViewS/study/"
    ST_IN = "QLineEdit, QSpinBox, QComboBox{background:#0f1115; color:#e6e8ec; border:1px solid #3a3f4a; border-radius:6px; padding:4px 6px} QLineEdit:focus, QSpinBox:focus{border-color:#59d0ff} QComboBox{padding:1px 6px}"

    def _buildStudy(self, pl):
        card, c = self._card(pl, "測り比べ", "読む人の間・2 回測り・ほかのソフト"); inner = qt.QWidget(); inner.setStyleSheet(self.ST_IN); c.addWidget(inner); c = qt.QVBoxLayout(inner); c.setContentsMargins(0, 0, 0, 0); c.setSpacing(8)
        get = lambda k, d="": str(qt.QSettings().value(self.ST_KEY + k) or d)
        self.stForm = qt.QWidget(); v = qt.QVBoxLayout(self.stForm); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(8); c.addWidget(self.stForm)
        r = qt.QHBoxLayout(); v.addLayout(r); self.stDirBtn = self._btn("保存するフォルダ", None, "研究ごとに 1 つ。全員が同じフォルダ（共有の場所でもよい）を選ぶと、後でまとめられます"); r.addWidget(self.stDirBtn)
        self.stDirLab = self._lab("", "muted"); self.stDirLab.setWordWrap(True); r.addWidget(self.stDirLab, 1); self._stDir = get("dir")
        g = qt.QGridLayout(); g.setHorizontalSpacing(8); g.setVerticalSpacing(6); v.addLayout(g); self.stEd = {}
        for i, (k, t, ph) in enumerate((("study", "研究の名前", "例 AORTA1"), ("case", "症例番号", "例 AO-001（患者 ID・名前は入れない）"), ("reader", "測る人の記号", "例 R1（名前は入れない）"))):
            g.addWidget(self._lab(t, "muted"), i, 0); e = qt.QLineEdit(get(k) if k != "case" else ""); e.setPlaceholderText(ph); g.addWidget(e, i, 1); self.stEd[k] = e
        g.addWidget(self._lab("何回目", "muted"), 3, 0); self.stRep = qt.QSpinBox(); self.stRep.setRange(1, 20); g.addWidget(self.stRep, 3, 1)
        r = qt.QHBoxLayout(); v.addLayout(r); r.addWidget(self._lab("測る場所", "muted")); self.stTplGrp, self.stTplBtns = self._seg(["EVAR", "TEVAR"], r); self.stTplBtns[1 if get("tpl") == "TEVAR" else 0].checked = True
        r = qt.QHBoxLayout(); v.addLayout(r); r.addWidget(self._lab("自動の印", "muted")); self.stAutoGrp, self.stAutoBtns = self._seg(["見せる", "見せない"], r); self.stAutoBtns[1 if get("auto") == "0" else 0].checked = True
        self.stAutoBtns[0].setToolTip("自動で置いた印（? つき）を見せて、合っていれば Enter、違えば置き直す"); self.stAutoBtns[1].setToolTip("自動の印を見せずに、全部の場所を自分で置く。自動の位置での値は、裏で控えて CSV に入れる（人が自動に引っぱられる分を調べる時）")
        self.stWhy = qt.QLineEdit(); self.stWhy.setPlaceholderText("測り直す理由（同じ回を、もう一度測る時だけ）"); v.addWidget(self.stWhy)
        self.stGo = self._btn("測り始める", "primary", "前の人の中心線・印・計測を使わず、まっさらな所から始めます。今の作業は症例の中に残ります"); v.addWidget(self.stGo)
        # 測定の間
        self.stRun = qt.QWidget(); v = qt.QVBoxLayout(self.stRun); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(8); c.addWidget(self.stRun)
        self.stTable = qt.QTableWidget(0, 3); self.stTable.setHorizontalHeaderLabels(["場所", "様子", "置けない時の理由"]); self._tbl(self.stTable, 250); self.stTable.verticalHeader().setDefaultSectionSize(30); v.addWidget(self.stTable)
        self.stNote = qt.QLineEdit(); self.stNote.setPlaceholderText("気づいたこと（名前や ID は書かない）"); v.addWidget(self.stNote)
        r = qt.QHBoxLayout(); v.addLayout(r); self.stStop = self._btn("やめる（保存しない）"); r.addWidget(self.stStop); self.stEnd = self._btn("終わる（保存して鍵をかける）", "primary", "この回の値を CSV に書きます。後から書きかえられません（測り直しは、理由を書いて新しいファイルに）"); r.addWidget(self.stEnd, 1)
        # まとめ
        r = qt.QHBoxLayout(); c.addLayout(r); self.stSum = self._btn("まとめて比べる", None, "フォルダの測定を全部集めて、差の表・図・解析用の CSV と R を作ります（全員が測り終えてから）"); r.addWidget(self.stSum, 1)
        self.stOpen = self._btn("フォルダを開く"); r.addWidget(self.stOpen)
        r = qt.QHBoxLayout(); c.addLayout(r); self.stSoft = qt.QLineEdit(get("soft")); self.stSoft.setPlaceholderText("ほかのソフトの名前（英数字）"); r.addWidget(self.stSoft, 1)
        self.stOther = self._btn("ほかのソフトの値の表を作る", None, "上の症例番号・測る人・何回目で、値が空の表（CSV）を作ります。Excel で value の列に書き込んで上書き保存すると、まとめる時に比べます"); r.addWidget(self.stOther)
        self.stRes = self._lab(""); self.stRes.setTextFormat(qt.Qt.RichText); self.stRes.setWordWrap(True); self.stRes.setStyleSheet("font-size:12px; color:#dfe6ee"); self.stRes.setSizePolicy(qt.QSizePolicy.Ignored, qt.QSizePolicy.Preferred); self.stRes.setMinimumWidth(10); self.stRes.hide(); c.addWidget(self.stRes)
        # どのページでも見える帯
        self.stBar = qt.QFrame(); self.stBar.setStyleSheet("QFrame{background:#3a2c10; border:1px solid #b98a2c; border-radius:8px}"); h = qt.QHBoxLayout(self.stBar); h.setContentsMargins(10, 6, 10, 6)
        self.stBarLab = self._lab(""); self.stBarLab.setWordWrap(True); self.stBarLab.setStyleSheet("border:none; color:#ffe2a8; font-size:12px; font-weight:bold"); h.addWidget(self.stBarLab, 1); b = self._btn("終わる ›"); h.addWidget(b); b.connect("clicked()", lambda: self.showStep(5))
        rl = self.root.layout(); rl.insertWidget(rl.indexOf(self.stack), self.stBar); self.stBar.hide(); self.stRun.hide(); self._stOn = False; self._stCb = {}
        self.stDirBtn.connect("clicked()", self.onStudyDir); self.stGo.connect("clicked()", self.onStudyStart); self.stStop.connect("clicked()", lambda: self.onStudyStop()); self.stEnd.connect("clicked()", lambda: self.onStudyEnd())
        self.stSum.connect("clicked()", self.onStudySum); self.stOther.connect("clicked()", self.onStudyOther); self.stOpen.connect("clicked()", lambda: qt.QDesktopServices.openUrl(qt.QUrl.fromLocalFile(self._stDir)) if os.path.isdir(self._stDir) else self._say("先に、保存するフォルダを選んでください。"))
        for k in ("case", "reader"): self.stEd[k].connect("editingFinished()", self._studyNext)
        self._studyDirShow()

    def _studyDirShow(self):
        ok = bool(self._stDir) and os.path.isdir(self._stDir); self.stDirLab.setText(self._stDir if ok else "まだ選んでいません")

    def _studyForm(self):
        t = {k: str(e.text).strip() for k, e in self.stEd.items()}; t.update(rep=int(self.stRep.value), tpl="TEVAR" if self.stTplBtns[1].checked else "EVAR", auto=not self.stAutoBtns[1].checked, why=str(self.stWhy.text).strip()); return t

    def onStudyDir(self):
        d = qt.QFileDialog.getExistingDirectory(slicer.util.mainWindow(), "測り比べを保存するフォルダ", self._stDir or os.path.join(os.path.expanduser("~"), "Documents"))
        if d: self._stDir = str(d); qt.QSettings().setValue(self.ST_KEY + "dir", self._stDir); self._studyDirShow(); self._studyNext()

    def _studyNext(self):
        """症例番号と人を入れたら、何回目かを合わせる"""
        t = self._studyForm()
        if self._stOn or not (t["case"] and t["reader"] and os.path.isdir(self._stDir or "?")): return
        try: self.stRep.setValue(SS.nextRepeat(SS.sessions(self._stDir)[0], t["case"], SS.OWN, t["reader"]))
        except Exception as e: print("study next:", e)

    # ---------------------------------------------------------------- 始める・終わる
    def onStudyStart(self):
        L = self.logic; t = self._studyForm(); Q = qt.QSettings()
        for b in (self.editButton, self.fixButton):
            if b.checked: b.checked = False
        try: L.studyCheck(self._stDir, t["study"], t["case"], t["reader"], t["rep"], reason=t["why"])
        except Exception as e: self._say(str(e)); return False
        for k, v in (("study", t["study"]), ("reader", t["reader"]), ("tpl", t["tpl"]), ("auto", "1" if t["auto"] else "0")): Q.setValue(self.ST_KEY + k, v)
        qt.QApplication.setOverrideCursor(qt.Qt.WaitCursor)
        try: L.studyStart(self._stDir, t["study"], t["case"], t["reader"], t["rep"], t["tpl"], t["auto"], t["why"], self._say)
        except Exception as e:
            import traceback; traceback.print_exc(); self._say(f"始められませんでした: {e}"); self._studySync(); self.refreshLists(); return False
        finally: qt.QApplication.restoreOverrideCursor()
        try: self._autoTried = L.vol.GetID()
        except Exception: pass
        for b in self.tplBtns: b.checked = (b.text == t["tpl"])
        self._stCb = {}; self.stNote.setText(""); self.stRes.hide(); self._studySync(); self._syncPathButtons(); self.refreshReadout(); self.showStep(1); self.gotoStep(self._firstOpen() if t["auto"] else 0); self.refreshLists()
        self._say(f"測り始めました（{t['case']}・{t['reader']}・{t['rep']} 回目）。「2 計測」で順に置き、「6 研究」で終わります。"); return True

    def _studySync(self):
        """測定の間だけの表示を合わせる（一覧が変わるたびに呼ばれる）"""
        if getattr(self, "stBar", None) is None: return
        S = getattr(self.logic, "study", None); on = S is not None
        if on != self._stOn:
            self._stOn = on; self.stBar.setVisible(on); self.stRun.setVisible(on); self.stForm.setVisible(not on)
            for b in list(self.tplBtns) + [self.autoButton, self.stSum, self.stOther]: b.enabled = not on
            if not on:
                self.stTable.setRowCount(0); self._stCb = {}
                if not getattr(self, "_stQuiet", False): self._say("測定の途中で症例が閉じた（別の CT に替わった）ので、測り比べをやめました。この回は保存していません。")
        if not on: return
        st = self.logic.studySites(); left = sum(1 for _, v in st if v != "置いた"); self.stBarLab.setText(f"測り比べ中: {S['case_id']}・{S['reader_id']}・{S['repeat_no']} 回目　置いた {len(st) - left}/{len(st)}" + ("" if S["assisted"] else "　（自動の印は見せていません）"))
        T = self.stTable
        if T.rowCount != len(st): T.setRowCount(len(st))
        for i, (nm, v) in enumerate(st):
            for j, x in enumerate((nm.replace("（瘤の始まり）", ""), {"置いた": "✓ 置いた", "自動のまま": "? 自動"}.get(v, "まだ"))): it = qt.QTableWidgetItem(x); it.setToolTip("自動で置いた印のままです。「2 計測」で、合っていれば Enter、違えば置き直してください。" if v == "自動のまま" else nm); T.setItem(i, j, it)
            cb = self._stCb.get(nm)
            if cb is None: cb = self._stCb[nm] = qt.QComboBox(); cb.addItems(["—"] + [j for _, j in SS.STATUS]); T.setCellWidget(i, 2, cb)
            cb.enabled = v != "置いた"
        T.resizeColumnsToContents()

    def _studyWhy(self):
        code = {j: c for c, j in SS.STATUS}; return {nm: code[str(cb.currentText)] for nm, cb in self._stCb.items() if str(cb.currentText) in code}

    def onStudyEnd(self, ask=True):
        L = self.logic
        if getattr(L, "study", None) is None: self._studySync(); return None
        for b in (self.editButton, self.fixButton):
            if b.checked: b.checked = False
        why = self._studyWhy(); miss = [nm for nm, v in L.studySites() if v != "置いた" and nm not in why]
        if miss: self._studySync(); self._say("まだ決まっていない場所があります: " + "、".join(miss) + "。印を置くか（自動のままの印は Enter で確かめる）、置けない理由を選んでください。"); return None
        if ask and not slicer.util.confirmOkCancelDisplay("この回の値を保存して、鍵をかけます。後から書きかえることはできません。", windowTitle="測り比べ"): return None
        self._stQuiet = True; fn = self._busy(L.studySave, why, str(self.stNote.text).strip())
        if not fn: self._stQuiet = False; return None
        self._studyAfter(); self._say(f"保存しました: {os.path.basename(fn)}。次の症例を開くか、番号を変えて続けられます。"); return fn

    def onStudyStop(self, ask=True):
        if getattr(self.logic, "study", None) is None: self._studySync(); return
        if ask and not slicer.util.confirmOkCancelDisplay("この回の測定を、保存せずにやめます。置いた印は消えます。", windowTitle="測り比べ"): return
        self._stQuiet = True; self._busy(self.logic.studyEnd); self._studyAfter(); self._say("測り比べをやめました（保存していません）。")

    def _studyAfter(self):
        """測定の後: 前からの作業は症例の中に残っている（この画面を開き直すと、続きから）"""
        self._autoTried = None; self._stCb = {}; self.stWhy.setText(""); self.stEd["case"].setText(""); self.stRep.setValue(1)
        for f in (self._studySync, self.refreshLists, self._syncPathButtons, lambda: self.showStep(5)):
            try: f()
            except Exception as e: print("study after:", e)
        self._stQuiet = False

    # ---------------------------------------------------------------- まとめ・ほかのソフト
    def onStudyOther(self):
        t = self._studyForm(); m = str(self.stSoft.text).strip()
        try: fn = self.logic.studyOther(self._stDir, t["study"], t["case"], t["reader"], t["rep"], t["tpl"], m)
        except Exception as e: self._say(str(e)); return None
        qt.QSettings().setValue(self.ST_KEY + "soft", m); self._say(f"表を作りました: {os.path.basename(fn)}。Excel で value の列に書き込んで、上書き保存してください。"); return fn

    def onStudySum(self):
        if not os.path.isdir(self._stDir or "?"): self._say("先に、保存するフォルダを選んでください。"); return None
        def run():
            a = SS.analyse(self._stDir)
            if not a["use"]: self._say("このフォルダに、測り比べの測定がまだありません。"); return None
            o = SS.write(self._stDir, a); a["plots"] = self.logic.studyPlots(o, a); return o, a
        r = self._busy(run)
        if not r: return None
        o, a = r; self.stRes.setText(self._studyHtml(a)); self.stRes.show(); self._say(f"まとめました: {os.path.basename(o)}（表・図 {len(a['plots'])} 枚・R）。"); return o

    def _studyHtml(self, a):
        g = "color:#9aa7b4; font-size:11px"; J = self.logic.KIND_JA; f = lambda v, s="": "—" if not np.isfinite(v) else f"{round(v, 1) + 0.0:{s}.1f}"
        rows = [r for r in a["table"] if r["site"] == "all" and ((r["boundary"] == "outer" and r["quantity"] == "dmax") or r["quantity"] == "length_center")]
        h = f"<b>測定 {len(a['use'])} 回・{len({s['head']['case_id'] for s in a['use']})} 例</b><br>"
        for (me, rd), c in sorted(a["counts"].items()): n = sum(c.values()); h += f"<span style='{g}'>{me} {rd}: 測れた場所 {c.get('ok', 0)}/{n}</span><br>"
        for q, t in (("dmax", "外周の最大径"), ("length_center", "中心線の長さ")):
            v = [r for r in rows if r["quantity"] == q]
            if not v: continue
            h += f"<div style='margin-top:6px'><b style='color:#59d0ff'>{t}（mm）</b></div><table width='100%' cellspacing='0' cellpadding='2'><tr style='{g}'><td>比べる組</td><td align='right'>数</td><td align='right'>平均の差</td><td align='right'>95% の幅</td></tr>"
            for r in v: h += f"<tr><td>{J[r['comparison']]}<br><span style='{g}'>{r['name']}</span></td><td align='right'>{r['n']}</td><td align='right'>{f(r['bias'], '+')}</td><td align='right'><b>±{f(r['tdi95'])}</b></td></tr>"
            h += "</table>"
        if not rows: h += f"<span style='{g}'>比べる相手が、まだありません（同じ症例を、別の人か 2 回目が測ると出ます）。</span><br>"
        for n in a["notes"]: h += f"<div style='color:#ffb547'>⚠ {n}</div>"
        return h + f"<span style='{g}'>95% の幅: 差の 95% がこの幅に入る目安。場所ごと・ほかの量・信頼区間は agreement.csv に。</span>"

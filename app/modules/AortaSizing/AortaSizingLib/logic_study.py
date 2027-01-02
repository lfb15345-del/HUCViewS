# -*- coding: utf-8 -*-
"""大動脈サイジング: 測り比べ（研究用。読む人の間・2 回測り・ほかのソフトとの差を出すための測定）（版 31）
AortaSizingLogic の一部（StudyMixin）。測定の間は self.study に記録がある。
・始める時に、中心線を自動で作り直す（前の人の中心線・印・計測は使わない・見せない）。症例の中の「SA 作業」は読まない・書かない
・終わる時に、場所ごとの値を 1 つの CSV に書いて鍵をかける。測れなかった場所も、理由と一緒に行を残す
まとめの計算と番号の決まりは study_stats.py"""
from .common import *
from . import study_stats as SS
import hashlib, re


class StudyMixin:
    STUDY_LEN = (("length_center", 0), ("length_inner", 1), ("length_outer", 2))
    STUDY_DIS = (("length", "dissection_length", "mm"), ("net", "rotation_net", "deg"), ("total", "rotation_total", "deg"), ("maxAbs", "rotation_max", "deg"), ("perCm", "rotation_per_cm", "deg/cm"),
                 ("tlFrac", "true_lumen_area_fraction", "ratio"), ("offMax", "true_lumen_offset_max", "mm"))

    def studyImageId(self):
        """この CT の見分けのしるし（画素の値と置き方から。患者の情報は入らない）"""
        return hashlib.sha1(json.dumps(self._volKey(), sort_keys=True).encode("utf-8")).hexdigest()[:12]

    # ---------------------------------------------------------------- 始める
    def studyCheck(self, d, study, case, reader, rep, method=SS.OWN, reason=""):
        """始める前の点検 → (CT のしるし, 何番目の版か)。だめなら RuntimeError（そのまま画面に出す文）"""
        for k, t in (("研究の名前", study), ("症例番号", case), ("測る人の記号", reader), ("ソフトの名前", method)):
            e = SS.checkId(k, t)
            if e: raise RuntimeError(e)
        if not d or not os.path.isdir(d): raise RuntimeError("保存するフォルダを選んでください。")
        self._inputs(); im = self.studyImageId(); ss, _ = SS.sessions(d); e = SS.findCase(ss, case, im)
        if e: raise RuntimeError(e)
        o = {s["head"].get("study_id") for s in ss} - {study, None, ""}
        if o: raise RuntimeError("このフォルダには、別の研究（" + "・".join(sorted(o)) + "）の測定が入っています。研究ごとに、フォルダを分けてください。")
        v = SS.nextRevision(ss, case, method, reader, rep)
        if v > 1 and not (reason or "").strip(): raise RuntimeError(f"{case}・{reader}・{rep} 回目は、もう測ってあります。次の回にするか、測り直す理由を書いてください（前の値も残ります）。")
        return im, v

    def studyStart(self, d, study, case, reader, rep, tpl, assisted, reason="", status=print):
        """測定を始める: 今の作業を症例の中の記録へ移し、まっさらな所から自動の中心線を作る"""
        im, v = self.studyCheck(d, study, case, reader, rep, reason=reason)
        if self.P is not None and self.workSig(): self.storeWork()              # 今の作業は、症例の中の記録へ（測り比べの後に、続きから開ける）
        self.resetCase(); self._inputs(); now = time.time()
        self.study = dict(dir=d, study_id=study, case_id=case, reader_id=reader, repeat_no=int(rep), revision=v, reason=(reason or "").strip(), tpl=tpl, assisted=bool(assisted), image_id=im,
                          session_id=time.strftime("%Y%m%d-%H%M%S"), started=time.strftime("%Y-%m-%d %H:%M:%S"), t0=now, last=now, active=0.0, auto={}, cps0={}, hide=False)
        try:
            paths = self.autoCenterline(status); self.selectPath("大動脈→右腸骨" if "大動脈→右腸骨" in paths else paths[0], status)
            if tpl == "EVAR": self.autoLandmarks()
        except Exception: self.study = None; raise
        S = self.study; S["cps0"] = {k: self._cps(k) for k in self.curves}
        S["auto"] = {m["name"]: dict(m) for m in self.markers if m.get("auto")}
        if not assisted: S["hide"] = True; self.markers = [m for m in self.markers if not m.get("auto")]; self._drawMarkers()   # 自動の印は控えるだけで、見せない
        S["t0"] = S["last"] = time.time(); S["started"] = time.strftime("%Y-%m-%d %H:%M:%S"); self._listsChanged()   # 中心線を作る時間は、人の時間に入れない

    def _studyAuto(self, name, s, path):
        """自動の印が置かれる時（addMarker）: 控える。→ 見せない決まりなら True"""
        S = getattr(self, "study", None)
        if S is None: return False
        S["auto"].setdefault(name, dict(name=name, s=float(s), path=path, xyz=self._xyzAt(s, path).tolist())); return S["hide"]

    def _studyTick(self):
        """手を動かしていた時間（1 分より長い休みは 1 分と数える）"""
        S = getattr(self, "study", None)
        if S is not None: t = time.time(); S["active"] += min(max(t - S["last"], 0.0), 60.0); S["last"] = t

    # ---------------------------------------------------------------- 場所ごとの様子
    def studySites(self):
        """[(場所, 置いた / 自動のまま / まだ)]"""
        out = []
        for nm in TEMPLATES[self.study["tpl"]]:
            m = self._mk(nm); out.append((nm, "まだ" if m is None else "自動のまま" if m.get("auto") else "置いた"))
        return out

    def _studyK(self, xyz, path):
        return int(np.argmin(((self.frames[path]["P"] - np.asarray(xyz, float)) ** 2).sum(1)))

    # ---------------------------------------------------------------- 表にする
    def studyRows(self, why, comment=""):
        """今の測定を、1 行 = 1 つの値の表に。why: {場所: 測れなかった理由（study_stats.STATUS）}"""
        from scipy.spatial import cKDTree
        S = self.study; self._studyTick(); now = time.time(); pr = dict(_ctProtocol(self.vol)); sp = self.vol.GetSpacing(); f = lambda v, n=3: f"{float(v):.{n}f}" if v is not None and np.isfinite(v) else ""
        head = dict(schema=SS.SCHEMA, method=SS.OWN, template=S["tpl"], auto_shown=int(S["assisted"]), revision_reason=S["reason"], blood_threshold_hu=f"{self.thr:.0f}",
                    threshold_source="calibrated" if "較正" in getattr(self, "thrFrom", "") else "fixed", software=self._appVersion(), measure_version=self.MEAS_VER, slice_mm=f(sp[2]), pixel_mm=f(sp[0]), kernel=pr.get("再構成関数", ""), kvp=pr.get("管電圧 kV", ""),
                    started_at=S["started"], finished_at=time.strftime("%Y-%m-%d %H:%M:%S"), minutes_total=f((now - S["t0"]) / 60, 2), minutes_active=f(S["active"] / 60, 2), comment=comment, **{k: S[k] for k in ("study_id", "case_id", "image_id", "reader_id", "repeat_no", "session_id", "revision")})
        cl = {}
        for p in self.curves:                                                # 中心線を直したか・自動の中心線の点から一番はなれた所
            a = S["cps0"].get(p); ed = not self._isAutoCurve(p)
            cl[p] = dict(centerline_edited=int(ed), centerline_shift_max_mm=f(cKDTree(self.frames[p]["P"]).query(a)[0].max(), 2) if ed and a is not None and p in self.frames else "0.00" if not ed else "")
        rows = []; EN = {"CT": "CT", "一部 AI": "CT+AI", "AI": "AI", "手直し": "edited", "なし": "none"}
        code = lambda nm: MARK_EN.get(nm, nm)
        def add(site, ja, q, b, v, un, st, path="", **kw): rows.append(dict(head, site=site, site_ja=ja, quantity=q, boundary=b, value=f(v) if st == "ok" else "", unit=un, status=st, path=PATH_EN.get(path, path), **cl.get(path, {}), **kw))
        tl = self.tlValid(); seen = list(TEMPLATES[S["tpl"]]) + [m["name"] for m in self.markers if not m.get("auto") and m["name"] not in TEMPLATES[S["tpl"]]]
        for nm in seen:                                                      # ① 場所ごとの径（外周・内腔、解離なら真腔）
            m = self._mk(nm); ok = m is not None and not m.get("auto") and m["path"] in self.frames; a = S["auto"].get(nm); a = a if a is not None and a["path"] in self.frames else None; miss = why.get(nm) or "not_attempted"
            ka = self._studyK(a["xyz"], a["path"]) if a is not None else None; pos = {}
            if ok:
                x = m["xyz"]; pos = dict(pos_mm=f(m["s"], 2), x=f(x[0], 2), y=f(x[1], 2), z=f(x[2], 2), pos_diff_auto_mm=f(m["s"] - self.frames[a["path"]]["s"][ka], 2) if a is not None and (a["path"] == m["path"] or m["s"] <= getattr(self, "sharedLen", 0) + 2) else "")
            for b in ("outer", "lumen"):
                k = self._k(m["s"], m["path"]) if ok else None; met = self._metK(k, b, m["path"]) if ok else None; am = self._metK(ka, b, a["path"]) if a is not None else None; how, q = self.edgeQ(k, b, m["path"]) if ok else ("", None)
                for key, un in (("dmax", "mm"), ("dmin", "mm"), ("deq", "mm"), ("area", "mm2")):
                    add(code(nm), nm, key, b, met[key] if met else None, un, "ok" if met else "software_failure" if ok else miss, m["path"] if ok else "", value_auto=f(am[key]) if am else "", contour_method=EN.get(how, how), edge_visible_frac=f(q, 2), **pos)
            if ok and tl and self._onPath(m):
                v = float(self.tl["deq"][self._k(m["s"])]); add(code(nm), nm, "deq", "true_lumen", v, "mm", "ok" if np.isfinite(v) else "software_failure", self.path, **pos)
        for lab, ja, path, a, b in self._studyLens(S["tpl"]):                # ② 印の間の長さ
            ma, mb = self._mk(a), self._mk(b); on = lambda m: m is not None and not m.get("auto") and (m["path"] == path or m["s"] <= getattr(self, "sharedLen", 0) + 2); L3 = None
            st = "ok" if on(ma) and on(mb) and path in self.frames else next((why[n] for n, m in ((a, ma), (b, mb)) if (m is None or m.get("auto")) and why.get(n)), "not_attempted")
            if st == "ok": L3 = self._curveLengths(*sorted((ma["s"], mb["s"])), path)
            for q, i in self.STUDY_LEN: add(lab, ja, q, "", L3[i] if L3 else None, "mm", st if not L3 or np.isfinite(L3[i]) else "software_failure", path)
        h = self.helixMetrics() if tl else None                                # ③ 解離の形（真腔をたどった時）
        if h and h.get("dissected"):
            for k, q, un in self.STUDY_DIS: add("Dissection", "解離", q, "true_lumen", h[k], un, "ok" if np.isfinite(h[k]) else "software_failure", self.path)
            add("Dissection", "解離", "true_lumen_clicks", "true_lumen", len([q for q in ((getattr(self, "plan", None) or {}).get("tlfix") or []) if q.get("path") == self.path]), "count", "ok", self.path)
        for r in self.measureRows():                                         # ④ 手動計測
            if r["num"] is not None: add(r["name"], r["name"], "manual_" + str(r["node"].GetAttribute("SA.measure")), "", r["num"], {"angle": "deg", "area": "mm2"}.get(r["node"].GetAttribute("SA.measure"), "mm"), "ok")
        return rows

    def _studyLens(self, tpl):
        """長さの組 → [(記号, 日本語, 経路, 印, 印)]（EVAR は左右の脚とも）"""
        out = []; have = set()
        for side, S_, path in ((("右", "R", "大動脈→右腸骨"), ("左", "L", "大動脈→左腸骨")) if tpl == "EVAR" else (("", "", self.path),)):
            for lab, a, b, _ in self.LEN_SPECS.get(tpl, []):
                lab, a, b = lab.replace("{S}", S_), a.replace("{side}", side), b.replace("{side}", side)
                if lab not in have: have.add(lab); out.append((lab, f"{a} → {b}", path, a, b))
        return out

    # ---------------------------------------------------------------- 終わる
    def studySave(self, why, comment=""):
        """書いて鍵をかける → ファイル。書けなければ例外（測定は続いたまま）"""
        rows = self.studyRows(why, comment); fn = os.path.join(self.study["dir"], SS.fileName(rows[0])); SS.writeCSV(fn, rows); SS.lock(fn); self.studyEnd(); return fn

    def studyEnd(self):
        """測定を終える（書かない）: 測定で置いた計測を消し、大動脈サイジングをまっさらに（次の人に見せない）"""
        for n in list(self.measureNodes()): slicer.mrmlScene.RemoveNode(n)
        self.study = None
        for nm in list(self.curves):
            n = self.curves[nm]
            if n is not None and slicer.mrmlScene.IsNodePresent(n): slicer.mrmlScene.RemoveNode(n)
        self.markers = []; self._drawMarkers(); self.resetCase()

    def studyOther(self, d, study, case, reader, rep, tpl, method):
        """ほかのソフトの値を書き込む表（値は空）を作る → ファイル"""
        im, v = self.studyCheck(d, study, case, reader, rep, method, reason="other")
        if method == SS.OWN: raise RuntimeError("ほかのソフトの名前を入れてください。")
        if v > 1: raise RuntimeError("この症例・人・回の表は、もうあります。フォルダの中の表に書き込んでください。")
        h = dict(schema=SS.SCHEMA, study_id=study, case_id=case, image_id=im, method=method, reader_id=reader, repeat_no=int(rep), session_id=time.strftime("%Y%m%d-%H%M%S"), revision=1, template=tpl, started_at=time.strftime("%Y-%m-%d %H:%M:%S")); rows = []
        for nm in TEMPLATES[tpl]: rows += [dict(h, site=MARK_EN.get(nm, nm), site_ja=nm, quantity=q, boundary=b, unit=u) for b in ("outer", "lumen") for q, u in (("dmax", "mm"), ("dmin", "mm"), ("deq", "mm"), ("area", "mm2"))]
        for lab, ja, *_ in self._studyLens(tpl): rows += [dict(h, site=lab, site_ja=ja, quantity=q, boundary="", unit="mm") for q, _ in self.STUDY_LEN]
        fn = os.path.join(d, SS.fileName(h)); SS.writeCSV(fn, rows); return fn

    # ---------------------------------------------------------------- まとめの図
    KIND_JA = {"intra": "同じ人の 2 回", "inter": "人と人", "method": "ほかのソフト", "auto": "自動のまま"}

    def studyPlots(self, o, a, most=12):
        """Bland–Altman の図（外周の最大径・全部の場所）を PNG に → ファイルの並び。点 1 つ = 1 つの場所"""
        out = []
        for (kind, name), v in list(a["points"].items())[:most]:
            g = SS.agree([x - y for _, x, y in v], [c for c, _, _ in v])
            if g is None or g["n"] < 3: continue
            q = self._baPlot([((x + y) / 2, x - y) for _, x, y in v], g, f"{self.KIND_JA[kind]}　{name}"); fn = os.path.join(o, f"bland_altman_{len(out) + 1:02d}_{kind}.png")
            if q.save(fn): out.append(fn)
        return out

    def _baPlot(self, P, g, title, W=1400, H=950):
        im = qt.QImage(W, H, qt.QImage.Format_RGB32); im.fill(qt.QColor("#fcfcfb")); p = qt.QPainter(im)
        try:
            p.setRenderHint(qt.QPainter.Antialiasing); p.setRenderHint(qt.QPainter.TextAntialiasing); x0, x1, y0, y1 = 130, W - 300, 150, H - 110; ink, sub, grid = qt.QColor("#0b0b0b"), qt.QColor("#52514e"), qt.QColor("#e4e3df")
            X = np.array([a for a, _ in P]); Y = np.array([b for _, b in P]); lo, hi = float(X.min()), float(X.max()); pad = max(2.0, 0.06 * (hi - lo)); lo, hi = lo - pad, hi + pad
            m = max(3.0, 1.12 * max(float(np.abs(Y).max()), abs(g["loa_low"]), abs(g["loa_high"]))); tick = lambda r: next(t for t in (1, 2, 5, 10, 20, 50, 100, 200, 500) if r / t <= 8)
            fx = lambda v: x0 + (v - lo) / (hi - lo) * (x1 - x0); fy = lambda v: (y0 + y1) / 2 - v / m * (y1 - y0) / 2
            def text(x, y, w, h, t, px, c, al, bold=False): f = self._font(px, bold); p.setFont(f); p.setPen(qt.QPen(c)); p.drawText(qt.QRectF(x, y, w, h), al, re.sub(r"-(?=[0-9])", "−", t) if al != (L_ | V) or "SD" in t else t)
            C, L_, R_, V = qt.Qt.AlignHCenter, qt.Qt.AlignLeft, qt.Qt.AlignRight, qt.Qt.AlignVCenter
            text(x0, 30, W - x0 - 30, 44, title, 30, ink, L_ | V, True); text(x0, 78, W - x0 - 30, 36, f"外周の最大径・{g['n']} か所（{g['cases']} 例）・差の 95% が入る幅 ±{g['tdi95']:.1f} mm", 23, sub, L_ | V)
            t = tick(2 * m)
            for i in range(-int(m / t), int(m / t) + 1): y = fy(i * t); p.setPen(qt.QPen(grid, 1.5)); p.drawLine(qt.QPointF(x0, y), qt.QPointF(x1, y)); text(x0 - 80, y - 18, 66, 36, f"{i * t:+d}" if i else "0", 21, sub, R_ | V)
            t = tick(hi - lo)
            for i in range(int(math.ceil(lo / t)), int(hi / t) + 1): text(fx(i * t) - 50, y1 + 10, 100, 34, f"{i * t}", 21, sub, C | V)
            text(x0, y1 + 52, x1 - x0, 36, "2 つの平均（mm）", 22, sub, C | V); p.save(); p.translate(34, (y0 + y1) / 2); p.rotate(-90); text(-(y1 - y0) / 2, -18, y1 - y0, 36, "差（mm）", 22, sub, C | V); p.restore()
            lab = [(g["loa_high"], f"+1.96 SD  {g['loa_high']:+.1f}", 2), (g["bias"], f"平均の差  {g['bias']:+.1f}", 1), (g["loa_low"], f"−1.96 SD  {g['loa_low']:+.1f}", 2)]; yy = [fy(v) for v, _, _ in lab]
            yt = [min(yy[0], yy[1] - 32), yy[1], max(yy[2], yy[1] + 32)]                    # 線が近い時も、文字は重ねない
            for (v, tx, st), y, u in zip(lab, yy, yt): p.setPen(qt.QPen(ink if st == 1 else sub, 2.5, qt.Qt.SolidLine if st == 1 else qt.Qt.DashLine)); p.drawLine(qt.QPointF(x0, y), qt.QPointF(x1, y)); text(x1 + 14, u - 18, 280, 36, tx, 22, ink, L_ | V, st == 1)
            p.setBrush(qt.QBrush(qt.QColor("#257de0"))); p.setPen(qt.QPen(qt.QColor("#fcfcfb"), 2))
            for a_, b_ in zip(X, Y): p.drawEllipse(qt.QPointF(fx(a_), fy(b_)), 8, 8)
        finally: p.end()
        return im

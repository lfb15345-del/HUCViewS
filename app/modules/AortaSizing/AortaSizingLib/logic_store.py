# -*- coding: utf-8 -*-
"""大動脈サイジング: 作業を症例のファイルに残す・開いた時に戻す（版 30）
AortaSizingLogic の一部（StoreMixin）。残す物: 中心線（手直しも）・印・基準・輪郭の手直し・手動計測・TEVAR の計画・エントリー・見ていた所。
症例の中に「SA 作業」という文字のノードを 1 つ置く（中身は JSON。患者の名前などは入れない）。保存の直前に書き、大動脈サイジングを開いた時に読む。
残さない物: 術後 CT の重ね合わせ・手術のイメージ・「1 つ戻す」の記録"""
from .common import *
import base64, zlib, hashlib


def _plain(x):
    """JSON にできる形へ（numpy の数・組み → ふつうの数・並び）"""
    if isinstance(x, dict): return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [_plain(v) for v in x]
    if isinstance(x, np.ndarray): return _plain(x.tolist())
    if isinstance(x, np.generic): return x.item()
    return x


def _pack(a):
    a = np.ascontiguousarray(a, dtype="<f8"); return [list(a.shape), base64.b64encode(zlib.compress(a.tobytes(), 6)).decode("ascii")]


def _unpack(p): return np.frombuffer(zlib.decompress(base64.b64decode(p[1])), dtype="<f8").reshape(p[0]).astype(float)


class StoreMixin:
    STORE = "SA 作業"; STORE_VER = 1                                          # 形を変えたら 1 つ上げる（新しい形は、前の版では読まずに残す）

    # ---------------------------------------------------------------- どの CT の記録か
    def _volKey(self):
        a = slicer.util.arrayFromVolume(self.vol)[::17, ::17, ::17]; A = self._ijk2ras(); d = [int(v) for v in self.vol.GetImageData().GetDimensions()]
        return dict(dims=d, c0=[float(v) for v in A[:3, 3]], c1=[float(v) for v in (A @ np.array([d[0], d[1], d[2], 1.0]))[:3]],
                    hu=hashlib.sha1(np.ascontiguousarray(np.rint(a)).astype("<i4").tobytes()).hexdigest()[:16])

    def _storeFind(self):
        """今の CT の記録のノード（無ければ None）。読めなかった記録（SA.bad）は、残してあるだけなので数えない"""
        me = None
        for n in slicer.util.getNodesByClass("vtkMRMLTextNode"):
            if n.GetAttribute("SA.bad"): continue
            try: k = json.loads(n.GetAttribute("SA.vol") or "null")
            except Exception: k = None
            if not k: continue
            if me is None: me = self._volKey()
            if k.get("dims") == me["dims"] and k.get("hu") == me["hu"] and max(abs(a - b) for a, b in zip(k["c0"] + k["c1"], me["c0"] + me["c1"])) < 0.05: return n
        return None

    # ---------------------------------------------------------------- 作業のしるし（保存していない変更があるか）
    def _cps(self, name): return slicer.util.arrayFromMarkupsControlPoints(self.curves[name], world=True).astype(float)

    def _isAutoCurve(self, name):
        """その経路の中心線は、自動で作ったまま（手直しなし）か"""
        a = (getattr(self, "_autoCps", None) or {}).get(name); c = self._cps(name)
        return a is not None and a.shape == c.shape and bool(np.array_equal(a, c))

    def _planIsAuto(self):
        """計画が無い、または画面を開いた時の初期値のまま"""
        pl = getattr(self, "plan", None); return pl is None or pl == getattr(self, "_planAuto", None)

    def _planReal(self):
        """計画（「実際と同じ範囲で描く」の間は、元の計画の両端に戻した物）"""
        pl = getattr(self, "plan", None); o = getattr(self, "planOrig", None); return dict(pl, p=o[0], d=o[1]) if pl and o else pl

    def _workState(self):
        """使う人が入れた分（自動のままの中心線・計画の初期値は入れない）"""
        return dict(curves={k: self._cps(k).tolist() for k in self.curves if not self._isAutoCurve(k)}, markers=_plain(self.markers), base=_plain(self.baseS),
                    over=sorted(([p, m, int(k), _plain(v)] for (p, m, k), v in self.override.items()), key=lambda r: r[:3]),
                    plan=None if self._planIsAuto() else _plain(self._planReal()), entries=_plain(getattr(self, "entries", None) or []))

    def _stateSig(self): return hashlib.sha1(json.dumps(self._workState(), sort_keys=True).encode("utf-8")).hexdigest()[:20]

    def workSig(self):
        """作業のしるし。自動のまま（見ただけ）なら None。HeartView.workSignature が、保存した時のしるしと比べる"""
        if self.P is None: return None
        if getattr(self, "study", None) is not None: n = self._storeFind(); return (n.GetAttribute("SA.sig") or None) if n is not None else None   # 測り比べの間は、症例の中の記録（前からの作業）のまま
        s = self._stateSig(); return None if s == getattr(self, "_autoSig", None) else s

    # ---------------------------------------------------------------- 書く
    def storeWork(self):
        """今の作業を、症例の中の記録に書く（保存の直前に呼ぶ）。→ 書いたか"""
        if self.P is None or not self.curves or self.vol is None or not slicer.mrmlScene.IsNodePresent(self.vol): return False
        if getattr(self, "study", None) is not None: return True             # 測り比べの測定は、症例に書かない（前からの作業を上書きしない・次の人に見せない）
        st = self._workState(); cur = {}; frames = {}
        for k in self.curves:
            b = self._built.get(k); cur[k] = (np.asarray(b["cp"], float) if b is not None else self._cps(k)).tolist()      # 直している途中の点は入れない（最後に作り直した形）
            f = b["frames"] if b is not None else None
            if f is None and k in self.frames and self._builtOld.get(k): cur[k] = self._builtOld[k][-1]["cp"].tolist(); f = self._builtOld[k][-1]["frames"]
            if f is not None: frames[k] = dict({a: _pack(f[a]) for a in ("P", "T", "N", "B", "s")}, length=float(f["length"]))
        ui = {}
        try: ui = (getattr(self, "onUI", None) or dict)()
        except Exception as e: print("store ui:", e)
        d = dict(st, v=self.STORE_VER, mv=self.MEAS_VER, app=self._appVersion(), curves=cur, auto=[k for k in self.curves if self._isAutoCurve(k)], frames=frames, path=self.path, cur=float(self.curS), rot=float(self.rot), mode=self.mode, thr=float(self.thr),
                 shared=float(getattr(self, "sharedLen", self.length)), prof=None if self.prof is None else _pack(self.prof), plan=_plain(self._planReal()), planAuto=self._planIsAuto(), user=self.workSig() is not None, ui=_plain(ui))
        n = self._storeFind()                                                 # 読めなかった記録は消さずに残し、別に書く
        if n is None: n = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTextNode", self.STORE)
        n.SetText(json.dumps(d)); n.SetAttribute("SA.vol", json.dumps(self._volKey())); n.SetAttribute("SA.sig", self.workSig() or ""); return True

    # ---------------------------------------------------------------- 戻す
    def storedWork(self):
        """今の CT の記録（読める物）→ (ノード, 中身)。無ければ (None, None)。読めなければ例外"""
        n = self._storeFind()
        if n is None: return None, None
        try:
            d = json.loads(n.GetText() or "")
            if int(d["v"]) > self.STORE_VER: raise RuntimeError("新しい版の HUCViewS で保存した記録です")
            if not d["curves"] or d["path"] not in d["frames"]: raise RuntimeError("中心線がありません")
            return n, d
        except Exception as e: n.SetAttribute("SA.bad", "1"); raise RuntimeError(str(e)[:120]) from e

    def restoreWork(self, status=print):
        """記録があれば、前回の続きに戻す → True。無ければ False。途中で失敗したら例外（記録には「読めない」のしるしを付けて残す）"""
        self._inputs(); n, d = self.storedWork()
        if n is None: return False
        try:
            status("前回の続きから開いています…（血管の形を準備中）"); self.thr = float(d["thr"]); self._vesselSurfaces(status); self._clearCurves()
            for k, pts in d["curves"].items(): self._addCurve(k, np.array(pts, float))
            for k in d["curves"]:
                if k not in d["auto"]: self._autoCps.pop(k, None)
            for k, f in d["frames"].items():
                F = {a: _unpack(f[a]) for a in ("P", "T", "N", "B", "s")}; F["length"] = float(f["length"]); self.frames[k] = F
                self._builtOld.setdefault(k, []).append(dict(cp=np.array(d["curves"][k], float), frames={a: (v.copy() if isinstance(v, np.ndarray) else v) for a, v in F.items()}))
            self._autoMarkers = False; self.mode = d["mode"]; self.override = {(p, m, int(k)): np.array(xy, float) for p, m, k, xy in d["over"]}
            self.measChanged = int(d.get("mv", 1)) != self.MEAS_VER                  # 前の測り方の版で保存した症例: 径を測り直す（画面で知らせる）
            if d["prof"] and not self.measChanged: self._profGiven = (d["path"], self.mode, _unpack(d["prof"]))
            self.markers = [dict(m) for m in d["markers"]]; self.baseS = d["base"]; self.entries = [dict(e) for e in d["entries"]]
            if d["plan"]:
                self.plan = dict(d["plan"])
                if self.plan.get("adj"): self.plan["adj"] = [tuple(a) for a in self.plan["adj"]]
                self._planAuto = dict(self.plan) if d["planAuto"] else None
            self.curS = float(d["cur"]); self.selectPath(d["path"], status); self.sharedLen = float(d["shared"])
            if not d["user"]: self._autoSig = self._stateSig()
            self.adoptMeasures()
            if d["plan"] and not d["planAuto"]:
                try: self.planDraw()
                except Exception: _err("restore plan")
            self.setRotation(float(d["rot"])); self.setPosition(float(d["cur"])); self._listsChanged(); self.storedUI = d.get("ui") or {}; return True
        except Exception: n.SetAttribute("SA.bad", "1"); raise

    def adoptMeasures(self):
        """症例に残っていた手動計測を、一覧・出力・番号につなぎ直す（前の版で保存した症例でも）。→ つないだ数"""
        if getattr(self, "study", None) is not None: return 0
        have = self.measureNodes(); old = self.__dict__.setdefault("_oldMeas", set()); k = 0
        for n in slicer.util.getNodesByClass("vtkMRMLMarkupsNode"):
            if not n.GetAttribute("SA.measure") or any(n is m for m in have): continue
            self._watchMeasure(n); self._measureViews(n); have.append(n); old.add(n.GetID()); k += 1
            if n.GetDisplayNode() is not None: n.GetDisplayNode().SetVisibility(True)
        if k: self._listsChanged()
        return k

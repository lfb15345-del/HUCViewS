# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 性能の自動調整（GPU なしの PC でも、なめらかさ優先）・性能の記録（この PC と NAS）
CardiacViewLogic の一部（PerfMixin）。元の CardiacView.py の中身をそのまま移したもの。"""
from .common import *


class PerfMixin:
    # ---------------------------------------------------------------- 性能の自動調整（GPU なしの PC でも、なめらかさ優先）
    PERF_TARGET_MS = 30.0          # 回転 1 コマの目標（約 33fps）
    VR_STILL_MAX_MS = 400.0        # 止まった時は最高画質（心内の細かい構造）。1 コマ 0.4 秒を超える PC だけ一段下げる
    VR_STEPS = ((1, 1.0), (1, 2.0), (1, 4.0), (2, 2.0))     # VR の光の刻み（Slicer の画質・倍率）: 1 画素に 1 点・2 点・4 点・10 点
    VR_MOVE_MS, VR_SLOW_MS, VR_EASY_MS = 17.0, 22.0, 9.0      # VR を動かす間の、GPU が描く時間: 目あて・これより遅ければ粗く・これより速ければ細かく（ほかに、マウスと画面の処理が 1 コマ 10 ms ほどかかる → 合わせて 1 秒に 30 コマ以上）

    def _frameMs(self, n=6):
        v = self._view(); rw = v.renderWindow(); cam = self._camera().GetCamera()
        def done():
            try: rw.WaitForCompletion()                    # GPU が描き終わるまで待ってから計る
            except Exception: rw.GetPixelData(0, 0, 0, 0, 1)
        rw.Render(); done(); t = time.time()
        for _ in range(n): cam.Azimuth(4); rw.Render(); done()
        dt = (time.time() - t) / n
        for _ in range(n): cam.Azimuth(-4)
        rw.Render()
        return dt * 1000.0

    def tunePerformance(self, status=lambda m: None):
        """このPCの描画の速さを測って、重い効果を切る・メッシュを間引く（結果は self.perf とログに残す）"""
        v = self._view(); rw = v.renderWindow(); ren = rw.GetRenderers().GetFirstRenderer()
        perf = {}; self._tuneLater = bool(getattr(self, "vrOn", False))            # VR を出している時は、面の速さは測れない（隠れた面を間引いても VR は速くならない）→ 面を出した時に
        try:
            cap = rw.ReportCapabilities() or ""
            perf["gpu"] = next((l.split(":", 1)[1].strip() for l in cap.splitlines() if "renderer string" in l), "?")
        except Exception: perf["gpu"] = "?"
        try:
            st = qt.QSettings()                                 # PC の機種は 1 日 1 回だけ記録（GPU 載せ替えの判断用）
            if st.value("HUCViewS/pcInfoDay") != time.strftime("%Y%m%d"):
                gi = self._gpuInfo(); perf["pc"] = gi.get("pc"); perf["nvidia"] = gi.get("nvidia"); st.setValue("HUCViewS/pcInfoDay", time.strftime("%Y%m%d"))
        except Exception: pass
        if self._tuneLater: self.perf = {**getattr(self, "perf", {}), **perf}; self._perfLog(perf); return self.perf
        ms = self._frameMs(); perf["surf_ms_start"] = round(ms, 1); steps = []
        if ms > self.PERF_TARGET_MS and ren.GetUseSSAO():
            ren.SetUseSSAO(False); ms = self._frameMs(); steps.append("SSAO off")
        if ms > self.PERF_TARGET_MS and ren.GetUseDepthPeeling():
            ren.SetUseDepthPeeling(False)
            try: self._viewNode().SetUseDepthPeeling(False)
            except Exception: pass
            ms = self._frameMs(); steps.append("depth peeling off")
        k = 0
        while ms > self.PERF_TARGET_MS and k < 3:                     # メッシュを半分ずつ間引く（最大 3 回 = 1/8）
            for name, n in self.layerModels.items():
                if not n or n.GetPolyData() is None or n.GetPolyData().GetNumberOfPolys() < 60000: continue
                dec = vtk.vtkQuadricDecimation(); dec.SetInputData(n.GetPolyData()); dec.SetTargetReduction(0.5); dec.Update()
                if name in self.AORTA_LAYERS:                                     # 点の種類（内膜・膜など）は間引くと落ちる → 前の面のいちばん近い点から写す
                    dec = self._keepAortaClass(n.GetPolyData(), dec)
                nm = vtk.vtkPolyDataNormals(); nm.SetInputConnection(dec.GetOutputPort()); nm.SplittingOff(); nm.ConsistencyOn(); nm.AutoOrientNormalsOff(); nm.Update()
                pd = vtk.vtkPolyData(); pd.DeepCopy(nm.GetOutput())
                n.SetAndObservePolyData(pd)
            if self.layerModels.get("心臓壁") is not None:
                try: self.colorWallEpiEndo()
                except Exception: pass
            k += 1; ms = self._frameMs(); steps.append(f"mesh 1/{2 ** k}")
        if k:                                                                 # 間引くと面の点の色の配列が落ちる → 心腔の血液の面（左房・左室・右房・右室の色）を塗り直す
            try: self._styleAorta()
            except Exception as e: print("aorta style:", e)
            try: self._colorChambersLR()                                      # （前は遅い PC で 3D を作った直後、4 部屋の色分けが消えていた。開き直すと戻った）
            except Exception as e: print("chambers LR:", e)
        perf["surf_ms"] = round(ms, 1); perf["steps"] = steps
        self.perf = perf
        self._perfLog(perf)
        print("性能:", perf)
        status(f"描画の速さ: 1コマ {perf['surf_ms']:.0f} ms" + (f"（自動で軽くしました: {', '.join(steps)}）" if steps else ""))
        return perf

    def _gpuInfo(self):
        """GPU の名前とメモリ（NVIDIA なら nvidia-smi）。診断用"""
        info = {}
        try:
            cap = self._view().renderWindow().ReportCapabilities() or ""
            info["gl"] = next((l.split(":", 1)[1].strip() for l in cap.splitlines() if "renderer string" in l), "?")
        except Exception: info["gl"] = "?"
        import sys, subprocess, platform
        win = sys.platform == "win32"; kw = {"creationflags": 0x08000000} if win else {}
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], capture_output=True, timeout=5, **kw)
            if r.returncode == 0: info["nvidia"] = r.stdout.decode("utf-8", "replace").strip()
        except Exception: pass
        try:                                                   # PC の機種・CPU・メモリ（GPU を載せ替えられるかの判断用）
            if win:
                ps = ("$c=Get-CimInstance Win32_ComputerSystem; $p=Get-CimInstance Win32_Processor | Select-Object -First 1; "
                      "Write-Output ($c.Manufacturer + ' | ' + $c.Model + ' | ' + $p.Name + ' | RAM ' + [math]::Round($c.TotalPhysicalMemory/1GB) + 'GB')")
                r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=10, **kw)
                if r.returncode == 0: info["pc"] = r.stdout.decode("utf-8", "replace").strip()
            elif sys.platform == "darwin":
                q = lambda k: subprocess.run(["sysctl", "-n", k], capture_output=True, timeout=5).stdout.decode().strip()
                info["pc"] = f"Apple | {q('hw.model')} | {q('machdep.cpu.brand_string')} | RAM {round(int(q('hw.memsize') or 0) / 2**30)}GB"
            else:
                info["pc"] = f"{platform.system()} | {platform.machine()} | {platform.processor()}"
        except Exception: pass
        return info

    def _installPerfMon(self):
        """実際に使っている時の 1 コマの速さを場面別に数えて、2 分ごとに性能ログへ（患者情報なし: 時間と設定だけ）。
        医局 PC で何が重いかを離れた所から確かめるため"""
        try:
            rw = self._view().renderWindow()
            reg = getattr(slicer, "_cvPerf", None)
            if reg and reg.get("rw") is rw: return
            if reg:
                for t in reg.get("tags", []):
                    try: reg["rw"].RemoveObserver(t)
                    except Exception: pass
                try: reg["timer"].stop()
                except Exception: pass
            st = {"rw": rw, "last": None, "t0": None, "b": {}, "pace": {"n": 0, "s": []}}
            def start(c=None, e=None): st["t0"] = time.perf_counter()
            def end(c=None, e=None):
                t = time.perf_counter(); L = _cvCur()
                if L is None: return
                key = ("VR" if getattr(L, "vrOn", False) else "面") + "/" + str(getattr(L, "layoutKind", "3d")) + ("/切断" if L.cutAxis is not None else "")
                b = st["b"].setdefault(key, {"gap": [], "cpu": []})
                if st["last"] is not None and t - st["last"] < 1.0 and len(b["gap"]) < 5000: b["gap"].append((t - st["last"]) * 1000)
                if st["t0"] is not None and len(b["cpu"]) < 5000: b["cpu"].append((t - st["t0"]) * 1000)
                try: L._vrPace(rw, st["t0"], st["pace"])
                except Exception as ex: print("VR pace:", ex)
                st["last"] = t
            st["tags"] = [rw.AddObserver(vtk.vtkCommand.StartEvent, start), rw.AddObserver(vtk.vtkCommand.EndEvent, end)]
            def flush():
                L = _cvCur()
                if L is None or not st["b"]: return
                out = {}
                for k, b in st["b"].items():
                    g = sorted(b["gap"]); cp = sorted(b["cpu"])
                    if len(g) < 10: continue
                    out[k] = dict(n=len(g), gap_med=round(g[len(g) // 2], 1), gap_p90=round(g[int(len(g) * 0.9)], 1),
                                  cpu_med=round(cp[len(cp) // 2], 1) if cp else None, cpu_max=round(cp[-1], 1) if cp else None)
                st["b"] = {}
                if not out: return
                vn = L._viewNode()
                rec = {"kind": "操作中のコマ時間(ms)", "scenes": out, "q": vn.GetVolumeRenderingQuality(), "os": vn.GetVolumeRenderingOversamplingFactor(),
                       "isd": getattr(L, "vrFastISD", None), "down": getattr(L, "vrDownUsed", None),
                       "ssao": bool(rw.GetRenderers().GetFirstRenderer().GetUseSSAO()), "size": list(rw.GetSize())}
                L._perfLog(rec)
            tm = qt.QTimer(); tm.setInterval(120000); tm.connect("timeout()", flush); tm.start()
            st["timer"] = tm; st["flush"] = flush
            slicer._cvPerf = st
        except Exception as e: print("perf mon:", e)

    def _perfLog(self, rec):
        """性能の記録（患者情報なし: GPU 名・描画時間だけ）。PC の中と、届けば NAS の logs にも残す（離れた所から調整できるように）"""
        import json
        pc = os.environ.get("COMPUTERNAME") or __import__("socket").gethostname()
        rec = dict(rec)                                                      # 呼んだ側の dict（self.perf など）は書き換えない
        if appVer(): rec.setdefault("ver", appVer())                          # どの版の記録か（更新が届いたかを離れた所から確かめる）
        line = time.strftime("%Y-%m-%d %H:%M ") + pc + " " + json.dumps(rec, ensure_ascii=False) + "\n"
        home = os.path.expanduser("~")
        for d in (home, self._nasLogDir()):
            if not d: continue
            t0 = time.time()
            try:
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "HUCViewS_performance.txt" if d == home else f"{pc}_performance.txt"), "a", encoding="utf-8") as f: f.write(line)
                if d != home and time.time() - t0 > 2.0: slicer._cvNasLog = (time.time(), None)      # 書くのに時間のかかる NAS は、しばらく休む（画面を止めない）
            except Exception:
                if d != home: slicer._cvNasLog = (time.time(), None)

    NAS_RETRY_S = 1800.0     # NAS に届かなかった・遅かった時、次に確かめるまでの時間（秒）

    def _nasLogDir(self):
        """性能の記録を置く NAS のフォルダ（届く時だけ）。届かない NAS の確かめは数秒〜数十秒戻らない（その間、画面が止まる）ので、
        結果を 30 分覚えておく（前は 2 分ごとの記録のたびに確かめていて、NAS の無い所で使うと 2 分おきに止まった）"""
        try:
            hv = os.environ.get("HEARTVIEW_HOME")
            if not hv: return None
            st = getattr(slicer, "_cvNasLog", None)
            if st and 0 <= time.time() - st[0] < self.NAS_RETRY_S: return st[1]
            src = None
            for enc in ("utf-8-sig", "cp932"):                               # 起動時の更新（heartview_start.py）と同じ読み方
                try: src = open(os.path.join(os.path.dirname(hv), "update_source.txt"), encoding=enc).read().strip(); break
                except Exception: pass
            d = None
            if src and not src.lower().startswith(("http://", "https://")):   # ネット（GitHub）から更新する PC には NAS が無い
                t0 = time.time(); ok = os.path.isdir(src); dt = time.time() - t0
                if dt > 2.0: print(f"[CardiacView] NAS の確かめに {dt:.0f} 秒かかりました（届く: {ok}）。しばらく確かめ直しません")
                d = os.path.join(src, "logs") if ok else None
            slicer._cvNasLog = (time.time(), d)
            return d
        except Exception: return None

    WEAK_GPU = ("T400", "T600", "T1000", "P400", "P600", "P620", "P1000", "GT 7", "GT 10", "MX", "UHD", "IRIS", "QUADRO K", "LLVMPIPE", "BASIC RENDER")

    @classmethod
    def _weakGpuName(cls, name):
        """GPU の名前が「弱い」の一覧に当たるか。型番（T600・P400 など）は、前後が英数字でない時だけ当たりとする
        （前は部分一致で、「P400」が Quadro P4000 に、「P600」が P6000 に当たって、強い GPU を弱いと決めていた）"""
        name = (name or "").upper()
        for k in cls.WEAK_GPU:
            if re.fullmatch(r"[TP]\d+", k):
                if re.search(r"(?<![A-Z0-9])" + k + r"(?!\d)", name): return True
            elif k in name: return True
        return False

    def _glName(self):
        """いま 3D を描いている GPU の名前（大文字）。PC に NVIDIA があっても、画面は CPU の内蔵 GPU で描いていることがある（ws で実際にあった）ので、nvidia-smi ではなく OpenGL に聞く"""
        n = getattr(slicer, "_cvGL", None)
        if not n:
            try: cap = self._view().renderWindow().ReportCapabilities() or ""; n = next((l.split(":", 1)[1].strip().upper() for l in cap.splitlines() if "renderer string" in l), "")
            except Exception: n = ""
            slicer._cvGL = n
        return n

    def _vrDownFactor(self):
        """VR の格子の粗さ（1 = 細かい、2 = 粗い）。描いている GPU が弱い（内蔵・4GB 以下など）PC は 2。GPU ごとに覚える"""
        gl = self._glName(); st = qt.QSettings(); key = "HUCViewS/vrDown2_" + (re.sub(r"[^A-Z0-9]+", "_", gl)[:60] or "x"); v = st.value(key)
        if v:
            try: f, self._nvMemMB = (int(x) for x in str(v).split("/")); return max(1, f)
            except Exception: pass
        mem = 0
        if "NVIDIA" in gl or "GEFORCE" in gl or "QUADRO" in gl:
            try: mem = int(re.search(r"(\d+)\s*MIB", (self._gpuInfo().get("nvidia") or "").upper()).group(1))
            except Exception: pass
        weak = self._weakGpuName(gl) or ("INTEL" in gl and "ARC" not in gl) or 0 < mem <= 4096
        self._nvMemMB = mem; f = 2 if weak else 1; st.setValue(key, f"{f}/{mem}"); self._vrDownKey = key; return f

    CINE_MOVE_MS, CINE_STILL_MS = 16.0, 250.0

    def _tuneCine(self):
        """光の影つきの描き方（強い NVIDIA）の画質を、今の画面の大きさで決める: 動かす間は 1 コマ 16 ms、止まった時は 0.25 秒まで。測るのは 0.4 秒ほど。画面の大きさが変わった時だけ測り直す"""
        key = (tuple(self._view().renderWindow().GetSize()), int(np.prod(self.vrNode.GetImageData().GetDimensions()) / 3e7))
        vn = self._viewNode(); vn.SetVolumeRenderingOversamplingFactor(1.0); self.vrStillQ, self.vrOversample = 1, 1.0; got = self.__dict__.setdefault("_cineTune", {}).get(key)
        if got is not None: self.vrFastISD, self._vrRays = got; self._vrFast(False); return     # 同じ画面の大きさ・同じくらいの細かさなら、測り直さない
        self.vrFastISD, self._vrRays = 1.0, 1
        self._vrFast(True); t0 = time.time(); t, u = self._frameMs(1), 1e9
        while time.time() - t0 < 0.35 and t < 0.85 * u: u, t = t, min(t, self._frameMs(2))      # GPU は、休んでいる間は遅い（はじめの 0.2 秒は 5 倍かかることがある）→ 速くならなくなるまで測る
        self.vrFastISD = float(np.clip(np.ceil(2.0 * np.sqrt(t / self.CINE_MOVE_MS) - 0.2) / 2.0, 1.0, 4.0))
        self._vrFast(False); t1 = self._frameMs(1); self._vrRays = 4 if 4 * t1 <= self.CINE_STILL_MS else 2 if 2 * t1 <= self.CINE_STILL_MS else 1; self._cineTune[key] = (self.vrFastISD, self._vrRays); self._vrFast(False)
        rec = dict(vr_move_ms=round(t, 1), vr_still1_ms=round(t1, 1), vr_rays=self._vrRays, vr_fast_isd=self.vrFastISD, vr_still="cine", vr_win="x".join(str(v) for v in self._view().renderWindow().GetSize()))
        perf = getattr(self, "perf", {}); perf.update(rec); self.perf = perf; self._perfLog(rec); print("VR 性能（影つき）:", rec)

    def _vrPick(self):
        """測った速さ（_tuneVR の表）から、**いまの画面の大きさ**での、止まった時の画質と動かす間の粗さを決める。描く時間は画面の面積に比例する。
        前は測った時の大きさのまま使っていたので、全画面（F11）や 4K の画面に広げると、動かす間が 20 コマ/秒を切り、止まった絵も何倍も待った"""
        T = getattr(self, "_vrMs", None)
        if T is None or getattr(self, "_vrCineOn", False): return
        W, H = self._view().renderWindow().GetSize(); px = max(1, int(W) * int(H))
        if T.get("now") == px or min(W, H) < 20: return
        ms = [x * px / T["px"] for x in T["ms"]]; i = max([0] + [k for k, x in enumerate(ms) if x <= self.VR_STILL_MAX_MS]); q, osf = self.VR_STEPS[i]
        mv = ms[min(len(ms) - 1, self.VR_STEPS.index((1, osf)))]                         # 動かす間も、光の刻みは止まった時と同じ（変えると明るさが変わって見える）
        up = lambda x: float(np.clip(np.ceil(4.0 * x - 0.2) / 4.0, 1.0, 4.0))
        self.vrStillQ, self.vrOversample = q, osf; T["base"] = up(np.sqrt(mv / self.VR_MOVE_MS)); self.vrFastISD = T["live"].get(px) or T["base"]
        self._vrStillISD = up(np.sqrt(ms[0] / 1000.0)) if ms[0] > 1000.0 else 1.0         # いちばん粗い刻みでも 1 秒を超える PC（2 秒で Windows が GPU をリセットする）だけ、止まった時も点を粗く
        T["now"] = px; vn = self._viewNode()
        if abs(vn.GetVolumeRenderingOversamplingFactor() - osf) > 1e-6: vn.SetVolumeRenderingOversamplingFactor(osf)

    def _vrPace(self, rw, t0, P):
        """動かしている間に、実際にかかった時間を、はじめは 4 コマに 1 回・落ち着いたら 16 コマに 1 回測って（GPU が描き終わるまで待つ）、遅ければ粗く・余れば元の細かさへ戻す（拡大・中に入る・骨などで重さが変わるため）。
        決めた粗さは、その画面の大きさの間おぼえておく"""
        T = getattr(self, "_vrMs", None)
        if T is None or t0 is None or not getattr(self, "_vrMoving", False) or not getattr(self, "vrOn", False) or getattr(self, "on4D", False) or getattr(self, "_vrCineOn", False): P["n"], P["s"] = 0, []; return
        P["n"] += 1; k = P["n"] % 4; busy = P["n"] <= 24 or len(P["s"]) < 2 or P["s"][-1] > self.VR_SLOW_MS
        if k not in (3, 0) or not (busy or (P["n"] - 1) % 16 >= 12): return               # 待つ分だけ遅くなるので、落ち着いたら減らす（遅い 1 コマを見つけたら、続けて確かめる）
        rw.WaitForCompletion()
        if k == 3: return                                                                # 前のコマの残りを片づけてから、次の 1 コマを測る
        s = P["s"] = (P["s"] + [(time.perf_counter() - t0) * 1000.0])[-3:]; isd = float(self.vrFastISD)
        if len(s) >= 2 and min(s[-2:]) > self.VR_SLOW_MS: f = np.sqrt(min(s[-2:]) / self.VR_MOVE_MS)
        elif len(s) == 3 and max(s) < self.VR_EASY_MS and isd > T["base"]: f = np.sqrt(max(s) / 15.0)
        else: return
        new = float(np.clip(np.ceil(4.0 * isd * f - 0.2) / 4.0, T["base"], 4.0)); P["s"] = []
        if abs(new - isd) > 1e-3: self.vrFastISD = new; T["live"][T.get("now")] = new; self._vrFast(True)

    def _tuneVR(self):
        """VR の止まった時の画質を、この PC で安全に決める。光の刻みを、粗い方から順に細かくして 1 コマを測り、遅すぎたらそこで止める（2 秒を超えると Windows が GPU をリセットして強制終了するため）。
        測った時間と画面の大きさを、GPU と格子の細かさごとに覚えて、次回からは測らない（画質は _vrPick が、その時の画面の大きさで決める）"""
        if getattr(self, "_vrCineOn", False): return self._tuneCine()
        vn = self._viewNode(); st = qt.QSettings(); gl = re.sub(r"[^A-Z0-9]+", "_", self._glName())[:40]; mv = int(np.prod(self.vrNode.GetImageData().GetDimensions()) / 1e6) if getattr(self, "vrNode", None) is not None and self.vrNode.GetImageData() is not None else 0
        key = f"HUCViewS/vrTune5_{gl}_{'S' if mv < 15 else ('M' if mv < 50 else 'L')}"; tab = self.__dict__.setdefault("_vrTabs", {}); W, H = self._view().renderWindow().GetSize()
        try: vn.SetExpectedFPS(20.0)
        except Exception: pass
        m = self._vrMapper()
        def still(q, osf):
            vn.SetVolumeRenderingOversamplingFactor(osf); vn.SetVolumeRenderingQuality(q)
            if m is not None: m.AutoAdjustSampleDistancesOff(); m.SetImageSampleDistance(1.0)
        def use(T): T["now"] = None; self._vrMs = tab[key] = T; self._vrPick(); still(self.vrStillQ, self.vrOversample); self._vrFast(False)
        if key in tab: use(tab[key]); return
        try:
            f = [float(x) for x in str(st.value(key) or "").split(",")]
            if len(f) >= 2 and f[0] > 400 and min(f[1:]) > 0: use(dict(px=f[0], ms=f[1:5], live={})); return
        except Exception: pass
        rec = dict(self._gpuInfo()); still(1, 1.0); tn = self._frameMs(1); rec["vr_normal_ms"] = round(tn, 1); last = tn; ms = [max(tn, 0.1)]      # 「標準」（1 画素に 1 点）から
        for (q2, o2), k in zip(self.VR_STEPS[1:], (2.0, 2.0, 2.5)):                        # 1 画素に 2 点 → 4 点 → 10 点。次の見込み（前の k 倍）が上限を超えるなら試さない
            if last * k > self.VR_STILL_MAX_MS: break
            still(q2, o2); last = self._frameMs(1); rec[f"vr_{int(o2) if q2 == 1 else 10}x_ms"] = round(last, 1)
            ms.append(max(last, 0.1))
            if last > self.VR_STILL_MAX_MS: break
        use(dict(px=float(max(1, W * H)), ms=ms, live={}))
        rec["vr_still"] = "max" if self.vrStillQ == 2 else f"normal x{self.vrOversample:.0f}"; rec["vr_fast_isd"] = self.vrFastISD; rec["vr_down"] = int(getattr(self, "vrDownUsed", 1) or 1); rec["vr_mvox"] = mv; rec["vr_win"] = f"{W}x{H}"
        if tn > 400 and rec["vr_down"] == 1 and getattr(self, "_vrDownKey", None): st.setValue(self._vrDownKey, f"2/{getattr(self, '_nvMemMB', 0)}"); rec["next"] = "次の VR から粗い格子に"       # それでも重い PC は次回から粗くする
        if W * H > 400: st.setValue(key, ",".join(f"{x:.1f}" for x in [W * H] + ms))
        perf = getattr(self, "perf", {}); perf.update(rec); self.perf = perf
        self._perfLog(rec); print("VR 性能:", rec)

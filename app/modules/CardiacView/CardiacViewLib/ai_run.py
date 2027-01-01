# -*- coding: utf-8 -*-
"""AI（TotalSegmentator）を、計算の中身は変えずに、無駄だけ省いて動かす（版 28。Slicer とは別のプロセスで動く）
使い方: PythonSlicer ai_run.py <全身の結果の置き場所.nii> <TotalSegmentator と同じ引数…>
省くもの:
 1. 心腔の AI（heartchambers_highres）が最初にもう一度する「全身 3 mm の AI」。直前の全身の AI の結果を使う（心臓のまわりを切り出す場所を決めるためだけのもの）
 2. AI のたびに PyTorch を何回も読み込む子プロセス（前処理・書き出し）。同じ関数を 1 つの中で順に呼ぶ
 3. モデルの読み込みの繰り返し。全身のモデルのファイルには学習の記録（4000 回分）が入っていて、PyTorch が値を 1 つ読むごとに「許可された型」の一覧を作り直す（48 万回・約 10 秒）
 4. 学習用の部品（使わない物まで全部）の読み込み。使う 1 つだけを読む
どれも、うまくいかない時は元の方法で計算する"""
import os
import sys


def pickLabels(src, img):
    """全身の結果 src（nibabel）を、img と同じ格子に（いちばん近い画素の値。範囲の外は 0）。軸の向きが違う時は ValueError"""
    import numpy as np, nibabel as nib
    M = np.linalg.inv(src.affine) @ img.affine; D = np.diag(M)[:3]
    if np.abs(M[:3, :3] - np.diag(D)).max() > 1e-3 or np.any(D <= 0): raise ValueError("axes")
    lab = np.asanyarray(src.dataobj); idx = []; ok = []
    for a in range(3):
        i = np.rint(np.arange(img.shape[a]) * D[a] + M[a, 3]).astype(int); g = (i >= 0) & (i < lab.shape[a])
        if g.mean() < 0.9: raise ValueError("range")                                    # 別の CT の結果
        idx.append(np.clip(i, 0, lab.shape[a] - 1)); ok.append(g)
    out = lab[np.ix_(*idx)].astype(np.uint8); out *= (ok[0][:, None, None] & ok[1][None, :, None] & ok[2][None, None, :]).astype(np.uint8)
    return nib.Nifti1Image(out, img.affine)


def patchRough(cache):
    """心腔の AI の「全身 3 mm の AI」を、直前の結果で置き換える"""
    import totalsegmentator.python_api as A, totalsegmentator.nnunet as N
    for mod in [m for m in (N, A) if hasattr(m, "nnUNet_predict_image")]:                # 版によって、使う時に読み込む作りと最初に読み込む作りがある
        orig = mod.nnUNet_predict_image

        def rough(file_in, file_out, task_id, *a, orig=orig, **k):
            if task_id == 297 and k.get("task_name") == "total" and file_out is None:
                try:
                    import nibabel as nib
                    img = file_in if hasattr(file_in, "affine") else nib.load(str(file_in))
                    seg = pickLabels(nib.load(cache), img); print("HUCViewS: reuse total", flush=True)
                    return seg, img, None
                except Exception as e: print("HUCViewS: reuse failed:", type(e).__name__, e, flush=True)
            return orig(file_in, file_out, task_id, *a, **k)
        mod.nnUNet_predict_image = rough


def patchSequential():
    """前処理・書き出しの子プロセス（それぞれが PyTorch を読み込み直す）を使わず、同じ関数を順に呼ぶ"""
    from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor as P
    par = P.predict_from_files; seq = getattr(P, "predict_from_files_sequential", None)
    if seq is None: return

    def run(self, src, out, save_probabilities=False, overwrite=True, num_processes_preprocessing=1, num_processes_segmentation_export=1, folder_with_segs_from_prev_stage=None, num_parts=1, part_id=0):
        if num_parts == 1 and folder_with_segs_from_prev_stage is None and not save_probabilities:
            try: return seq(self, src, out, save_probabilities, overwrite, None)
            except Exception as e: print("HUCViewS: sequential failed:", type(e).__name__, e, flush=True)
        return par(self, src, out, save_probabilities=save_probabilities, overwrite=overwrite, num_processes_preprocessing=num_processes_preprocessing,
                   num_processes_segmentation_export=num_processes_segmentation_export, folder_with_segs_from_prev_stage=folder_with_segs_from_prev_stage, num_parts=num_parts, part_id=part_id)
    P.predict_from_files = run


def patchLoad():
    """「許可された型」の一覧を、変わった時だけ作り直す（型の確かめそのものは PyTorch のまま。安全の設定は緩めない）"""
    import torch._weights_only_unpickler as U
    make = U._get_user_allowed_globals; memo = {}

    def allowed():
        s = U._marked_safe_globals_set
        if memo.get("set") is not s or memo["n"] != len(s): memo.update(set=s, n=len(s), out=make())
        return memo["out"]
    U._get_user_allowed_globals = allowed


def patchTrainer():
    """モデルの作りの名前（nnUNetTrainer…）から、それが書いてあるファイルだけを読み込む"""
    import importlib, re, nnunetv2, nnunetv2.inference.predict_from_raw_data as Q
    base = nnunetv2.__path__[0]

    def wrap(orig, at):
        def find(*a, **k):
            try:
                name = a[at]
                for d, _, fs in os.walk(os.path.join(base, "training", "nnUNetTrainer")):
                    for f in fs:
                        if not f.endswith(".py"): continue
                        with open(os.path.join(d, f), encoding="utf-8", errors="replace") as h: txt = h.read()
                        if re.search(r"^class " + re.escape(name) + r"\b", txt, re.M):
                            return getattr(importlib.import_module("nnunetv2." + os.path.relpath(os.path.join(d, f[:-3]), base).replace(os.sep, ".")), name)
            except Exception as e: print("HUCViewS: trainer failed:", type(e).__name__, e, flush=True)
            return orig(*a, **k)
        return find
    for nm, at in (("recursive_find_trainer_class_by_name", 0), ("recursive_find_python_class", 1)):   # nnU-Net の版によって名前が違う
        if hasattr(Q, nm): setattr(Q, nm, wrap(getattr(Q, nm), at))


def main():
    cache = sys.argv[1]; args = sys.argv[2:]; opt = lambda *n: next((args[i + 1] for i, a in enumerate(args[:-1]) if a in n), None)
    task = opt("--task", "-ta") or "total"
    for f in ([lambda: patchRough(cache)] if task == "heartchambers_highres" and os.path.isfile(cache) else []) + [patchSequential, patchLoad, patchTrainer]:
        try: f()
        except Exception as e: print("HUCViewS: patch failed:", type(e).__name__, e, flush=True)
    n = int(os.environ.get("HUCV_THREADS", "0") or 0)
    if n > 0:                                                                          # 試験用: CPU の同時に動かす数を決める
        import torch
        st = torch.set_num_threads; torch.set_num_threads = lambda k: st(min(k, n))
    from totalsegmentator.bin.TotalSegmentator import main as ts
    sys.argv = ["TotalSegmentator"] + args; ts()
    if task == "total" and "--ml" in args:                                              # 次の心腔の AI のために残す（使ったら HUCViewS が消す）
        try:
            import shutil
            o = str(opt("-o")); f = o if os.path.isfile(o) else o + ".nii"
            if os.path.isfile(f): shutil.copyfile(f, cache)
        except Exception as e: print("HUCViewS: keep failed:", type(e).__name__, e, flush=True)


if __name__ == "__main__": main()

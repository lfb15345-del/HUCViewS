# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: 血管・心臓の「中を進む」道すじの計算と、カメラの向きの計算（numpy と scipy だけ。Slicer なしで試験できる）
道すじは、臓器のラベル（AI）と CT の濃さから、血液の通り道の真ん中を結んだもの。解剖の判断はしない（偽腔・真腔のどちらを通るかは決めていない: 始まりからつながっている、いちばん広い所を通る）"""
import numpy as np

_OFF = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1) if (a, b, c) > (0, 0, 0)]


def route(lab, C, h, stages, level, myo, maxNodes=450000):
    """血液の通り道の真ん中を、stages の順に結ぶ。lab: 臓器の番号（z,y,x・h mm の格子）/ C: 同じ格子の CT 値 / stages: [臓器の番号] を通る順に / level: {番号: 造影の濃さ} / myo: 心筋の HU
    → dict(P=道の点（mm・z,y,x。1 mm おき）, stage=何番目の臓器か, r=まわりの壁までの距離 mm）。作れない時は None"""
    from scipy import ndimage
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra, connected_components
    lab = np.asarray(lab); st = np.full(lab.shape, -1, np.int8)
    for i, q in enumerate(stages): st[lab == q] = i
    w = np.nonzero(st >= 0)
    if len(w[0]) < 30: return None
    lo = [max(0, int(a.min()) - 1) for a in w]; hi = [int(a.max()) + 2 for a in w]; sl = tuple(slice(a, b) for a, b in zip(lo, hi)); st = st[sl]; C = np.asarray(C)[sl]; f = 1
    while (st >= 0).sum() / f ** 3 > maxNodes: f += 1
    lum = np.zeros(st.shape, bool)
    for i, q in enumerate(stages):                                                       # 血液の所だけ（血栓・壁を通らない）
        m = st == i; b = level.get(q)
        if not m.any(): continue
        e = ndimage.binary_erosion(m, iterations=1); hi_ = None if b is None or not e.any() else max(b + 500.0, float(np.percentile(C[e], 90)) + 300.0)      # これより濃い所は金属・石灰（濃い造影剤が流れ込む大静脈は、その濃さより上だけ）
        if b is not None and b - myo > 60.0: v = m & (C > myo + 0.45 * (b - myo))
        elif b is not None and b > 75.0:                                                 # 造影が薄い: 1 画素ずつはざらつきで決まらないので、まわりとならした値で、血栓（45 HU ほど）・心筋との真ん中より濃い所
            k = m.astype(np.float32); t = ndimage.gaussian_filter(np.where(m, C, 0.0).astype(np.float32), 1.5) / np.maximum(ndimage.gaussian_filter(k, 1.5), 1e-3); v = m & (t > max(0.5 * (b + 45.0), 0.5 * (b + myo) if b - myo > 20.0 else 0.0))
        else: v = e                                                                      # 造影なし: ラベルの内側
        lum |= v if hi_ is None else v & (C < hi_)
    d = ndimage.distance_transform_edt(np.pad(lum, 1))[1:-1, 1:-1, 1:-1].astype(np.float32) * h
    near = [ndimage.distance_transform_edt(st != i) * h if (st == i).any() else None for i in range(len(stages))]      # となりの臓器とのラベルのすき間（弁の所など。7 mm まで）は、渡れるようにする
    for i in range(len(stages) - 1):
        if near[i] is not None and near[i + 1] is not None: st[(st < 0) & (near[i] + near[i + 1] <= 7.0 + h)] = i
    if f > 1: q = (slice(f // 2, None, f),) * 3; st, lum, d = st[q], lum[q], d[q]; h = h * f
    ok = st >= 0; idx = np.full(st.shape, -1, np.int64); n = int(ok.sum()); idx[ok] = np.arange(n); D, S, L = d[ok], st[ok], lum[ok]; A, B, W = [], [], []
    for o in _OFF:
        a = tuple(slice(max(0, -v), m - max(0, v)) for v, m in zip(o, st.shape)); b = tuple(slice(max(0, v), m - max(0, -v)) for v, m in zip(o, st.shape)); i, j = idx[a].ravel(), idx[b].ravel(); k = (i >= 0) & (j >= 0) & (np.abs(st[a].ravel() - st[b].ravel()) <= 1)      # 順番を飛ばしてつながない（上大静脈と右肺動脈はくっついている: 壁を抜けて右心を通らない道になった）
        A.append(i[k]); B.append(j[k]); W.append(np.full(int(k.sum()), h * float(np.sqrt(sum(v * v for v in o))), np.float64))
    A, B, W = np.concatenate(A), np.concatenate(B), np.concatenate(W); G = lambda c: coo_matrix((W * 0.5 * (c[A] + c[B]), (A, B)), shape=(n, n)).tocsr()
    plain = G(np.where(L, 1.0, 4.0)); part = connected_components(plain, directed=False)[1]

    def far(dist, stage, least):
        for m in (least, 0.6 * least, 1.5, 0.0):                                         # 広い所の中から、いちばん遠い点（細い枝の先・ラベルのふちへ行かない）
            q = np.nonzero((S == stage) & np.isfinite(dist) & L & (D >= m))[0]
            if len(q): return int(q[np.argmax(dist[q])])
        return None
    best = None; pl = part[L]; big = np.bincount(pl) if len(pl) else np.zeros(0, int)
    for k in np.argsort(big)[::-1][:4]:                                                  # つながっていない時: 通れる臓器が多い方、同じなら長い方（大動脈が左室とつながらない CT では、大動脈だけを通る）
        if big[k] * h ** 3 < 2000.0: break
        m = (part == k) & L; u = np.flatnonzero(np.bincount(S[m], minlength=len(stages)) * h ** 3 >= 2000.0)      # 2 mL に足りない臓器は数えない（左室のそばに残った大動脈のラベルのかけらへ入って、本体を通らないことがあった）
        if not len(u): continue
        i0, i1 = int(u[0]), int(u[-1]); q = np.nonzero(m & (S == i1))[0]; s = far(dijkstra(plain, directed=False, indices=int(q[np.argmax(D[q])])), i0, 4.0)
        if s is None: continue
        d1 = dijkstra(plain, directed=False, indices=s); e = far(d1, i1, 7.0)
        if e is None or e == s: continue
        if best is None or (len(u), d1[e]) > best[0]: best = ((len(u), float(d1[e])), s, e)
    if best is None: return None
    s, e = best[1:]
    cost = 1.0 / (D / 3.0 + 0.25) ** 2 + np.where(L, 0.0, 6.0) + 0.02; _, pre = dijkstra(G(cost), directed=False, indices=s, return_predecessors=True); p = [e]
    while p[-1] != s:
        if pre[p[-1]] < 0: return None
        p.append(int(pre[p[-1]]))
    p = np.array(p[::-1]); X = np.argwhere(ok)[p].astype(float)
    if len(X) < 8: return None
    raw = (X * h if f == 1 else X * h + (f // 2) * h / f) + np.array(lo) * (h / f); g0 = h / f; dd = d; oo = (np.array(lo) * g0 + ((f // 2) * g0 if f > 1 else 0.0))
    at = lambda P: ndimage.map_coordinates(dd, ((P - oo) / h).T, order=1, mode="nearest")
    t = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(raw, axis=0), axis=1))]; u = np.linspace(0.0, t[-1], max(8, int(round(t[-1])))); Q = np.stack([np.interp(u, t, raw[:, k]) for k in range(3)], 1); r0 = at(Q); P = Q
    for sg in (9.0, 6.0, 4.0, 2.5):                                                      # なめらかに（壁に寄りすぎるなら弱く）
        P = smooth(Q, sg); r = at(P)
        if np.mean((r < 2.0) & (r0 > 3.0)) < 0.01: break
    sid = np.round(np.interp(u, t, np.maximum.accumulate(S[p]))).astype(int); return dict(P=P, stage=sid, r=np.maximum(at(P), 0.5))


def smooth(P, sg):
    """曲線をならす（両端は動かさない: 端の外へ、折り返して伸ばす）"""
    from scipy import ndimage
    n = len(P); k = min(n - 1, int(4 * sg)); a = 2 * P[0] - P[k:0:-1]; b = 2 * P[-1] - P[-2:-k - 2:-1]; Q = np.concatenate([a, P, b])
    return ndimage.gaussian_filter1d(Q, sg, axis=0, mode="nearest")[k:k + n]


def frames(P, up, ahead=16):
    """道の各点での、進む向き（少し先を見る）と、ねじれない上の向き。up: 始まりでの上の向き"""
    n = len(P); i = np.arange(n); T = P[np.minimum(i + ahead, n - 1)] - P[np.maximum(i - ahead // 4, 0)]; T = T / np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-9); U = np.empty_like(T); u = np.asarray(up, float)
    for k in range(n):
        u = u - float(u @ T[k]) * T[k]; m = float(np.linalg.norm(u))
        if m < 1e-3: u = np.cross(T[k], (1.0, 0.0, 0.0) if abs(T[k][0]) < 0.9 else (0.0, 1.0, 0.0)); m = float(np.linalg.norm(u))
        u = u / m; U[k] = u
    return T, U


# ---- カメラの向き（3×3 の行列: 右・上・手前 の列）
def frame(p, f, u):
    b = np.asarray(p, float) - np.asarray(f, float); b = b / (float(np.linalg.norm(b)) or 1.0); u = np.asarray(u, float); u = u - float(u @ b) * b; m = float(np.linalg.norm(u))
    if m < 1e-6: u = np.cross(b, (1.0, 0.0, 0.0) if abs(b[0]) < 0.9 else (0.0, 1.0, 0.0)); m = float(np.linalg.norm(u))
    u = u / m; return np.stack([np.cross(u, b), u, b], 1)


def rot(axis, ang):
    """axis のまわりに ang（ラジアン）回す行列"""
    x, y, z = np.asarray(axis, float) / (float(np.linalg.norm(axis)) or 1.0); c, s = float(np.cos(ang)), float(np.sin(ang)); k = 1.0 - c
    return np.array([[c + x * x * k, x * y * k - z * s, x * z * k + y * s], [y * x * k + z * s, c + y * y * k, y * z * k - x * s], [z * x * k - y * s, z * y * k + x * s, c + z * z * k]])


def turn(A, B):
    """向き A から B への回転（軸, 角度）。ちょうど裏返しの時は、上の向きのまわりに回る（画面がひっくり返らない）"""
    R = B @ A.T; c = float(np.clip((np.trace(R) - 1.0) / 2.0, -1.0, 1.0)); a = float(np.arccos(c)); v = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    if a < 1e-5: return A[:, 1], 0.0
    if np.pi - a > 1e-2: return v / (float(np.linalg.norm(v)) or 1.0), a
    w, V = np.linalg.eigh((R + R.T) / 2.0); u = V[:, 2]; q = A[:, 1]; E = V[:, w > 0.99]
    if E.shape[1]: p = E @ (E.T @ q); u = p if float(np.linalg.norm(p)) > 1e-3 else u
    return u / (float(np.linalg.norm(u)) or 1.0), a


def between(a, b, e):
    """2 つのカメラ（p 位置・f 見る点・u 上・s 拡大・a 視野角）の間の e（0〜1）。回転は軸のまわりに、距離と拡大は掛け算で"""
    A, B = frame(a["p"], a["f"], a["u"]), frame(b["p"], b["f"], b["u"]); ax, an = turn(A, B); F = rot(ax, an * e) @ A; da, db = (max(float(np.linalg.norm(np.asarray(q["p"]) - q["f"])), 1e-3) for q in (a, b)); g = lambda x, y: float(np.exp(np.log(x) + (np.log(y) - np.log(x)) * e))
    f = np.asarray(a["f"], float) + (np.asarray(b["f"], float) - np.asarray(a["f"], float)) * e; return dict(p=f + F[:, 2] * g(da, db), f=f, u=F[:, 1], s=g(max(a["s"], 1e-3), max(b["s"], 1e-3)), a=a["a"] + (b["a"] - a["a"]) * e)

# -*- coding: utf-8 -*-
"""大動脈サイジング: 測り比べ（6 研究）の表・番号の決まり・まとめの計算（版 31）。
画面も Slicer も使わない（試験 _suite/quick/test_r31s.py が、このファイルだけを読んで確かめる）。
1 回の測定 = 1 つの CSV（1 行 = 1 つの測定値）。「まとめる」は、フォルダの CSV を集めて、読む人の間・2 回測り・ほかのソフト・自動との差を出す"""
import csv, glob, hashlib, math, os, re, time
import numpy as np

SCHEMA = 1
COLS = ["schema", "study_id", "case_id", "image_id", "method", "reader_id", "repeat_no", "session_id", "revision", "revision_reason", "template", "auto_shown",
        "site", "site_ja", "quantity", "boundary", "value", "unit", "status", "value_auto", "pos_mm", "x", "y", "z", "pos_diff_auto_mm", "path",
        "contour_method", "edge_visible_frac", "centerline_edited", "centerline_shift_max_mm", "blood_threshold_hu", "threshold_source",
        "software", "measure_version", "slice_mm", "pixel_mm", "kernel", "kvp", "started_at", "finished_at", "minutes_total", "minutes_active", "comment"]
STATUS = [("not_measurable", "測れない（画質・範囲）"), ("anatomy_absent", "その場所がない"), ("software_failure", "ソフトの失敗"), ("excluded", "除く"), ("not_attempted", "測っていない")]
OWN = "HUCViewS"


# ---------------------------------------------------------------- 番号の決まり（患者の番号・名前を入れさせない）
def checkId(kind, t):
    """番号・記号の点検 → 直してほしいこと（よければ空の文字）"""
    t = (t or "").strip()
    if not t: return f"{kind}を入れてください。"
    if not re.match(r"^[A-Za-z][A-Za-z0-9_-]{0,23}$", t): return f"{kind}は、英字で始まる 24 文字までの英数字（- と _ も可）にしてください（例 AO-001）。"
    if re.search(r"\d{5}", t): return f"{kind}に 5 けた以上の数字は使えません（患者 ID や日付を入れないため）。"
    return ""


def fileName(h):
    """測定のファイルの名前（検査日・患者の名前は入らない。時刻は測った日時）"""
    return f"study_{h['study_id']}_{h['case_id']}_{h['reader_id']}_{h['method']}_r{h['repeat_no']}_v{h['revision']}_{h['session_id']}.csv"


# ---------------------------------------------------------------- 読む・書く
def writeCSV(fn, rows, cols=COLS):
    tmp = fn + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    os.replace(tmp, fn)


def _sha(fn):
    with open(fn, "rb") as f: return hashlib.sha256(f.read()).hexdigest()


def lock(fn):
    """測定のファイルに鍵をかける: 読むだけにして、中身のしるし（sha256）を「鍵の一覧」に足す → まとめる時に、後から変わっていないかを確かめる"""
    m = os.path.join(os.path.dirname(fn), "lock_list.csv"); new = not os.path.exists(m)
    with open(m, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["file", "sha256", "locked_at"])
        w.writerow([os.path.basename(fn), _sha(fn), time.strftime("%Y-%m-%d %H:%M:%S")])
    try: os.chmod(fn, 0o444)
    except OSError: pass


def readCSV(fn):
    """Excel で保存し直した物（Shift-JIS）も読む"""
    for enc in ("utf-8-sig", "cp932"):
        try:
            with open(fn, encoding=enc, newline="") as f: return list(csv.DictReader(f))
        except UnicodeDecodeError: continue
    raise RuntimeError(f"読めません: {os.path.basename(fn)}")


def num(x):
    try: v = float(x)
    except (TypeError, ValueError): return float("nan")
    return v if math.isfinite(v) else float("nan")


def sessions(d):
    """フォルダの測定のファイルを全部読む → ([{fn, head, rows, lock}], 読めなかった物)。lock: "ok" / "changed"（鍵の後に変わった）/ "none"（鍵なし = ほかのソフトの手入力）"""
    m = {}; out = []; bad = []
    try:
        for r in readCSV(os.path.join(d, "lock_list.csv")): m[r["file"]] = r["sha256"]
    except (OSError, KeyError, RuntimeError): pass
    for fn in sorted(glob.glob(os.path.join(glob.escape(d), "study_*.csv"))):
        b = os.path.basename(fn)
        try:
            rows = readCSV(fn)
            if not rows or any(k not in rows[0] for k in ("case_id", "reader_id", "method", "repeat_no", "value", "site", "quantity")): raise RuntimeError("列が足りません")
        except Exception as e: bad.append((b, str(e)[:120])); continue
        out.append(dict(fn=fn, head=rows[0], rows=rows, lock="none" if b not in m else "ok" if m[b] == _sha(fn) else "changed"))
    return out, bad


def _key(h): return (h["case_id"], h["method"], h["reader_id"], int(num(h["repeat_no"]) or 1))


def findCase(ss, case, image):
    """その症例番号が、もう別の CT に使われていないか → 困ること（よければ空の文字）"""
    o = {s["head"].get("image_id") for s in ss if s["head"]["case_id"] == case and s["head"].get("image_id")}
    return f"症例番号 {case} は、もう別の CT に使われています。番号か、開いている CT を確かめてください。" if o and image not in o else ""


def nextRepeat(ss, case, method, reader):
    """その人がその症例を何回測ったか + 1"""
    return 1 + max([_key(s["head"])[3] for s in ss if _key(s["head"])[:3] == (case, method, reader)] + [0])


def nextRevision(ss, case, method, reader, rep):
    return 1 + max([int(num(s["head"].get("revision")) or 1) for s in ss if _key(s["head"]) == (case, method, reader, int(rep))] + [0])


# ---------------------------------------------------------------- 差の計算
def agree(d, case, B=2000, seed=1):
    """差 d（mm など）と、その症例 → 一致の指標。95% の幅は、症例ごとに選び直すブートストラップ（同じ症例の場所どうしは独立でないため）。症例 5 未満では出さない"""
    d = np.asarray(d, float); case = np.asarray(case); ok = np.isfinite(d); d, case = d[ok], case[ok]; n = len(d); nan = float("nan")
    if n == 0: return None
    u, ix = np.unique(case, return_inverse=True); m = len(u); sd = float(d.std(ddof=1)) if n > 1 else nan; bias = float(d.mean())
    r = dict(n=n, cases=m, bias=bias, sd=sd, loa_low=bias - 1.96 * sd, loa_high=bias + 1.96 * sd, tdi95=1.96 * math.sqrt(float((d ** 2).mean())), abs_p95=float(np.percentile(np.abs(d), 95)),
             abs_median=float(np.median(np.abs(d))), abs_max=float(np.abs(d).max()), within2=100.0 * float((np.abs(d) <= 2.0).mean()), bias_lo=nan, bias_hi=nan, tdi95_lo=nan, tdi95_hi=nan)
    if m >= 5:
        k = np.bincount(ix, minlength=m).astype(float); s1 = np.bincount(ix, d, m); s2 = np.bincount(ix, d * d, m); j = np.random.default_rng(seed).integers(0, m, (B, m)); N = k[j].sum(1)
        r["bias_lo"], r["bias_hi"] = (float(v) for v in np.percentile(s1[j].sum(1) / N, (2.5, 97.5))); r["tdi95_lo"], r["tdi95_hi"] = (float(v) for v in np.percentile(1.96 * np.sqrt(s2[j].sum(1) / N), (2.5, 97.5)))
    return r


def _groups(use):
    """比べる組 → [(種類, 名前, {(症例, 場所, 量, 境): (a, b)})]"""
    val = {}; auto = {}
    for s in use:
        c, me, rd, rep = _key(s["head"]); v = val.setdefault((me, rd, rep), {}); a = auto.setdefault((me, rd, rep), {})
        for r in s["rows"]:
            k = (c, r["site"], r["quantity"], r.get("boundary") or ""); x = num(r["value"])
            if (r.get("status") or "ok") != "ok" or not math.isfinite(x): continue
            v[k] = (x, r.get("unit") or "mm"); y = num(r.get("value_auto"))
            if math.isfinite(y): a[k] = (y, r.get("unit") or "mm")
    out = []; K = sorted(val)
    def add(kind, name, A, Bv):
        p = {k: (A[k][0], Bv[k][0], A[k][1]) for k in A if k in Bv}
        if p: out.append((kind, name, p))
    for me, rd in sorted({k[:2] for k in K}):                                # 同じ人の 2 回（1 回目 − 2 回目、2 回目 − 3 回目 …）
        rs = [k[2] for k in K if k[:2] == (me, rd)]
        for a, b in zip(rs[:-1], rs[1:]): add("intra", f"{me}: {rd} の {a} 回目 − {b} 回目", val[(me, rd, a)], val[(me, rd, b)])
    for me in sorted({k[0] for k in K}):                                     # 人と人（同じ回どうし。1 回目だけ）
        rd = sorted({k[1] for k in K if k[0] == me and k[2] == 1})
        for i, a in enumerate(rd):
            for b in rd[i + 1:]: add("inter", f"{me}: {a} − {b}", val[(me, a, 1)], val[(me, b, 1)])
    for me in sorted({k[0] for k in K} - {OWN}):                             # ほかのソフト（同じ人・同じ回）
        for (m2, rd, rep) in K:
            if m2 == OWN and (me, rd, rep) in val: add("method", f"{rd}（{rep} 回目）: {OWN} − {me}", val[(m2, rd, rep)], val[(me, rd, rep)])
    for k in K: add("auto", f"{k[1]}（{k[2]} 回目）− 自動のまま", val[k], auto[k])
    return out


AGREE_COLS = ["comparison", "name", "boundary", "quantity", "site", "unit", "n", "cases", "bias", "bias_lo", "bias_hi", "sd", "loa_low", "loa_high", "tdi95", "tdi95_lo", "tdi95_hi", "abs_median", "abs_p95", "abs_max", "within2"]


def analyse(d):
    """フォルダの測定をまとめる（書かない）→ dict(rows 全部の行, table 一致の表, points 図の点, use, notes 気をつけること, counts 測れた数)"""
    ss, bad = sessions(d); notes = [f"読めないファイル: {b}（{e}）" for b, e in bad]
    last = {}
    for s in ss:
        k = _key(s["head"]); r = int(num(s["head"].get("revision")) or 1)
        if k not in last or r > last[k][0]: last[k] = (r, s)
        if f"_{s['head']['case_id']}_{s['head']['reader_id']}_" not in os.path.basename(s["fn"]): notes.append(f"中の番号が、ファイルの名前と違います（Excel が日付などに変えた時に起きます。例 MAR-1 → 3月1日）: {os.path.basename(s['fn'])}")
        if s["lock"] == "changed": notes.append(f"鍵をかけた後に中身が変わっています: {os.path.basename(s['fn'])}")
    use = [s for _, s in last.values()]; on = {id(s) for s in use}; rows = []
    for s in ss:
        for r in s["rows"]: rows.append(dict(r, superseded=0 if id(s) in on else 1, lock=s["lock"], file=os.path.basename(s["fn"])))
    im = {}
    for s in use:
        if s["head"].get("image_id"): im.setdefault(s["head"]["image_id"], set()).add(s["head"]["case_id"])
    for v in im.values():
        if len(v) > 1: notes.append("同じ CT に、2 つ以上の症例番号: " + "・".join(sorted(v)) + "（わざと入れた 2 回目でなければ、どちらかを除いてください）")
    for c in sorted({s["head"]["case_id"] for s in use}):
        if len({s["head"]["image_id"] for s in use if s["head"]["case_id"] == c and s["head"].get("image_id")}) > 1: notes.append(f"症例番号 {c} に、ちがう CT が入っています")
    for nm, k in (("ソフトの版", "software"), ("径の測り方の版", "measure_version")):
        v = sorted({s["head"].get(k) or "?" for s in use if s["head"]["method"] == OWN})
        if len(v) > 1: notes.append(f"{nm}がそろっていません: " + "・".join(v))
    table = []; pts = {}
    for kind, name, p in _groups(use):
        by = {}
        for (c, site, q, b), (x, y, un) in p.items():
            by.setdefault((b, q, un, "all"), []).append((c, x, y)); by.setdefault((b, q, un, site), []).append((c, x, y))
        for (b, q, un, site), v in sorted(by.items()):
            r = agree([x - y for _, x, y in v], [c for c, _, _ in v])
            if r: table.append(dict(r, comparison=kind, name=name, boundary=b, quantity=q, site=site, unit=un))
            if b == "outer" and q == "dmax" and site == "all": pts[(kind, name)] = v
    cnt = {}
    for s in use:
        k = (s["head"]["method"], s["head"]["reader_id"]); c = cnt.setdefault(k, {})
        for site, st in {(r["site"], (r.get("status") or "ok") if (r.get("status") or "ok") != "ok" or math.isfinite(num(r["value"])) else "not_attempted") for r in s["rows"] if r["quantity"] == "dmax" and r.get("boundary") == "outer"}: c[st] = c.get(st, 0) + 1
    return dict(rows=rows, table=table, points=pts, use=use, all=ss, notes=notes, counts=cnt)


def write(d, a):
    """まとめを書く → フォルダ"""
    o = os.path.join(d, "summary_" + time.strftime("%Y%m%d_%H%M%S")); n = 1
    while os.path.exists(o): n += 1; o = os.path.join(d, "summary_" + time.strftime("%Y%m%d_%H%M%S") + f"_{n}")
    os.makedirs(o)
    writeCSV(os.path.join(o, "all_measurements.csv"), a["rows"], COLS + ["superseded", "lock", "file"])
    f = lambda v: "" if isinstance(v, float) and not math.isfinite(v) else f"{v:.3f}" if isinstance(v, float) else v
    writeCSV(os.path.join(o, "agreement.csv"), [{k: f(v) for k, v in r.items()} for r in a["table"]], AGREE_COLS)
    with open(os.path.join(o, "analysis.R"), "w", encoding="utf-8", newline="\n") as fh: fh.write(R_SCRIPT)
    with open(os.path.join(o, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh: fh.write(README + "\n気をつけること\n" + ("\n".join("・" + x for x in a["notes"]) or "・なし") + "\n")
    return o


README = """測り比べのまとめ（HUCViewS・研究用。診療の判断には使いません）

all_measurements.csv  全部の測定値（1 行 = 1 つの値）。superseded = 1 は、後で測り直した前の値
agreement.csv         一致の表
analysis.R            R での解析のたたき台（症例ごとのブートストラップ・分散の内わけ）
*.png                 Bland–Altman の図（外周の最大径）

列の意味
site 場所 / quantity 量（dmax 最大径・dmin 最小径・deq 等価径・area 面積・length_center 中心線の長さ・length_inner 内弯・length_outer 外弯 など）
boundary 境（outer 外周・lumen 内腔・true_lumen 真腔）
status ok = 測れた / not_measurable 測れない / anatomy_absent その場所がない / software_failure ソフトの失敗 / excluded 除く / not_attempted 測っていない
value_auto 自動の位置での値（人が直す前） / auto_shown 1 = 自動の印を見せて測った・0 = 見せずに測った
contour_method 輪郭の決め方（CT = CT で縁が見えた・一部 AI・AI = 縁が見えず AI の輪郭・手直し） / edge_visible_frac CT で縁が見えた向きの割合
x, y, z 測った場所（CT の中の位置 mm） / image_id CT の見分けのしるし（患者の情報ではない）

場所の決まり
Neck end（ネックの終わり） 最下位腎動脈のすぐ下の径（deq）より 10% を超えて太くなる所（多くの CoreLab の定義。de Vries JPPM ほか, J Endovasc Ther 2023;30:449-460, doi:10.1177/15266028221082006）。自動の印は、それが 5 mm 続く所（1 枚だけの測りそこねを拾わないため）

一致の表
comparison intra 同じ人の 2 回・inter 人と人（1 回目どうし）・method ほかのソフト・auto 自動のまま
bias 差の平均 / loa_low, loa_high 一致の限界（平均 ± 1.96 SD） / within2 差が 2 以内の割合 %
tdi95 差の 95% がこの幅に入る（1.96 × 差の二乗平均の平方根。差が正規分布に近い時） / abs_p95 差の絶対値の 95 パーセンタイル（数えただけ）
_lo, _hi 95% 信頼区間（症例ごとに選び直すブートストラップ 2000 回。症例が 5 未満なら空欄。症例が少ないうちは、少し狭めに出る: 40 例の作り物の試験で、95% のはずが 91〜92%）
site = all は全部の場所をまとめた物。1 人の症例から何か所も測るので、場所どうしは独立ではない。信頼区間はこれを考えに入れているが、sd と一致の限界は入れていない
"""

R_SCRIPT = r'''# HUCViewS 測り比べの解析のたたき台（R 4 で確かめた）。このファイルと同じフォルダで: Rscript analysis.R
d <- read.csv("all_measurements.csv", fileEncoding = "UTF-8-BOM", stringsAsFactors = FALSE)
d$value <- suppressWarnings(as.numeric(d$value))
d <- d[d$superseded == 0 & (is.na(d$status) | d$status %in% c("ok", "")) & is.finite(d$value), ]

# ---- 主な量: 外周の最大径（ここを変えれば、ほかの量でも同じ解析ができる）
Q <- "dmax"; BD <- "outer"; OWN <- "HUCViewS"
y <- d[d$quantity == Q & d$boundary == BD, ]
y$key <- paste(y$case_id, y$site, sep = "|")

agree <- function(z, B = 2000) {                     # z: case_id, diff
  s <- function(x) c(bias = mean(x), tdi95 = 1.96 * sqrt(mean(x^2)))
  sp <- split(z$diff, z$case_id)
  out <- c(n = nrow(z), cases = length(sp), s(z$diff), sd = sd(z$diff),
           loa_low = mean(z$diff) - 1.96 * sd(z$diff), loa_high = mean(z$diff) + 1.96 * sd(z$diff))
  if (length(sp) >= 5) {
    b <- replicate(B, s(unlist(sp[sample(length(sp), replace = TRUE)])))
    q <- apply(b, 1, quantile, c(.025, .975)); out <- c(out, bias_lo = q[1, 1], bias_hi = q[2, 1], tdi95_lo = q[1, 2], tdi95_hi = q[2, 2])
  }
  round(out, 3)
}
pair <- function(a, b) { m <- merge(a[, c("key", "case_id", "value")], b[, c("key", "value")], by = "key"); if (nrow(m)) data.frame(case_id = m$case_id, diff = m$value.x - m$value.y) }
say <- function(name, z) if (!is.null(z)) { cat("\n==", name, "\n"); print(agree(z)) }
set.seed(1)

h <- y[y$method == OWN, ]
for (r in unique(h$reader_id)) say(paste("同じ人の 1 回目 - 2 回目:", r), pair(h[h$reader_id == r & h$repeat_no == 1, ], h[h$reader_id == r & h$repeat_no == 2, ]))
rd <- sort(unique(h$reader_id[h$repeat_no == 1]))
if (length(rd) > 1) for (p in combn(rd, 2, simplify = FALSE)) say(paste("人と人:", p[1], "-", p[2]), pair(h[h$reader_id == p[1] & h$repeat_no == 1, ], h[h$reader_id == p[2] & h$repeat_no == 1, ]))
for (m in setdiff(unique(y$method), OWN)) for (r in unique(y$reader_id[y$method == m])) say(paste(OWN, "-", m, ":", r), pair(h[h$reader_id == r & h$repeat_no == 1, ], y[y$method == m & y$reader_id == r & y$repeat_no == 1, ]))

# ---- 分散の内わけ（症例・場所・読む人・くり返し）。lme4 があれば
if (requireNamespace("lme4", quietly = TRUE) && length(rd) > 1) {
  rep2 <- any(h$repeat_no > 1)                       # 2 回測りが無ければ、key:reader_id と Residual は分けられない
  f <- suppressMessages(lme4::lmer(if (rep2) value ~ 1 + (1 | key) + (1 | reader_id) + (1 | key:reader_id) else value ~ 1 + (1 | key) + (1 | reader_id), data = h))
  v <- as.data.frame(lme4::VarCorr(f)); cat("\n== 分散の内わけ（標準偏差 mm）: key = 症例の場所, reader_id = 読む人のくせ, key:reader_id = 場所ごとの読む人のちがい, Residual = 同じ人のくり返し\n"); print(data.frame(source = v$grp, sd_mm = round(v$sdcor, 3)))
}
'''

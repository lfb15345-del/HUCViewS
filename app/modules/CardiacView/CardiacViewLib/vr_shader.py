# -*- coding: utf-8 -*-
"""心臓の画面（CardiacView）: VR を描く GPU のプログラム（GLSL）の差し替え。VTK の描き方の決まった所（//VTK::…）に書き足す。確かめた VTK 9.6（Slicer 5.12）だけで使う
  FLAT: 平らな所（切り口）の光の斑を消す / SKIP: 何も無い所を飛ばす（vr_compose.markEmpty の印）/ cine(): 強い GPU 用の光（やわらかい影・なめらかな面の向き）"""

# 平らな所（切り口・筋肉の中）は向きが決まらず、ざらつきがそのまま光の斑になる → 傾きの小さい所は、面の向きによらない一定の明るさにする
# 中に入った時（cvIn）は、強い GPU の描き方（cine）と同じ「手もとの灯り」を、影の計算なしで。外から見る時は、彩度だけ少し下げる
FLAT = """
  { // HUCViewS
    vec3 cs = in_cellStep[0] * (cvIn > 0.5 ? 1.8 : 1.0); vec3 hd;
    hd.x = texture3D(in_volume[0], g_dataPos + vec3(cs.x, 0.0, 0.0)).a - texture3D(in_volume[0], g_dataPos - vec3(cs.x, 0.0, 0.0)).a;
    hd.y = texture3D(in_volume[0], g_dataPos + vec3(0.0, cs.y, 0.0)).a - texture3D(in_volume[0], g_dataPos - vec3(0.0, cs.y, 0.0)).a;
    hd.z = texture3D(in_volume[0], g_dataPos + vec3(0.0, 0.0, cs.z)).a - texture3D(in_volume[0], g_dataPos - vec3(0.0, 0.0, cs.z)).a;
    float hw = smoothstep(0.03, 0.12, length(hd));
    if (cvIn > 0.5)
    {
      mat3 m = mat3(g_texToView); vec4 e4 = g_texToView * vec4(g_dataPos, 1.0); vec3 e = e4.xyz / e4.w, l = vec3(3.0, 5.0, 2.0) - e; float q = length(l); l /= q;
      vec3 N = normalize(mat3(normalize(m[0]), normalize(m[1]), normalize(m[2])) * hd + vec3(0.0, 0.0, 1e-5)), glow = vec3(1.0, 0.95, 0.88) * (5.0 / (1.0 + q * q / 625.0));
      vec3 c = pow(color.rgb, vec3(2.2)) * glow * (mix(0.45, abs(dot(N, l)), hw) + vec3(0.16, 0.138, 0.128)) + glow * (0.05 * hw * pow(abs(dot(N, normalize(l + normalize(-e)))), 60.0));
      c *= 0.36; c = (c * (2.51 * c + 0.03)) / (c * (2.43 * c + 0.59) + 0.14); c = pow(clamp(c, 0.0, 1.0), vec3(0.4545)); finalColor.xyz = mix(vec3(dot(c, vec3(0.30, 0.55, 0.15))), c, 0.68);
    }
    else { finalColor.xyz = mix(color.rgb * 0.92, finalColor.xyz, hw); finalColor.xyz = mix(vec3(dot(finalColor.xyz, vec3(0.30, 0.55, 0.15))), finalColor.xyz, 0.80); }
  }
//VTK::ComputeLighting::Exit
"""

# 何も無い所（R = 何画素先まで空か・G = 1・B = 0・A = 0）は、光の線を一気に進める。進むのは刻みの整数倍なので、見える物を通る時の点の位置は変わらない
SKIP = """
    { // HUCViewS
      vec4 cvE = texture3D(in_volume[0], g_dataPos);
      if (cvE.a == 0.0 && cvE.g > 0.998 && cvE.b < 0.002)
      {
        float cvN = floor((cvE.r * 255.0 - 2.5) / max(length(g_dirStep / in_cellStep[0]), 1e-6)) - 1.0;
        if (cvN >= 1.0) { g_dataPos += g_dirStep * cvN; g_currentT += cvN; }
        g_skip = true;
      }
    }
//VTK::PreComputeGradients::Impl
"""

_CINE = """
// ---- HUCViewS: やわらかい影・なめらかな面の向き。VTK の光の計算（computeLighting）を丸ごと置きかえる
bool cvReady = false; mat3 cvRot, cvE2T; vec3 cvMM, cvDif, cvSpc; float cvVox, cvSD, cvHw, cvT = -1e9, cvShT = -1e9, cvSh = 1.0; int cvShN = 0, cvRay = 0; float cvDim = 1.0, cvDimT = -1e9, cvRad = 1.0;
float cvHash(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715)))); }
void cvSetup()
{
  mat3 m = mat3(g_texToView); vec3 n = vec3(length(m[0]), length(m[1]), length(m[2])); cvE2T = inverse(m); cvMM = 1.0 / n;      // cvMM: 1 mm が何テクスチャか（画像の画素の大きさは、MRML では行列の方に入っている）
  cvVox = n.x * in_cellStep[0].x; cvSD = length(m * g_dirStep);                                    // 画素の大きさ・光の線の刻み（mm）
  cvRot = mat3(m[0] / n.x, m[1] / n.y, m[2] / n.z); cvRad = 0.5 * length(n); cvReady = true;                                // 画像の軸 → 目の座標
}
float cvA(vec3 p) { return texture3D(in_volume[0], p).a; }
float cvOp(vec3 p) { return computeOpacity(texture3D(in_volume[0], p) * in_volume_scale[0] + in_volume_bias[0]); }
float cvShadow(vec3 p, vec3 L, float j, float reach)      // p（面から 1 mm 浮かせた点。面の中から始めると、自分のふちの影で縞が出る）から光の方（目の座標、長さ 1）へ進み、どれだけ光が届くか（1 = 届く）
{
  vec3 dir = cvE2T * L; float tau = 0.0, t = 0.2 + 0.5 * j, tmax = reach, kst = cvAA > 0.5 ? 0.16 : 0.26;
  float a = dot(cvClip.xyz, p / in_cellStep[0]) + cvClip.w, b = dot(cvClip.xyz, dir / in_cellStep[0]); if (b < 0.0) tmax = min(tmax, a / -b - 1.5);      // 切り取った先は、光をさえぎらない。切り口から 1.5 mm の中もさえぎらない（面のすぐ下の点が自分の影に入って、切り口に暗い斑が出る）
  for (int i = 0; i < (cvAA > 0.5 ? @STEPS@ : 28); ++i)
  {
    if (t > tmax || tau > 3.0) break;
    vec3 q = p + dir * t; if (any(lessThan(q, in_texMin[0])) || any(greaterThan(q, in_texMax[0]))) break;
    vec4 s = texture3D(in_volume[0], q); float st = clamp(kst * t, 0.30, cvAA > 0.5 ? 1.5 : 99.0);      // 止まっている時は 1.5 mm より粗く進まない（遠くで粗く進むと、薄い壁に当たったり抜けたりして、影に細い筋が出る）
    if (s.a == 0.0 && s.g > 0.998 && s.b < 0.002) st = max(st, (s.r * 255.0 - 2.5) * cvVox);
    else { s = s * in_volume_scale[0] + in_volume_bias[0]; tau += -log(1.0 - min(computeOpacity(s), 0.99)) / cvSD * min(st, 1.0) * @DENSE@; }
    t += st;
  }
  return exp(-tau);
}
vec3 cvTone(vec3 c) { c *= @EXPO@; c = (c * (2.51 * c + 0.03)) / (c * (2.43 * c + 0.59) + 0.14); c = pow(clamp(c, 0.0, 1.0), vec3(0.4545)); return mix(vec3(dot(c, vec3(0.30, 0.55, 0.15))), c, @SAT@); }      // 写真と同じ: 明るい所はなだらかに白へ、暗い所は締まる。この計算は色を濃くするので、最後に彩度を戻す
vec3 cvLamp(vec3 p) { return vec3(3.0, 5.0, 2.0) - p; }                                            // 中に入った時の灯り: 目の少し上（mm）
vec3 cvGlow(vec3 p) { float q = length(cvLamp(p)); return vec3(1.0, 0.95, 0.88) * (@LAMP@ / (1.0 + q * q / 625.0)); }      // その灯りの、届く強さ（遠いほど暗い）
vec3 cvLit(vec3 N, vec3 V, vec3 L, vec3 c, vec3 s3, float sh)                                       // 1 つの光: 返すのは拡散（光が肉の中で少し回り込む。赤ほど遠くまで）、つやは cvSpc に足す（広いつや + ぬれた所の細い光）
{
  vec3 w = @WRAP@, d = max((vec3(dot(N, L)) + w) / (1.0 + w), 0.0), H = normalize(L + V); float nh = max(dot(N, H), 0.0), f = 0.04 + 0.96 * pow(1.0 - max(dot(V, H), 0.0), 5.0);
  cvSpc += c * (step(0.0, dot(N, L)) * sh * in_specular[0] * f * (@GLOSS1@ * pow(nh, 18.0) + @GLOSS2@ * pow(nh, 90.0))); return c * d * s3;
}
vec4 computeLighting(vec4 color, int component, float label)
{
  if (!cvReady) cvSetup();
  float gone = (g_currentT - cvT) * cvSD;
  if (gone > (cvAA > 0.5 ? 0.14 : 0.24))                                                          // 光の計算は 0.14 mm 進むごとに 1 回（刻みごとに数えると重い。絵はほぼ同じ）
  {
    cvT = g_currentT; vec3 d = cvMM * max(cvIn > 0.5 ? 1.00 : 0.56, cvVox), p = g_dataPos;
    vec3 g = vec3(cvA(p + vec3(d.x, 0.0, 0.0)) - cvA(p - vec3(d.x, 0.0, 0.0)), cvA(p + vec3(0.0, d.y, 0.0)) - cvA(p - vec3(0.0, d.y, 0.0)), cvA(p + vec3(0.0, 0.0, d.z)) - cvA(p - vec3(0.0, 0.0, d.z)));
    float gl = length(g); cvHw = smoothstep(0.03, 0.12, gl); cvDif = vec3(0.0); cvSpc = vec3(0.0);      // 傾きの小さい所（切り口・筋肉の中）は、面の向きによらない一定の明るさ
    if (cvHw > 0.0)
    {
      vec4 e = g_texToView * vec4(p, 1.0); vec3 V = normalize(-e.xyz / e.w), n0 = g / gl, N = normalize(cvRot * g), o = cvMM * n0 * 0.9; float oa = cvOp(p + o), ob = cvOp(p - o);
      if (abs(oa - ob) > 0.02 * max(oa, ob) ? oa > ob : dot(N, V) < 0.0) { N = -N; o = -o; }        // 面の向き = 透ける側（血液が透明な時は血液の方）。見る向きで決めると、真横から見る壁で表と裏が入れ替わり、ぎざぎざになる
      float tt = g_currentT * cvSD; int rays = cvAA < 1.5 ? 1 : cvAA < 2.5 ? 2 : 4, want = color.a < 0.02 ? 1 : cvAA < 0.5 ? 2 : rays == 1 ? 10 : rays == 2 ? 6 : 4;
      if (cvClip.w > -1e20 && (abs(tt - cvShT) > 0.6 ? g_fragColor.a < 0.9 || cvShN == 0 : want > 2 * cvShN))      // 影は、1 つの面で 1 回だけ、まとめて何方向かを見る（深さが 0.6 mm 以内なら同じ値を使う）。ほとんど透明な所は 1 方向だけ
      {
        float h = cvHash(gl_FragCoord.xy), u = 0.0, tot = float(want * rays), rch = cvIn > 0.5 ? min(@REACH@, length(cvLamp(e.xyz / e.w)) - 2.0) : @REACH@; vec3 K = cvIn > 0.5 ? normalize(cvLamp(e.xyz / e.w)) : @KEYDIR@, U = normalize(cross(K, vec3(0.0, 1.0, 0.1))), W = cross(K, U);
        for (int i = 0; i < want; ++i) { float q = float(i * rays + cvRay), r = @SOFT@ * sqrt((q + fract(h * 7.0)) / tot), ph = 6.2831853 * (h + 0.618034 * q); u += cvShadow(p + 1.2 * o, normalize(K + r * (cos(ph) * U + sin(ph) * W)), fract(h * 3.0 + 0.5698 * q), rch); }
        cvSh = u / float(want); cvShT = tt; cvShN = want;
      }
      float sh = cvSh, nv = max(dot(N, V), 0.0), up = 0.5 + 0.5 * N.y; vec3 s3 = vec3(pow(sh, 0.80), sh, pow(sh, 1.12)), A = cvIn > 0.5 ? cvGlow(e.xyz / e.w) * @BOUNCE@ : mix(@GROUND@, @SKY@, up) * @AMB@;      // s3: 影のふちの赤み（光が肉を少し透ける）。A: まわりからの光（上は空の色、下は照り返し）
      if (cvIn > 0.5) { cvDif = cvLit(N, V, normalize(cvLamp(e.xyz / e.w)), cvGlow(e.xyz / e.w), mix(vec3(0.10), vec3(1.0), s3), sh); cvSpc *= 2.0; }
      else
      {
@LIGHTS@
      }
      cvDif += A; cvSpc += @SKY@ * (@RIM@ * pow(1.0 - nv, 4.0) * up * (0.35 + 0.65 * sh));
    }
  }
  if (cvDimT != g_currentT) { cvDimT = g_currentT; vec4 e = g_texToView * vec4(g_dataPos, 1.0), c = g_texToView * vec4(0.5, 0.5, 0.5, 1.0); cvDim = cvIn > 0.5 ? 1.0 : 1.0 - @DIM@ * smoothstep(-0.15, 0.85, (c.z / c.w - e.z / e.w) / max(cvRad, 1.0)); }      // 奥ほど少し暗く（奥行き）
  vec3 flat_ = color.rgb * 0.92;                                                                  // 向きの決まらない所（切り口・筋肉の中）。中に入った時は、そこも灯りの強さで
  if (cvIn > 0.5 && cvHw < 1.0) { vec4 e = g_texToView * vec4(g_dataPos, 1.0); flat_ = cvTone(pow(color.rgb, vec3(2.2)) * (0.45 * cvGlow(e.xyz / e.w) * in_diffuse[0] / 0.62 + 0.05)); }
  return vec4(mix(flat_, cvTone(pow(color.rgb, vec3(2.2)) * cvDif + cvSpc), cvHw) * cvDim, color.a);
}
"""

# cvAA: 0 = 動かしている間（1 本・光の計算も粗く）、1・2・4 = 止まっている時の、1 画素の光の線の数（ふちのぎざぎざを消す）。線ごとに刻みの始まりをずらす（刻みの縞 = 木目も消える）
_CINE_MAIN = """
  initializeRayCast();
  if (cvAA < 1.5) castRay(-1.0, -1.0);
  else
  {
    if (!cvReady) cvSetup();
    vec3 p0 = g_dataPos; vec4 e = g_texToView * vec4(p0, 1.0); vec2 px = 2.0 * in_inverseWindowSize / vec2(in_projectionMatrix[0][0], in_projectionMatrix[1][1]); if (in_projectionMatrix[3][3] < 0.5) px *= -e.z / e.w;      // 1 画素の大きさ（mm）
    vec3 ax = cvE2T * vec3(px.x, 0.0, 0.0), ay = cvE2T * vec3(0.0, px.y, 0.0); vec4 sum = vec4(0.0); int n = cvAA > 2.5 ? 4 : 2;
    for (int i = 0; i < n; ++i)
    {
      int k = n == 2 ? 2 * i : i;
      vec2 o = k == 0 ? vec2(-0.125, -0.375) : k == 1 ? vec2(0.375, -0.125) : k == 2 ? vec2(0.125, 0.375) : vec2(-0.375, 0.125);
      g_dataPos = p0 + o.x * ax + o.y * ay + g_dirStep * (0.25 * float(k)); g_currentT = 0.0; g_exit = false; g_skip = false; g_fragColor = vec4(0.0); cvT = cvShT = -1e9; cvShN = 0; cvRay = i;
      castRay(-1.0, -1.0); sum += g_fragColor;
    }
    g_fragColor = sum / float(n);
  }
  finalizeRayCast();
"""


# 光の組み方（写真の撮影と同じ 3 灯）: 左上からの主な光（影を作る。少し温かい色）・右からの弱い補助・うしろからのふちの光 2 つ。[(来る向き: 目の座標の右・上・手前, 色, 影を作るか)]
def _rig(fill): return [((-0.42, 0.62, 0.66), (3.0, 2.86, 2.66), True), ((0.75, 0.05, 0.66), tuple(fill * c for c in (0.28, 0.31, 0.36)), False), ((0.55, 0.45, -0.70), (1.5, 1.5, 1.6), False), ((-0.70, 0.20, -0.68), (0.8, 0.85, 1.0), False)]


# 陰影の 3 段階（画面の「陰影」）
LOOK = {"なし": dict(lights=_rig(3.0), amb=0.34, floor_=0.35, expo=0.33, gloss=(0.4, 1.0), dim=0.15), "ふつう": dict(lights=_rig(1.0), amb=0.16, floor_=0.05, expo=0.38), "強め": dict(lights=_rig(0.5), amb=0.08, floor_=0.02, expo=0.44, soft=0.15, dim=0.5)}


def cine(lights, steps=70, reach=70.0, soft=0.20, dense=0.5, floor_=0.05, gain=1.0, amb=0.16, sky=(1.0, 1.02, 1.08), ground=(0.62, 0.52, 0.48), wrap=(0.14, 0.05, 0.03), gloss=(1.0, 3.0), rim=0.035, dim=0.35, expo=0.38, sat=0.68, lamp=5.0, bounce=0.16):
    """光の影つきの描き方: [(差し替える所, 文)]（最初の影を作る光が主な光）
    floor_: 影の中の明るさ / amb・sky・ground: まわりからの光（上と下の色）/ wrap: 肉の中の回り込み（赤・緑・青）/ gloss: つや（広い・細い）/ rim: ふちの照り / dim: 奥の暗さ / expo: 露出 / sat: 彩度 / lamp: 中に入った時の灯り / bounce: その灯りの、壁どうしの照り返し（横を向いた面が真っ黒にならない）"""
    f = lambda x: "%.5f" % float(x); v3 = lambda v: "vec3(%s)" % ", ".join(f(x) for x in v); key = next((d for d, _, s in lights if s), (0.0, 0.0, 1.0)); T = []
    for d, c, s in lights: T.append("        cvDif += cvLit(N, V, %s, %s, %s, %s);" % (v3(d), v3([gain * x for x in c]), "mix(vec3(%s), vec3(1.0), s3)" % f(floor_) if s else "vec3(1.0)", "sh" if s else "0.3"))
    R = {"@KEYDIR@": v3(key), "@SOFT@": f(soft), "@LIGHTS@": "\n".join(T), "@STEPS@": str(int(steps)), "@REACH@": f(reach), "@DENSE@": f(dense), "@AMB@": f(amb), "@SKY@": v3(sky), "@GROUND@": v3(ground), "@WRAP@": v3(wrap),
         "@GLOSS1@": f(gloss[0]), "@GLOSS2@": f(gloss[1]), "@RIM@": f(rim), "@DIM@": f(dim), "@EXPO@": f(expo), "@SAT@": f(sat), "@LAMP@": f(lamp), "@BOUNCE@": v3([bounce * c for c in (1.0, 0.86, 0.80)])}; t = _CINE
    for a, b in R.items(): t = t.replace(a, b)
    return [("//VTK::ComputeLighting::Dec", t), ("//VTK::CallWorker::Impl", _CINE_MAIN)]

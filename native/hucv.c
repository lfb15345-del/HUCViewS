/* HUCViewS: 重い計算の C 版（3D に見せるための色塗り・ぼかし・距離・スライスの間の補い）
   決まり: どの関数も、渡された配列の中だけを読み書きする・ほかのスレッドを作らない・覚えておく物を持たない（何本のスレッドから同時に呼んでもよい）。
   同じ答えの Python 版が CardiacViewLib にあり、この部品が読めない PC では、そちらで動く（試験 _suite/quick/test_c.py が、両方の答えを比べる）。 */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#if defined(_MSC_VER)
#define API __declspec(dllexport)
#define RST __restrict
#define INL static __forceinline
#else
#define API __attribute__((visibility("default")))
#define RST __restrict__
#define INL static inline __attribute__((always_inline))
#endif
typedef ptrdiff_t I;
typedef uint8_t u8;
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))

/* ---- 8 つの小数を一度に計算する入れ物 */
#if defined(__AVX2__)
#include <immintrin.h>
typedef __m256 vf;
INL vf ld(const float *p) { return _mm256_loadu_ps(p); }
INL void st(float *p, vf a) { _mm256_storeu_ps(p, a); }
INL vf set1(float a) { return _mm256_set1_ps(a); }
INL vf add(vf a, vf b) { return _mm256_add_ps(a, b); }
INL vf sub(vf a, vf b) { return _mm256_sub_ps(a, b); }
INL vf mul(vf a, vf b) { return _mm256_mul_ps(a, b); }
INL vf dvd(vf a, vf b) { return _mm256_div_ps(a, b); }
INL vf vmin(vf a, vf b) { return _mm256_min_ps(a, b); }
INL vf vmax(vf a, vf b) { return _mm256_max_ps(a, b); }
INL vf fma_(vf a, vf b, vf c) { return _mm256_fmadd_ps(a, b, c); }                                                /* a * b + c */
INL vf exp2i(vf n) { return _mm256_castsi256_ps(_mm256_slli_epi32(_mm256_add_epi32(_mm256_cvtps_epi32(n), _mm256_set1_epi32(127)), 23)); }
INL vf rnd(vf a) { return _mm256_round_ps(a, _MM_FROUND_TO_NEAREST_INT | _MM_FROUND_NO_EXC); }
INL void tr8(const float *const *r, I o, vf *c)                                                                   /* 8 本の行の 8 画素 → 8 本の列 */
{
    vf a0 = ld(r[0] + o), a1 = ld(r[1] + o), a2 = ld(r[2] + o), a3 = ld(r[3] + o), a4 = ld(r[4] + o), a5 = ld(r[5] + o), a6 = ld(r[6] + o), a7 = ld(r[7] + o);
    vf b0 = _mm256_unpacklo_ps(a0, a1), b1 = _mm256_unpackhi_ps(a0, a1), b2 = _mm256_unpacklo_ps(a2, a3), b3 = _mm256_unpackhi_ps(a2, a3), b4 = _mm256_unpacklo_ps(a4, a5), b5 = _mm256_unpackhi_ps(a4, a5), b6 = _mm256_unpacklo_ps(a6, a7), b7 = _mm256_unpackhi_ps(a6, a7);
    a0 = _mm256_shuffle_ps(b0, b2, 0x44); a1 = _mm256_shuffle_ps(b0, b2, 0xEE); a2 = _mm256_shuffle_ps(b1, b3, 0x44); a3 = _mm256_shuffle_ps(b1, b3, 0xEE); a4 = _mm256_shuffle_ps(b4, b6, 0x44); a5 = _mm256_shuffle_ps(b4, b6, 0xEE); a6 = _mm256_shuffle_ps(b5, b7, 0x44); a7 = _mm256_shuffle_ps(b5, b7, 0xEE);
    c[0] = _mm256_permute2f128_ps(a0, a4, 0x20); c[1] = _mm256_permute2f128_ps(a1, a5, 0x20); c[2] = _mm256_permute2f128_ps(a2, a6, 0x20); c[3] = _mm256_permute2f128_ps(a3, a7, 0x20); c[4] = _mm256_permute2f128_ps(a0, a4, 0x31); c[5] = _mm256_permute2f128_ps(a1, a5, 0x31); c[6] = _mm256_permute2f128_ps(a2, a6, 0x31); c[7] = _mm256_permute2f128_ps(a3, a7, 0x31);
}
INL vf dot4x8(const float *const *s, const float *w)                                                              /* 8 画素ぶん: s[i] から 4 つ × 重み w[i*4..] の和 */
{
#define H2(i) _mm256_mul_ps(_mm256_insertf128_ps(_mm256_castps128_ps256(_mm_loadu_ps(s[i])), _mm_loadu_ps(s[i + 4]), 1), _mm256_insertf128_ps(_mm256_castps128_ps256(_mm_loadu_ps(w + 4 * (i))), _mm_loadu_ps(w + 4 * (i + 4)), 1))
    return _mm256_hadd_ps(_mm256_hadd_ps(H2(0), H2(1)), _mm256_hadd_ps(H2(2), H2(3)));
#undef H2
}
INL void rgba(u8 *o, vf r, vf g, vf b, vf a)                                                                      /* 0〜255 に収めて、端数は切り捨て */
{
    const vf z = _mm256_setzero_ps(), m = _mm256_set1_ps(255.0f);
#define Q(v) _mm256_cvttps_epi32(_mm256_min_ps(_mm256_max_ps(v, z), m))
    _mm256_storeu_si256((__m256i *)o, _mm256_or_si256(_mm256_or_si256(Q(r), _mm256_slli_epi32(Q(g), 8)), _mm256_or_si256(_mm256_slli_epi32(Q(b), 16), _mm256_slli_epi32(Q(a), 24))));
#undef Q
}
#else
typedef struct { float v[8]; } vf;
#define EACH(e) vf r; for (int i = 0; i < 8; i++) r.v[i] = (e); return r
INL vf ld(const float *p) { EACH(p[i]); }
INL void st(float *p, vf a) { for (int i = 0; i < 8; i++) p[i] = a.v[i]; }
INL vf set1(float a) { EACH(a); }
INL vf add(vf a, vf b) { EACH(a.v[i] + b.v[i]); }
INL vf sub(vf a, vf b) { EACH(a.v[i] - b.v[i]); }
INL vf mul(vf a, vf b) { EACH(a.v[i] * b.v[i]); }
INL vf dvd(vf a, vf b) { EACH(a.v[i] / b.v[i]); }
INL vf vmin(vf a, vf b) { EACH(MIN(a.v[i], b.v[i])); }
INL vf vmax(vf a, vf b) { EACH(MAX(a.v[i], b.v[i])); }
INL vf fma_(vf a, vf b, vf c) { EACH(a.v[i] * b.v[i] + c.v[i]); }
INL vf exp2i(vf n) { EACH(ldexpf(1.0f, (int)n.v[i])); }
INL vf rnd(vf a) { EACH(floorf(a.v[i] + 0.5f)); }
INL void tr8(const float *const *r, I o, vf *c) { for (int i = 0; i < 8; i++) for (int j = 0; j < 8; j++) c[i].v[j] = r[j][o + i]; }
INL vf dot4x8(const float *const *s, const float *w) { EACH(s[i][0] * w[4 * i] + s[i][1] * w[4 * i + 1] + s[i][2] * w[4 * i + 2] + s[i][3] * w[4 * i + 3]); }
INL void rgba(u8 *o, vf r, vf g, vf b, vf a) { const vf *q[4]; q[0] = &r; q[1] = &g; q[2] = &b; q[3] = &a; for (int i = 0; i < 8; i++) for (int c = 0; c < 4; c++) { float v = q[c]->v[i]; o[4 * i + c] = (u8)(v < 0 ? 0 : v > 255 ? 255 : v); } }
#endif
INL vf clip(vf a, float lo, float hi) { return vmin(vmax(a, set1(lo)), set1(hi)); }
INL vf mix(vf a, vf b, vf t) { return fma_(t, sub(b, a), a); }                                                    /* a + t (b - a) */
INL vf sm(float a, float b, vf x) { vf w = clip(mul(sub(x, set1(a)), set1(1.0f / (b - a))), 0.0f, 1.0f); return mul(mul(w, w), sub(set1(3.0f), add(w, w))); }
INL vf vexp(vf x)                                                                                                 /* exp（x <= 0。誤差 1e-7） */
{
    vf n, r, p; x = vmax(x, set1(-80.0f)); n = rnd(mul(x, set1(1.44269504088896341f))); r = fma_(n, set1(-0.693359375f), x); r = fma_(n, set1(2.12194440e-4f), r);
    p = set1(1.9875691500e-4f); p = fma_(p, r, set1(1.3981999507e-3f)); p = fma_(p, r, set1(8.3334519073e-3f)); p = fma_(p, r, set1(4.1665795894e-2f)); p = fma_(p, r, set1(1.6666665459e-1f)); p = fma_(p, r, set1(5.0000001201e-1f));
    return mul(add(add(mul(mul(p, r), r), r), set1(1.0f)), exp2i(n));
}
static void *buf(size_t n) { return malloc(n + 64); }
INL I refl(I i, I n) { if (n == 1) return 0; i %= 2 * n; if (i < 0) i += 2 * n; return i >= n ? 2 * n - 1 - i : i; }   /* 端は折り返し（scipy の reflect） */

/* ================================================================ ぼかし（scipy.ndimage.gaussian_filter1d と 1 ビットも同じ） */
/* out[i] = w[0] * p0[i] + Σ_{j = r..1} (pm[j][i] + pp[j][i]) * w[j]。足す順も、途中の桁（倍精度）も scipy と同じ */
INL void symRow(float *RST o, const float *const *m, const float *const *p, const double *w, int r, I n)
{
    I x = 0;
#if defined(__AVX2__)
    for (; x + 16 <= n; x += 16) {
        __m256d c = _mm256_set1_pd(w[0]), a0 = _mm256_mul_pd(_mm256_cvtps_pd(_mm_loadu_ps(m[0] + x)), c), a1 = _mm256_mul_pd(_mm256_cvtps_pd(_mm_loadu_ps(m[0] + x + 4)), c), a2 = _mm256_mul_pd(_mm256_cvtps_pd(_mm_loadu_ps(m[0] + x + 8)), c), a3 = _mm256_mul_pd(_mm256_cvtps_pd(_mm_loadu_ps(m[0] + x + 12)), c);
        for (int j = r; j > 0; j--) {
            const float *a = m[j] + x, *b = p[j] + x; c = _mm256_set1_pd(w[j]);
#define S(k, v) v = _mm256_add_pd(v, _mm256_mul_pd(_mm256_add_pd(_mm256_cvtps_pd(_mm_loadu_ps(a + k)), _mm256_cvtps_pd(_mm_loadu_ps(b + k))), c))
            S(0, a0); S(4, a1); S(8, a2); S(12, a3);
#undef S
        }
        _mm_storeu_ps(o + x, _mm256_cvtpd_ps(a0)); _mm_storeu_ps(o + x + 4, _mm256_cvtpd_ps(a1)); _mm_storeu_ps(o + x + 8, _mm256_cvtpd_ps(a2)); _mm_storeu_ps(o + x + 12, _mm256_cvtpd_ps(a3));
    }
#endif
    for (; x < n; x++) { double t = (double)m[0][x] * w[0]; for (int j = r; j > 0; j--) t += ((double)m[j][x] + (double)p[j][x]) * w[j]; o[x] = (float)t; }
}

/* 1 つの向きのぼかし。w: 真ん中からの重み（0〜r）。a〜b: 受け持つ範囲（向きが z なら y の、それ以外は z の区間） */
API int hv_gauss1(const float *src, float *dst, const int32_t *n3, int ax, const double *w, int r, int a, int b)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], n = n3[ax]; const float **m = (const float **)buf(sizeof(void *) * 2 * (size_t)(r + 1)), **p = m + r + 1; float *L = NULL; if (!m) return -1;
    if (ax == 2) { L = (float *)buf(sizeof(float) * (size_t)(nx + 2 * r)); if (!L) { free(m); return -1; } }
    for (I u = a; u < b; u++) {
        if (ax == 2) for (I y = 0; y < ny; y++) {
            const float *s = src + (u * ny + y) * nx; memcpy(L + r, s, sizeof(float) * (size_t)nx); for (I i = 1; i <= r; i++) { L[r - i] = s[refl(-i, nx)]; L[r + nx - 1 + i] = s[refl(nx - 1 + i, nx)]; }
            for (I j = 0; j <= r; j++) { m[j] = L + r - j; p[j] = L + r + j; }
            symRow(dst + (u * ny + y) * nx, m, p, w, r, nx);
        }
        else {
            I step = ax == 0 ? ny * nx : nx, o = ax == 0 ? u * nx : u * ny * nx;
            for (I i = 0; i < n; i++) { for (I j = 0; j <= r; j++) { m[j] = src + o + refl(i - j, n) * step; p[j] = src + o + refl(i + j, n) * step; } symRow(dst + o + i * step, m, p, w, r, nx); }
        }
    }
    free(L); free(m); (void)nz; return 0;
}

/* ---- 速いぼかし（単精度。上との差は 100 万分の 1 くらい）。2 回に分ける: ① 面内（y・x）を 1 枚ずつ ② z を、細い帯ごとに（手元のメモリに収まる大きさで） */
INL void symRowF(float *RST o, const float *const *m, const float *const *p, const float *w, int r, I n)
{
    I x = 0;
    for (; x + 16 <= n; x += 16) { vf a = mul(ld(m[0] + x), set1(w[0])), b = mul(ld(m[0] + x + 8), set1(w[0])); for (int j = 1; j <= r; j++) { vf c = set1(w[j]); a = fma_(add(ld(m[j] + x), ld(p[j] + x)), c, a); b = fma_(add(ld(m[j] + x + 8), ld(p[j] + x + 8)), c, b); } st(o + x, a); st(o + x + 8, b); }
    for (; x < n; x++) { float t = m[0][x] * w[0]; for (int j = 1; j <= r; j++) t += (m[j][x] + p[j][x]) * w[j]; o[x] = t; }
}
#define GR 96
/* ①: 出力の z0〜z1 枚。idx があれば、番号 → 値（lut）に置きかえながら */
API int hv_gaussxy(const float *src, const int16_t *idx, const float *lut, float *dst, const int32_t *n3, const float *wy, int ry, const float *wx, int rx, int z0, int z1)
{
    I ny = n3[1], nx = n3[2], P = ny * nx; const float *m[GR + 1], *p[GR + 1]; float *t = NULL, *L; if (ry > GR || rx > GR) return -2;
    t = (float *)buf(sizeof(float) * (size_t)(P + nx + 2 * GR)); if (!t) return -1;
    L = t + P + GR;
    for (I z = z0; z < z1; z++) {
        const float *s; float *d = dst + z * P; if (idx) { const int16_t *q = idx + z * P; int16_t a = q[0], b = a; for (I i = 0; i < P; i++) { a = MIN(a, q[i]); b = MAX(b, q[i]); } if (a == b) { for (I i = 0; i < P; i++) d[i] = lut[a]; continue; } for (I i = 0; i < P; i++) t[i] = lut[q[i]]; s = t; } else s = src + z * P;
        for (I y = 0; y < ny; y++) {
            float *o = d + y * nx; const float *l = s + y * nx;
            if (ry > 0) { for (int j = 0; j <= ry; j++) { m[j] = s + refl(y - j, ny) * nx; p[j] = s + refl(y + j, ny) * nx; } symRowF(L, m, p, wy, ry, nx); } else memcpy(L, l, sizeof(float) * (size_t)nx);
            if (rx > 0) { for (I j = 1; j <= rx; j++) { L[-j] = L[refl(-j, nx)]; L[nx - 1 + j] = L[refl(nx - 1 + j, nx)]; } for (int j = 0; j <= rx; j++) { m[j] = L - j; p[j] = L + j; } symRowF(o, m, p, wx, rx, nx); } else memcpy(o, L, sizeof(float) * (size_t)nx);
        }
    }
    free(t); return 0;
}
/* ②: その場で。y0〜y1 行。g があれば、終わった所から g ± tol の中に収める */
API int hv_gaussz(float *v, const int32_t *n3, const float *w, int r, int y0, int y1, const float *lim, float tol)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], P = ny * nx, B = 16, K = 2 * r + 1; const float *m[GR + 1], *p[GR + 1]; float *R; if (r < 1) return 0; if (r > GR) return -2;
    R = (float *)buf(sizeof(float) * (size_t)(K * B * nx)); if (!R) return -1;
    for (I y = y0; y < y1; y += B) {
        I n = MIN(B, y1 - y) * nx; float *g = v + y * nx;                              /* R: 元の値の控え（z を K で割った余りの所）。z ± r が入っている */
        for (I z = 0; z < MIN(nz, (I)r); z++) memcpy(R + (z % K) * n, g + z * P, sizeof(float) * (size_t)n);
        for (I z = 0; z < nz; z++) {
            if (z + r < nz) memcpy(R + ((z + r) % K) * n, g + (z + r) * P, sizeof(float) * (size_t)n);
            for (int j = 0; j <= r; j++) { m[j] = R + (refl(z - j, nz) % K) * n; p[j] = R + (refl(z + j, nz) % K) * n; }
            symRowF(g + z * P, m, p, w, r, n);
            if (lim) { const float *RST c = lim + z * P + y * nx; float *RST o = g + z * P; for (I x = 0; x < n; x++) { float a = c[x] - tol, b = c[x] + tol, t = o[x]; t = t > a ? t : a; o[x] = t < b ? t : b; } }
        }
    }
    free(R); return 0;
}

/* ================================================================ 近い所だけの距離（2 乗）: f[i] = min(f[i + k] + c[|k|]) を 3 つの向きに */
#define NEAR(NAME, T, VT, VN, LD, ST, ADD, VMIN, SET)                                                                                    \
static void NAME##Row(T *RST o, const T *const *s, const T *c, int k, I n, T top)                                                               \
{                                                                                                                                        \
    I x = 0;                                                                                                                             \
    for (; x + VN <= n; x += VN) { VT v = VMIN(SET(top), ADD(LD(s[0] + x), SET(c[0]))); for (int j = 1; j < k; j++) v = VMIN(v, ADD(LD(s[j] + x), SET(c[j]))); ST(o + x, v); }        \
    for (; x < n; x++) { T v = (T)(s[0][x] + c[0]); v = MIN(v, top); for (int j = 1; j < k; j++) { T q = (T)(s[j][x] + c[j]); v = MIN(v, q); } o[x] = v; }   \
}                                                                                                                                        \
/* f（nz, ny, nx）をその場で書きかえる。R: 向きごとの届く画素・cost: 向きごとの |k| の表・top: 「無い」の値 */                            \
static int NAME(T *f, I nz, I ny, I nx, const int32_t *R, const T *const *cost, T top)                                                    \
{                                                                                                                                        \
    I mx = MAX(MAX(nz, ny), nx); int rm = MAX(MAX(R[0], R[1]), R[2]); const T **s = (const T **)buf(sizeof(void *) * (size_t)(2 * rm + 1)); T *c = (T *)buf(sizeof(T) * (size_t)(2 * rm + 1)), *t = (T *)buf(sizeof(T) * (size_t)((mx + 2 * rm) * MAX(nx, 1))); u8 *any = (u8 *)buf((size_t)MAX(nz, ny)); \
    if (!s || !c || !t || !any) { free((void *)s); free(c); free(t); free(any); return -1; }                                                                       \
    for (int ax = 0; ax < 2; ax++) {                                                                                                     \
        I n = ax ? ny : nz, m = ax ? nz : ny, step = ax ? nx : ny * nx; int r = (int)MIN((I)R[ax], n - 1); if (r < 1) continue;           \
        for (I u = 0; u < m; u++) {                                                                                                      \
            T *g = f + (ax ? u * ny * nx : u * nx); I first = n, last = -1;                                                              \
            for (I i = 0; i < n; i++) { const T *q = g + i * step; T v = top; for (I x = 0; x < nx; x++) v = MIN(v, q[x]); any[i] = v < top; if (any[i]) { if (first == n) first = i; last = i; } memcpy(t + i * nx, q, sizeof(T) * (size_t)nx); } \
            if (last < 0) continue;                                                                                                      \
            for (I i = MAX(0, first - r); i < MIN(n, last + r + 1); i++) {                                                               \
                int k = 0; for (I j = MAX(0, i - r); j <= MIN(n - 1, i + r); j++) if (any[j]) { s[k] = t + j * nx; c[k++] = cost[ax][j > i ? j - i : i - j]; } \
                if (k) NAME##Row(g + i * step, s, c, k, nx, top);                                                                            \
            }                                                                                                                            \
        }                                                                                                                                \
    }                                                                                                                                    \
    { int r = (int)MIN((I)R[2], nx - 1); if (r > 0) for (I u = 0; u < nz * ny; u++) {                                                     \
        T *g = f + u * nx, v = top; for (I x = 0; x < nx; x++) v = MIN(v, g[x]); if (!(v < top)) continue;                               \
        for (I x = 0; x < r; x++) t[x] = t[nx + r + x] = top; memcpy(t + r, g, sizeof(T) * (size_t)nx);                                   \
        for (int j = -r; j <= r; j++) { s[j + r] = t + r + j; c[j + r] = cost[2][j < 0 ? -j : j]; }                                       \
        NAME##Row(g, s, c, 2 * r + 1, nx, top);                                                                                              \
    } }                                                                                                                                  \
    free((void *)s); free(c); free(t); free(any); return 0;                                                                              \
}
#if defined(__AVX2__)
INL __m256i ldi(const int16_t *p) { return _mm256_loadu_si256((const __m256i *)p); }
INL void sti(int16_t *p, __m256i v) { _mm256_storeu_si256((__m256i *)p, v); }
NEAR(near16, int16_t, __m256i, 16, ldi, sti, _mm256_add_epi16, _mm256_min_epi16, _mm256_set1_epi16)
NEAR(nearF, float, __m256, 8, ld, st, add, vmin, set1)
#else
#define ID(p) (*(p))
#define PUT(p, v) (*(p) = (v))
#define PLUS(a, b) ((a) + (b))
#define SAME(a) (a)
NEAR(near16, int16_t, int16_t, 1, ID, PUT, PLUS, MIN, SAME)
NEAR(nearF, float, float, 1, ID, PUT, PLUS, MIN, SAME)
#endif

/* 0 でない所を含む範囲。無ければ 0 を返す */
static int bbox(const u8 *m, I nz, I ny, I nx, I z0, I z1, I *b)
{
    I y0 = ny, y1 = -1, x0 = nx, x1 = -1; 
    for (I z = z0; z < z1; z++) for (I y = 0; y < ny; y++) {
        const u8 *p = m + (z * ny + y) * nx; I a = 0, c = nx; uint64_t v;
        for (; a + 8 <= nx; a += 8) { memcpy(&v, p + a, 8); if (v) break; }
        while (a < nx && !p[a]) a++;
        if (a == nx) continue;
        while (!p[c - 1]) c--;
        if (y < y0) y0 = y; 
        if (y > y1) y1 = y; 
        if (a < x0) x0 = a; 
        if (c - 1 > x1) x1 = c - 1;
    }
    b[0] = y0; b[1] = y1 + 1; b[2] = x0; b[3] = x1 + 1; (void)nz; return y1 >= 0;
}

/* m から決まった距離の中か（common._withinMM の、体軸の向きの塊 1 つ）。out は 0 で埋めて渡す。R: 届く画素・pad: 余白・sq: 画素の大きさの 2 乗の比（同じ大きさなら 1, 1, 1）・lim: 距離の 2 乗の上限 */
API int hv_within(const u8 *m, u8 *out, const int32_t *n3, int a, int b, const int32_t *R, const int32_t *pad, int same, const double *sp2, double lim)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], z0 = MAX(0, a - pad[0]), z1 = MIN(nz, (I)b + pad[0]), q[4]; int e = 0; if (!bbox(m, nz, ny, nx, z0, z1, q)) return 0;
    I y0 = MAX(0, q[0] - pad[1]), y1 = MIN(ny, q[1] + pad[1]), x0 = MAX(0, q[2] - pad[2]), x1 = MIN(nx, q[3] + pad[2]), kz = z1 - z0, ky = y1 - y0, kx = x1 - x0, N = kz * ky * kx; int rm = MAX(MAX(R[0], R[1]), R[2]);
    if (same) {
        int16_t *f = (int16_t *)buf(2 * (size_t)N), *c = (int16_t *)buf(2 * (size_t)(rm + 1)); const int16_t *C[3]; int16_t L = (int16_t)lim; if (!f || !c) { free(f); free(c); return -1; }
        for (int k = 0; k <= rm; k++) c[k] = (int16_t)(k * k);
        C[0] = C[1] = C[2] = c; for (I z = 0; z < kz; z++) for (I y = 0; y < ky; y++) { const u8 *s = m + ((z + z0) * ny + y + y0) * nx + x0; int16_t *o = f + (z * ky + y) * kx; for (I x = 0; x < kx; x++) o[x] = s[x] ? 0 : 16000; }
        e = near16(f, kz, ky, kx, R, C, 16000);
        if (!e) for (I z = a; z < b; z++) for (I y = 0; y < ky; y++) { const int16_t *s = f + ((z - z0) * ky + y) * kx; u8 *o = out + (z * ny + y + y0) * nx + x0; for (I x = 0; x < kx; x++) o[x] = s[x] <= L; }
        free(f); free(c);
    } else {
        float *f = (float *)buf(4 * (size_t)N), *c = (float *)buf(12 * (size_t)(rm + 1)), L = (float)lim; const float *C[3]; if (!f || !c) { free(f); free(c); return -1; }
        for (int i = 0; i < 3; i++) { C[i] = c + i * (rm + 1); for (int k = 0; k <= R[i]; k++) { double d = k * sp2[i]; c[i * (rm + 1) + k] = (float)(d * d); } }
        for (I z = 0; z < kz; z++) for (I y = 0; y < ky; y++) { const u8 *s = m + ((z + z0) * ny + y + y0) * nx + x0; float *o = f + (z * ky + y) * kx; for (I x = 0; x < kx; x++) o[x] = s[x] ? 0.0f : 1e9f; }
        e = nearF(f, kz, ky, kx, R, C, 1e9f);
        if (!e) for (I z = a; z < b; z++) for (I y = 0; y < ky; y++) { const float *s = f + ((z - z0) * ky + y) * kx; u8 *o = out + (z * ny + y + y0) * nx + x0; for (I x = 0; x < kx; x++) o[x] = s[x] <= L; }
        free(f); free(c);
    }
    return e;
}

/* いちばん近い所までの距離（とそのラベル）: vr_compose.edtNear の塊 1 つ。d は 999・L は 0 で埋めて渡す。n: 届く画素・S: ラベルを下の桁に入れる時は 32・kmax: 距離の 2 乗の上限・T: 2 乗 → mm の表（kmax + 2 個） */
API int hv_edt(const u8 *m, const int16_t *lab, float *d, int16_t *L, const int32_t *n3, int a, int b, int pad, int n, int kmax, const float *T)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], z0 = MAX(0, a - pad), z1 = MIN(nz, (I)b + pad), q[4]; int S = lab ? 32 : 1, e; if (!bbox(m, nz, ny, nx, z0, z1, q)) return 0;
    I y0 = MAX(0, q[0] - pad), y1 = MIN(ny, q[1] + pad), x0 = MAX(0, q[2] - pad), x1 = MIN(nx, q[3] + pad), kz = z1 - z0, ky = y1 - y0, kx = x1 - x0; int32_t R[3]; const int16_t *C[3];
    int16_t *f = (int16_t *)buf(2 * (size_t)(kz * ky * kx)), *c = (int16_t *)buf(2 * (size_t)(n + 1)); if (!f || !c) { free(f); free(c); return -1; }
    for (int k = 0; k <= n; k++) c[k] = (int16_t)(S * k * k);
    C[0] = C[1] = C[2] = c; R[0] = R[1] = R[2] = n;
    for (I z = 0; z < kz; z++) for (I y = 0; y < ky; y++) { I i = ((z + z0) * ny + y + y0) * nx + x0; const u8 *s = m + i; int16_t *o = f + (z * ky + y) * kx; if (lab) { const int16_t *g = lab + i; for (I x = 0; x < kx; x++) o[x] = s[x] ? g[x] : 16000; } else for (I x = 0; x < kx; x++) o[x] = s[x] ? 0 : 16000; }
    e = near16(f, kz, ky, kx, R, C, 16000);
    if (!e) for (I z = a; z < b; z++) for (I y = 0; y < ky; y++) {
        const int16_t *s = f + ((z - z0) * ky + y) * kx; I i = (z * ny + y + y0) * nx + x0; float *o = d + i;
        if (lab) { int16_t *g = L + i; for (I x = 0; x < kx; x++) { int v = s[x] >> 5; g[x] = v > kmax ? 0 : (int16_t)(s[x] & 31); o[x] = T[MIN(v, kmax + 1)]; } }
        else for (I x = 0; x < kx; x++) o[x] = T[MIN(s[x], kmax + 1)];
    }
    free(f); free(c); return e;
}

/* ================================================================ 縁を残して、ざらつきだけをならす（logic_vrbake.edgeKeep と同じ式） */
INL void boxRow(float *RST o, const float *const *s, int k, float q, I n) { I x = 0; for (; x + 8 <= n; x += 8) { vf v = ld(s[0] + x); for (int j = 1; j < k; j++) v = add(v, ld(s[j] + x)); st(o + x, mul(v, set1(q))); } for (; x < n; x++) { float v = s[0][x]; for (int j = 1; j < k; j++) v += s[j][x]; o[x] = v * q; } }
/* 1 枚（ny, nx）を、縦・横の順に平均する（その場で）。t: ny × nx、L: nx + 2r の手元の場所 */
static void box2(float *g, float *t, float *L, I ny, I nx, int sy, int sx)
{
    const float *s[64];
    if (sy > 1) { int r = sy / 2; for (I y = 0; y < ny; y++) { for (int j = 0; j < sy; j++) s[j] = g + refl(y + j - r, ny) * nx; boxRow(t + y * nx, s, sy, 1.0f / sy, nx); } } else memcpy(t, g, sizeof(float) * (size_t)(ny * nx));
    if (sx > 1) { int r = sx / 2; for (I y = 0; y < ny; y++) { const float *q = t + y * nx; memcpy(L + r, q, sizeof(float) * (size_t)nx); for (I i = 1; i <= r; i++) { L[r - i] = q[refl(-i, nx)]; L[r + nx - 1 + i] = q[refl(nx - 1 + i, nx)]; } for (int j = 0; j < sx; j++) s[j] = L + j; boxRow(g + y * nx, s, sx, 1.0f / sx, nx); } } else memcpy(g, t, sizeof(float) * (size_t)(ny * nx));
}
API int hv_edgekeep(const float *a, float *out, const int32_t *n3, const int32_t *size, double eps_, int za, int zb)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], P = ny * nx; int sz = size[0], r = sz / 2, K = zb - za + 2 * r; float eps = (float)eps_; const float *s[64]; size_t B = sizeof(float) * (size_t)P; if (sz > 63 || size[1] > 63 || size[2] > 63) return -2;
    float *k = (float *)buf(B * (size_t)K), *b = (float *)buf(B * (size_t)K), *t = (float *)buf(B), *u = (float *)buf(B), *v = (float *)buf(B), *L = (float *)buf(sizeof(float) * (size_t)(nx + 128)), *sq = (float *)buf(B * (size_t)sz); int *own = (int *)buf(sizeof(int) * (size_t)sz), e = -1;
    if (!k || !b || !t || !u || !v || !L || !sq || !own) goto end;
    for (int i = 0; i < sz; i++) own[i] = -1;
    for (int i = 0; i < K; i++) {                                                     /* i: za - r + i 枚目の k と m (1 - k)（端の外は折り返し = 同じ値になる） */
        I z = refl(za - r + i, nz); for (int j = 0; j < sz; j++) s[j] = a + refl(z + j - r, nz) * P; boxRow(u, s, sz, 1.0f / sz, P);
        for (int j = 0; j < sz; j++) { int y = (int)refl(z + j - r, nz), c = y % sz; float *q = sq + c * P; if (own[c] != y) { const float *w = a + y * P; for (I x = 0; x < P; x++) q[x] = w[x] * w[x]; own[c] = y; } s[j] = q; }
        boxRow(v, s, sz, 1.0f / sz, P); box2(u, t, L, ny, nx, size[1], size[2]); box2(v, t, L, ny, nx, size[1], size[2]);
        { float *RST p = k + i * P, *RST q = b + i * P; for (I x = 0; x < P; x++) { float m = u[x], w = v[x] - m * m; w = w > 0.0f ? w : 0.0f; w = w / (w + eps); p[x] = w; q[x] = m * (1.0f - w); } }
    }
    for (I z = za; z < zb; z++) {
        for (int j = 0; j < sz; j++) s[j] = k + (z - za + j) * P;
        boxRow(u, s, sz, 1.0f / sz, P); for (int j = 0; j < sz; j++) s[j] = b + (z - za + j) * P;
        boxRow(v, s, sz, 1.0f / sz, P); box2(u, t, L, ny, nx, size[1], size[2]); box2(v, t, L, ny, nx, size[1], size[2]);
        { const float *w = a + z * P; float *RST o = out + z * P; for (I x = 0; x < P; x++) o[x] = u[x] * w[x] + v[x]; }
    }
    e = 0;
end: free(k); free(b); free(t); free(u); free(v); free(L); free(sq); free(own); return e;
}

/* ================================================================ 格子を移す・色を塗る（vr_compose の Pull・tone・_paint と同じ式） */
/* 1 つの向きの重み。出力の i 番目 = Σ_j w[i][j] * 元の画素[base[i] + j]（元の外は端の値）。横の向きの重みだけは、4 つずつの組 [j / 4][i][4] の並び */
typedef struct { const int32_t *base; const float *w; int32_t k, n, len, pad; } Tap;
#define NCH 24
#ifndef BZ
#define BZ 24
#define BY 24
#define BX 48
#endif
typedef struct {                                                                      /* 何枚かの地図を、1 行ずつ同時に写す */
    int nc, ng; const float *src[NCH]; I sy, sx; const Tap *t; int z, y0, y1, x0, x1, nx, NX, ylo, KY, xlo, KX; float *Z, *R, *C, *O, *wx; int32_t *bx;
} Pull;

INL I lim_(I i, I n) { return i < 0 ? 0 : i >= n ? n - 1 : i; }
static void wsum(float *RST o, const float *const *s, const float *w, int k, I n)
{
    I x = 0;
    for (; x + 16 <= n; x += 16) { vf a = mul(ld(s[0] + x), set1(w[0])), b = mul(ld(s[0] + x + 8), set1(w[0])); for (int j = 1; j < k; j++) { vf q = set1(w[j]); a = fma_(ld(s[j] + x), q, a); b = fma_(ld(s[j] + x + 8), q, b); } st(o + x, a); st(o + x + 8, b); }
    for (; x < n; x++) { float a = s[0][x] * w[0]; for (int j = 1; j < k; j++) a += s[j][x] * w[j]; o[x] = a; }
}
static void span(const Tap *t, int a, int b, int *lo, int *hi) { int p = t->base[a], q = p; for (int i = a; i < b; i++) { p = MIN(p, t->base[i]); q = MAX(q, t->base[i]); } *lo = p; *hi = q + t->k; }

/* 準備。戻り値 0 = よい。地図 src[c]（sz, sy, sx）・重み t[3]（z, y, x） */
static int pullOpen(Pull *P, const float *const *src, int nc, int sy, int sx, const Tap *t, int y0, int y1, int x0, int x1)
{
    int hi, kw = t[2].k / 4; size_t n; float *b; P->nc = nc; P->ng = (nc + 7) / 8; P->sy = sy; P->sx = sx; P->t = t; P->y0 = y0; P->y1 = y1; P->x0 = x0; P->x1 = x1; P->nx = x1 - x0; P->NX = (P->nx + 7) & ~7; for (int c = 0; c < nc; c++) P->src[c] = src[c];
    span(t + 1, y0, y1, &P->ylo, &hi); P->KY = hi - P->ylo; span(t + 2, x0, x1, &P->xlo, &hi); P->KX = (hi - P->xlo + 7) & ~7;
    n = (size_t)nc * (size_t)P->KY * (size_t)P->KX + 8 * (size_t)P->ng * (size_t)(2 * P->KX + P->NX) + 4 * (size_t)kw * (size_t)P->NX + (size_t)P->NX + 64; b = (float *)buf(sizeof(float) * n); if (!b) return -1;
    P->Z = b; b += (size_t)nc * (size_t)P->KY * (size_t)P->KX; P->R = b; b += 8 * (size_t)P->ng * (size_t)P->KX; P->C = b; b += 8 * (size_t)P->ng * (size_t)P->KX; P->O = b; b += 8 * (size_t)P->ng * (size_t)P->NX; P->wx = b; b += 4 * (size_t)kw * (size_t)P->NX; P->bx = (int32_t *)b;
    memset(P->R, 0, sizeof(float) * 8 * (size_t)P->ng * (size_t)P->KX);
    for (int x = 0; x < P->NX; x++) { int i = x0 + MIN(x, P->nx - 1); P->bx[x] = t[2].base[i] - P->xlo; for (int q = 0; q < kw; q++) memcpy(P->wx + 4 * (q * P->NX + x), t[2].w + 4 * ((I)q * t[2].len + i), 16); }
    return 0;
}
static void pullClose(Pull *P) { free(P->Z); }

/* 出力の z 枚目の準備: 元の何枚かを混ぜて 1 枚に */
static void pullSlice(Pull *P, int z)
{
    const Tap *t = P->t; int k = t[0].k; const float *w = t[0].w + (I)z * k, *s[64]; I a = MAX(0, P->xlo), b = MIN(P->sx, (I)P->xlo + P->KX), ofs = a - P->xlo, n = b - a;
    for (int c = 0; c < P->nc; c++) for (int y = 0; y < P->KY; y++) {
        I yy = lim_((I)P->ylo + y, P->sy); float *o = P->Z + ((I)c * P->KY + y) * P->KX; for (int j = 0; j < k; j++) s[j] = P->src[c] + (lim_((I)t[0].base[z] + j, t[0].n) * P->sy + yy) * P->sx + a;
        wsum(o + ofs, s, w, k, n); for (I x = 0; x < ofs; x++) o[x] = o[ofs]; 
        for (I x = ofs + n; x < P->KX; x++) o[x] = o[ofs + n - 1];
    }
}
/* y 行目を out[c]（c 枚目の NX 個）へ */
static void pullRow(Pull *P, int y, float *const *out)
{
    const Tap *t = P->t; int k = t[1].k, kx = t[2].k, KX = P->KX, NX = P->NX; const float *w = t[1].w + (I)y * k, *s[64]; I b = t[1].base[y] - P->ylo;
    for (int c = 0; c < P->nc; c++) { for (int j = 0; j < k; j++) s[j] = P->Z + ((I)c * P->KY + b + j) * KX; wsum(P->R + (I)c * KX, s, w, k, KX); }
    if (P->nc <= 3) {                                                                 /* 少ない時: 1 枚ずつ */
        for (int c = 0; c < P->nc; c++) { const float *r = P->R + (I)c * KX; for (int x = 0; x < NX; x += 8) { vf v; for (int i = 0; i < 8; i++) s[i] = r + P->bx[x + i]; v = dot4x8(s, P->wx + 4 * x); for (int q = 4; q < kx; q += 4) { for (int i = 0; i < 8; i++) s[i] += 4; v = add(v, dot4x8(s, P->wx + (I)q * NX + 4 * x)); } st(out[c] + x, v); } }
        return;
    }
    for (int g = 0; g < P->ng; g++) {                                                 /* 8 枚ずつ、画素ごとに並べ直して同時に */
        vf v[8]; float *C = P->C, *O = P->O; for (int i = 0; i < 8; i++) s[i] = P->R + (I)(8 * g + i) * KX;
        for (int x = 0; x < KX; x += 8) { tr8(s, x, v); for (int i = 0; i < 8; i++) st(C + 8 * (x + i), v[i]); }
        for (int x = 0; x < P->nx; x++) { const float *q = C + 8 * (I)P->bx[x]; vf a = mul(ld(q), set1(P->wx[4 * x])); for (int j = 1; j < kx; j++) a = fma_(ld(q + 8 * j), set1(P->wx[(I)(j / 4) * 4 * NX + 4 * x + j % 4]), a); st(O + 8 * x, a); }
        for (int x = P->nx; x < NX; x++) memcpy(O + 8 * x, O + 8 * (P->nx - 1), 32);
        for (int x = 0; x < NX; x += 8) { const float *p[8]; for (int i = 0; i < 8; i++) p[i] = O + 8 * (x + i); tr8(p, 0, v); for (int i = 0; i < 8 && 8 * g + i < P->nc; i++) st(out[8 * g + i] + x, v[i]); }
    }
}

/* 1 枚の地図 a（n3）を、出力の格子の z0〜z1 へ写す */
API int hv_pull(const float *a, const int32_t *n3, const Tap *t, float *out, int z0, int z1)
{
    Pull P; int ny = t[1].len, nx = t[2].len, e = 0; const int Y = 64, X = 256; float *L, *p; if (pullOpen(&P, &a, 1, n3[1], n3[2], t, 0, MIN(ny, 1), 0, MIN(nx, 1))) return -1; pullClose(&P); L = (float *)buf(sizeof(float) * (size_t)(X + 8)); if (!L) return -1; p = L;
    for (int y0 = 0; y0 < ny && !e; y0 += Y) for (int x0 = 0; x0 < nx && !e; x0 += X) {
        int y1 = MIN(ny, y0 + Y), x1 = MIN(nx, x0 + X); if (pullOpen(&P, &a, 1, n3[1], n3[2], t, y0, y1, x0, x1)) { e = -1; break; }
        for (int z = z0; z < z1; z++) { pullSlice(&P, z); for (int y = y0; y < y1; y++) { pullRow(&P, y, &p); memcpy(out + (((I)z - z0) * ny + y) * nx + x0, L, sizeof(float) * (size_t)(x1 - x0)); } }
        pullClose(&P);
    }
    free(L); return e;
}

enum { cB, cWT, cWB, cOB, cAT, cAB, cC0, cC1, cC2, cT0, cT1, cT2, cBONE, cQ, cL, cNOCALC, cGATE, cMETAL, cTINT, cFT, cN };
typedef struct {
    const float *map[cN]; int32_t cn[4]; Tap tc[3];                                   /* 粗い地図と、出力への重み */
    const float *hu, *hard; int32_t fn[4]; Tap tf[3], tb[3], tx[3];                   /* 細かい CT・硬い画素の割合。tb: 骨の所だけ（少しならす） */
    const u8 *hc;                                                                     /* 硬い画素のある所（粗い地図と同じ形。無ければ NULL） */
    float myo, fat, vm, vc, fatCol[3], metalCol[3], calcCol[3]; int32_t outer, mode; /* mode 0: 色を塗る / 1: 濃さだけ（hu・hard は出力と同じ格子） */
    u8 *out; float *T, *K; int32_t on[4];
} Paint;

/* 粗い地図の箱 [a, b) の中の、いちばん大きい値が e を超えるか */
static int over(const float *m, I sy, I sx, const int *a, const int *b, float e)
{
    for (I z = a[0]; z < b[0]; z++) for (I y = a[1]; y < b[1]; y++) { const float *q = m + (z * sy + y) * sx; float h = q[a[2]]; for (I x = a[2]; x < b[2]; x++) h = h > q[x] ? h : q[x]; if (h > e) return 1; }
    return 0;
}
static int overB(const u8 *m, I sy, I sx, const int *a, const int *b)
{
    for (I z = a[0]; z < b[0]; z++) for (I y = a[1]; y < b[1]; y++) { const u8 *q = m + (z * sy + y) * sx; u8 v = 0; for (I x = a[2]; x < b[2]; x++) v |= q[x]; if (v) return 1; }
    return 0;
}
static int paint1(const Paint *p, const int32_t *b);
/* 出力の箱 b = (z0, z1, y0, y1, x0, x1) を塗る。中をもっと小さな箱に分けて、何も映らない箱は 0 で埋めるだけ */
API int hv_paint(const Paint *p, const int32_t *b)
{
    for (int z = b[0]; z < b[1]; z += BZ) for (int y = b[2]; y < b[3]; y += BY) for (int x = b[4]; x < b[5]; x += BX) {
        int32_t c[6]; int l[3], h[3], e; c[0] = z; c[1] = MIN(b[1], z + BZ); c[2] = y; c[3] = MIN(b[3], y + BY); c[4] = x; c[5] = MIN(b[5], x + BX);
        for (int a = 0; a < 3; a++) { span(p->tc + a, c[2 * a], c[2 * a + 1], l + a, h + a); l[a] = (int)lim_(l[a], p->cn[a]); h[a] = (int)lim_(h[a] - 1, p->cn[a]) + 1; }
        if (over(p->map[cWB], p->cn[1], p->cn[2], l, h, 1e-3f) || over(p->map[cWT], p->cn[1], p->cn[2], l, h, 1e-3f) || (p->map[cBONE] && over(p->map[cBONE], p->cn[1], p->cn[2], l, h, 1e-3f)) || (p->hc && overB(p->hc, p->cn[1], p->cn[2], l, h))) { e = paint1(p, c); if (e) return e; continue; }
        for (int k = c[0]; k < c[1]; k++) for (int j = c[2]; j < c[3]; j++) { I at = ((I)k * p->on[1] + j) * p->on[2] + c[4]; size_t n = 4 * (size_t)(c[5] - c[4]); if (p->mode) { memset(p->T + at, 0, n); memset(p->K + at, 0, n); } else memset(p->out + 4 * at, 0, n); }
    }
    return 0;
}
static int paint1(const Paint *p, const int32_t *b)
{
    int z0 = b[0], z1 = b[1], y0 = b[2], y1 = b[3], x0 = b[4], x1 = b[5], nx = x1 - x0, NX = (nx + 7) & ~7, nv = 0, c0[3], c1[3], e = -1, isX, isB, mode = p->mode; I sy = p->cn[1], sx = p->cn[2]; const float *vs[NCH]; float *vo[NCH], *ch[cN], *W = (float *)buf(sizeof(float) * (size_t)NX * (cN + 8)), *H = W, *H2, *X, *tk; Pull P, F, B, D; int oP = 0, oF = 0, oB = 0, oD = 0; u8 has[cN], *line;
    const float myo = p->myo, fat = p->fat, kl = (100.0f - 40.0f) / MAX(myo - fat, 40.0f); const int outer = p->outer;
    if (!W) return -1;
    H2 = W + NX; X = H2 + NX; tk = X + NX; line = (u8 *)(tk + NX); for (int c = 0; c < cN; c++) ch[c] = W + (I)NX * (c + 8);
    for (int a = 0; a < 3; a++) { int lo, hi; span(p->tc + a, b[2 * a], b[2 * a + 1], &lo, &hi); c0[a] = (int)lim_(lo, p->cn[a]); c1[a] = (int)lim_(hi - 1, p->cn[a]) + 1; }
    isX = p->hc && overB(p->hc, sy, sx, c0, c1);
    for (int c = 0; c < cN; c++) {                                                    /* 箱の中で一様な地図は、写さずに 1 つの数で。無い・効かない地図は使わない */
        const float *m = p->map[c]; float lo, hi; has[c] = m != NULL; if (!m) continue;
        if ((mode && (c == cOB || c == cAT || c == cAB || (c >= cC0 && c <= cT2) || c == cTINT || c == cFT)) || (!isX && (c == cNOCALC || c == cGATE || c == cMETAL)) || (c == cL && !has[cQ]) || (outer && c == cAB) || (!outer && c == cFT)) { has[c] = 0; continue; }
        lo = hi = m[((I)c0[0] * sy + c0[1]) * sx + c0[2]];
        for (I z = c0[0]; z < c1[0]; z++) for (I y = c0[1]; y < c1[1]; y++) { const float *q = m + (z * sy + y) * sx; I x = c0[2]; if (c1[2] - x >= 8) { vf l = ld(q + x), h = l; float t[8]; for (; x + 8 <= c1[2]; x += 8) { vf v = ld(q + x); l = vmin(l, v); h = vmax(h, v); } st(t, l); for (int i = 0; i < 8; i++) lo = MIN(lo, t[i]); st(t, h); for (int i = 0; i < 8; i++) hi = MAX(hi, t[i]); } for (; x < c1[2]; x++) { lo = MIN(lo, q[x]); hi = MAX(hi, q[x]); } }
        if ((c == cBONE || c == cQ || c == cMETAL) && !(hi > 1e-3f)) { has[c] = 0; continue; }
        if (c == cTINT && !(hi > 0.0f)) { has[c] = 0; continue; }
        if (hi - lo <= 1e-4f * MAX(1.0f, fabsf(hi))) { for (int x = 0; x < NX; x++) ch[c][x] = 0.5f * (lo + hi); } else { vs[nv] = m; vo[nv++] = ch[c]; }
    }
    isB = has[cBONE]; if (nv) { if (pullOpen(&P, vs, nv, (int)sy, (int)sx, p->tc, y0, y1, x0, x1)) goto end; oP = 1; }
    if (!mode) {
        if (pullOpen(&F, &p->hu, 1, p->fn[1], p->fn[2], p->tf, y0, y1, x0, x1)) goto end; 
        oF = 1; if (isB) { if (pullOpen(&B, &p->hu, 1, p->fn[1], p->fn[2], p->tb, y0, y1, x0, x1)) goto end; oB = 1; }
        if (isX) { if (pullOpen(&D, &p->hard, 1, p->fn[1], p->fn[2], p->tx, y0, y1, x0, x1)) goto end; oD = 1; }
    }
    for (int z = z0; z < z1; z++) {
        if (oP) pullSlice(&P, z); 
        if (oF) pullSlice(&F, z); 
        if (oB) pullSlice(&B, z); 
        if (oD) pullSlice(&D, z);
        for (int y = y0; y < y1; y++) {
            I at = ((I)z * p->on[1] + y) * p->on[2] + x0; if (oP) pullRow(&P, y, vo);
            if (mode) { memcpy(H, p->hu + at, sizeof(float) * (size_t)nx); for (int x = nx; x < NX; x++) H[x] = H[nx - 1]; if (isX) { memcpy(X, p->hard + at, sizeof(float) * (size_t)nx); for (int x = nx; x < NX; x++) X[x] = X[nx - 1]; } }
            else { pullRow(&F, y, &H); if (oB) pullRow(&B, y, &H2); if (oD) pullRow(&D, y, &X); }
            for (int x = 0; x < NX; x += 8) {
#define G(c) ld(ch[c] + x)
                const vf O = set1(0.0f), U = set1(1.0f); vf h = ld(H + x), bl = G(cB), bo = O, d, t, W_, wt = G(cWT), ee, cm = O, cc = O, mc = O;
                if (isB) { vf w = clip(G(cBONE), 0.0f, 1.0f); if (!mode) h = mix(h, ld(H2 + x), w); bo = w; bl = mix(bl, vmin(bl, set1(myo + 200.0f)), bo); }
                d = sub(h, set1(myo)); t = add(set1(100.0f), add(mul(vmin(d, O), set1(kl)), mul(vmax(d, O), dvd(set1(100.0f), vmax(sub(bl, set1(myo)), set1(20.0f))))));
                if (has[cQ]) { vf l = clip(G(cL), 0.0f, 1.0f); t = mix(t, add(mul(vmin(t, set1(100.0f)), sub(U, l)), mul(set1(200.0f), l)), G(cQ)); }
                if (isB) { vf q = vmax(sub(t, set1(140.0f)), O); t = fma_(bo, sub(mul(set1(86.0f), sub(U, vexp(mul(q, set1(-1.0f / 110.0f))))), q), t); }
                t = clip(t, 0.0f, 226.0f); ee = sm(112.0f, 145.0f, t); W_ = mix(wt, G(cWB), ee);
                if (isB) W_ = vmax(W_, mul(bo, clip(sub(set1(2.0f), dvd(set1(150.0f), vmax(t, U))), 0.0f, 1.0f)));
                t = mul(t, clip(W_, 0.0f, 1.0f));
                if (isX) {
                    vf xx = ld(X + x), s = sm(0.12f, 0.40f, xx), g = G(cGATE); cc = mul(s, sub(U, clip(sub(mul(G(cNOCALC), set1(1.3f)), set1(0.15f)), 0.0f, 1.0f))); if (isB) cc = mul(cc, sub(U, bo));
                    if (has[cMETAL]) { vf m = sm(0.15f, 0.5f, G(cMETAL)), mg = mul(mul(m, g), set1(p->vm)); cm = mul(s, mg); mc = mul(sm(0.02f, 0.15f, xx), mg); cc = mul(cc, sub(U, m)); }
                    cc = mul(mul(cc, g), set1(p->vc));
                }
                if (mode) { st(H2 + x, t); st(tk + x, isX ? vmin(add(cc, cm), U) : O); continue; }
                {
                    vf k = clip(G(cOB), 0.0f, 1.0f), f = mul(sm(84.0f, 52.0f, t), sub(U, k)), A = G(cAT), px[3]; if (isB) f = mul(f, sub(U, bo));
                    if (outer) f = mul(f, set1(0.45f));
                    if (has[cTINT]) f = mul(f, sub(U, clip(mul(G(cTINT), set1(1.5f)), 0.0f, 1.0f)));
                    if (has[cFT]) f = vmax(f, mul(G(cFT), set1(0.78f)));
                    if (!outer) { vf q = sm(108.0f, 140.0f, t); if (isB) q = vmax(q, bo); A = mix(A, G(cAB), q); }
                    A = mul(A, set1(255.0f));
                    for (int c = 0; c < 3; c++) { vf v = mix(G(cT0 + c), G(cC0 + c), k); v = mix(v, set1(p->fatCol[c]), f); if (isX) { if (has[cMETAL]) v = mix(v, set1(p->metalCol[c]), mc); v = mix(v, set1(p->calcCol[c]), cc); } px[c] = mul(v, A); }
                    if (isX) t = mix(t, set1(255.0f), vmin(add(cc, cm), U));
                    rgba(line + 4 * x, px[0], px[1], px[2], add(t, set1(0.5f)));
                }
#undef G
            }
            if (mode) { memcpy(p->T + at, H2, sizeof(float) * (size_t)nx); memcpy(p->K + at, tk, sizeof(float) * (size_t)nx); } else memcpy(p->out + 4 * at, line, 4 * (size_t)nx);
        }
    }
    e = 0;
end: 
    if (oP) pullClose(&P); 
    if (oF) pullClose(&F); 
    if (oB) pullClose(&B); 
    if (oD) pullClose(&D); 
    free(W); return e;
}

/* くぼみの影（vr_compose.occlude の最後の式）。w4・w9: 半分の細かさの格子（hn）、b15・b13・out: 出力の格子。箱 b だけ */
API int hv_occl(const float *w4, const float *w9, const int32_t *hn, const Tap *t, const float *b15, const float *b13, float *out, const int32_t *on, float amount, const int32_t *b)
{
    Pull P; const float *s[2]; int nx = b[5] - b[4], NX = (nx + 7) & ~7; float *W = (float *)buf(sizeof(float) * (size_t)NX * 5), *o[2]; if (!W) return -1; s[0] = w4; s[1] = w9; o[0] = W; o[1] = W + NX; if (pullOpen(&P, s, 2, hn[1], hn[2], t, b[2], b[3], b[4], b[5])) { free(W); return -1; }
    for (int z = b[0]; z < b[1]; z++) { pullSlice(&P, z); for (int y = b[2]; y < b[3]; y++) {
        I at = ((I)z * on[1] + y) * on[2] + b[4]; float *p = W + 2 * NX, *q = W + 3 * NX, *r = W + 4 * NX; pullRow(&P, y, o); memcpy(p, b15 + at, sizeof(float) * (size_t)nx); memcpy(q, b13 + at, sizeof(float) * (size_t)nx); for (int x = nx; x < NX; x++) p[x] = q[x] = 0.0f;
        for (int x = 0; x < NX; x += 8) {
#define F_(v) clip(mul(sub(v, set1(0.55f)), set1(2.2f)), -0.35f, 1.0f)
            vf a = add(add(mul(F_(ld(p + x)), set1(0.30f)), mul(F_(ld(o[0] + x)), set1(0.40f))), mul(F_(ld(o[1] + x)), set1(0.30f))), v = clip(sub(set1(1.0f), mul(set1(amount), a)), 0.25f, 1.15f); st(r + x, mix(v, set1(0.90f), sm(0.82f, 0.97f, ld(q + x))));
#undef F_
        }
        memcpy(out + at, r, sizeof(float) * (size_t)nx);
    } }
    pullClose(&P); free(W); return 0;
}

/* ================================================================ スライスの間を、形の動きに沿って補う（vr_compose.sliceFlow・fillSlices と同じ式） */
#define RMAX 64
static int gw(float *w, float s) { int r = (int)(4.0f * s + 0.5f); double t = 0.0, v[RMAX + 1]; if (r > RMAX) r = RMAX; for (int i = 0; i <= r; i++) { v[i] = exp(-0.5 * (i / (double)s) * (i / (double)s)); t += i ? 2 * v[i] : v[i]; } for (int i = 0; i <= r; i++) w[i] = (float)(v[i] / t); return r; }
/* 横・縦のぼかし（端は折り返し）。dy・dx 個おきに取り出す。out は (ny + dy - 1) / dy × (nx + dx - 1) / dx。t: ny × nx 以上の手元の場所・L: nx + 2 * RMAX */
static void blur(const float *a, float *out, I ny, I nx, float s, int dec, float *t, float *L)
{
    float w[RMAX + 1]; int r = gw(w, s); I my = (ny + dec - 1) / dec, mx = (nx + dec - 1) / dec;
    for (I y = 0; y < my; y++) {
        const float *c = a + y * dec * nx, *p[RMAX + 1], *q[RMAX + 1]; I x = 0; for (int j = 1; j <= r; j++) { p[j] = a + refl(y * dec - j, ny) * nx; q[j] = a + refl(y * dec + j, ny) * nx; }
        float *l = L + RMAX, *o = out + y * mx;
        for (; x + 8 <= nx; x += 8) { vf v = mul(ld(c + x), set1(w[0])); for (int j = 1; j <= r; j++) v = fma_(add(ld(p[j] + x), ld(q[j] + x)), set1(w[j]), v); st(l + x, v); }
        for (; x < nx; x++) { float v = c[x] * w[0]; for (int j = 1; j <= r; j++) v += (p[j][x] + q[j][x]) * w[j]; l[x] = v; }
        for (I j = 1; j <= r; j++) { l[-j] = l[refl(-j, nx)]; l[nx - 1 + j] = l[refl(nx - 1 + j, nx)]; }
        if (dec == 1) { for (x = 0; x + 8 <= nx; x += 8) { vf v = mul(ld(l + x), set1(w[0])); for (int j = 1; j <= r; j++) v = fma_(add(ld(l + x - j), ld(l + x + j)), set1(w[j]), v); st(o + x, v); } for (; x < nx; x++) { float v = l[x] * w[0]; for (int j = 1; j <= r; j++) v += (l[x - j] + l[x + j]) * w[j]; o[x] = v; } }
        else for (x = 0; x < mx; x++) { const float *m = l + x * dec; float v = m[0] * w[0]; for (int j = 1; j <= r; j++) v += (m[-j] + m[j]) * w[j]; o[x] = v; }
    }
    (void)t;
}
INL float samp(const float *im, I ny, I nx, float y, float x)                          /* まっすぐつないで読む（外は端の値） */
{
    float my = (float)(ny - 1), mx = (float)(nx - 1); I i, j, d, e; float fy, fx, a, b; y = y > 0.0f ? y : 0.0f; y = y < my ? y : my; x = x > 0.0f ? x : 0.0f; x = x < mx ? x : mx;
    i = (I)y; j = (I)x; fy = y - (float)i; fx = x - (float)j; d = i < ny - 1 ? nx : 0; e = j < nx - 1 ? 1 : 0; im += i * nx + j; a = im[0] + fx * (im[e] - im[0]); b = im[d] + fx * (im[d + e] - im[d]); return a + fy * (b - a);
}
static void up2(const float *u, I h, I w, float *o, I ny, I nx, float k)               /* 縦横 2 倍に（まっすぐつなぐ）× k */
{
    for (I y = 0; y < ny; y++) { I i = MIN(y / 2, h - 1), j = MIN(i + 1, h - 1); const float *a = u + i * w, *b = u + j * w; float fy = (y & 1) ? 0.5f : 0.0f, *q = o + y * nx;
        for (I x = 0; x < nx; x++) { I m = MIN(x / 2, w - 1), n = MIN(m + 1, w - 1); float fx = (x & 1) ? 0.5f : 0.0f, c = a[m] + fy * (b[m] - a[m]), d = a[n] + fy * (b[n] - a[n]); q[x] = k * (c + fx * (d - c)); } }
}
/* となり合う 2 枚 p → q で、形がどちらへ何画素動いたか。M: ny × nx の 8 倍以上の手元の場所 */
static void flow(const float *p, const float *q, I ny, I nx, float px, float *dy, float *dx, float *M, float *L)
{
    I h = 0, w = 0, N = ny * nx, n4 = (N + 3 * (ny + nx) + 64) / 2; float *U = M, *V = M + n4, *T = M + 2 * n4;
    for (int f = 4; f >= 2; f /= 2) {
        I H = (ny + f - 1) / f, W = (nx + f - 1) / f, n = H * W; float *P = T, *Q = P + n, *A = Q + n, *B = A + n, *G[5], *u = B + 6 * n, *v = u + n, wd = 3.0f / (px * f); if (wd < 1.0f) wd = 1.0f;
        for (int i = 0; i < 5; i++) G[i] = B + (i + 1) * n;
        blur(p, P, ny, nx, 0.5f * f, f, NULL, L); blur(q, Q, ny, nx, 0.5f * f, f, NULL, L);
        if (f == 4) { memset(U, 0, sizeof(float) * (size_t)n); memset(V, 0, sizeof(float) * (size_t)n); } else { up2(U, h, w, u, H, W, 2.0f); memcpy(U, u, sizeof(float) * (size_t)n); up2(V, h, w, u, H, W, 2.0f); memcpy(V, u, sizeof(float) * (size_t)n); }
        h = H; w = W;
        for (int it = 0; it < 5; it++) {
            for (I y = 0; y < H; y++) for (I x = 0; x < W; x++) { I i = y * W + x; A[i] = samp(P, H, W, y - 0.5f * U[i], x - 0.5f * V[i]); B[i] = samp(Q, H, W, y + 0.5f * U[i], x + 0.5f * V[i]); }
            for (I y = 0; y < H; y++) {
                I a = MIN(y + 1, H - 1), b = MAX(y - 1, 0); float ky = 0.5f / MAX(a - b, 1), *o = A + y * W, *r = B + y * W, *a1 = A + a * W, *b1 = B + a * W, *a0 = A + b * W, *b0 = B + b * W;
                for (I x = 0; x < W; x++) { I c = MIN(x + 1, W - 1), d = MAX(x - 1, 0), i = y * W + x; float gy = (a1[x] + b1[x] - a0[x] - b0[x]) * ky, gx = (o[c] + r[c] - o[d] - r[d]) * (0.5f / MAX(c - d, 1)), e = r[x] - o[x]; G[0][i] = gy * gy; G[1][i] = gx * gx; G[2][i] = gy * gx; G[3][i] = gy * e; G[4][i] = gx * e; }
            }
            for (int i = 0; i < 5; i++) { blur(G[i], u, H, W, wd, 1, NULL, L); memcpy(G[i], u, sizeof(float) * (size_t)n); }
            for (I i = 0; i < n; i++) { float yy = G[0][i] + 100.0f, xx = G[1][i] + 100.0f, xy = G[2][i], det = 1.0f / (yy * xx - xy * xy), a = (xx * G[3][i] - xy * G[4][i]) * det, b = (yy * G[4][i] - xy * G[3][i]) * det; a = a < -1.0f ? -1.0f : a > 1.0f ? 1.0f : a; b = b < -1.0f ? -1.0f : b > 1.0f ? 1.0f : b; u[i] = U[i] - a; v[i] = V[i] - b; }
            blur(u, U, H, W, 0.7f, 1, NULL, L); blur(v, V, H, W, 0.7f, 1, NULL, L);
        }
    }
    up2(U, h, w, dy, ny, nx, 2.0f); up2(V, h, w, dx, ny, nx, 2.0f); { float c = 12.0f / px; for (I i = 0; i < N; i++) { dy[i] = dy[i] < -c ? -c : dy[i] > c ? c : dy[i]; dx[i] = dx[i] < -c ? -c : dx[i] > c ? c : dx[i]; } }
}

/* スライス p〜q の間に n - 1 枚ずつ。a・hd（無ければ NULL）: 元（n3）・oa・oh: 出力（(nz - 1) n + 1 枚。元の枚は入れてあること）・w: 見える所（ny, nx）。ほかの所は混ぜるだけ */
API int hv_fill(const float *a, const float *hd, float *oa, float *oh, const int32_t *n3, int p, int q, int n, float px, float lo, float hi, const u8 *w)
{
    I ny = n3[1], nx = n3[2], N = ny * nx, y0 = ny, y1 = -1, x0 = nx, x1 = -1, h, m, K; int r = (int)ceilf(14.0f / px) + 1, e = -1; float *g0 = NULL, *dy, *dx, *M, *L; u8 *v = NULL; const float *im[2]; float *ou[2];
    im[0] = a; im[1] = hd; ou[0] = oa; ou[1] = oh;
    for (int c = 0; c < 2; c++) if (im[c]) for (int z = p; z < q; z++) for (int i = 1; i < n; i++) { float f = i / (float)n, k = 1.0f - f; const float *s = im[c] + z * N, *t = s + N; float *o = ou[c] + ((I)z * n + i) * N; for (I x = 0; x < N; x++) o[x] = s[x] * k + t[x] * f; }
    for (I y = 0; y < ny; y++) for (I x = 0; x < nx; x++) if (w[y * nx + x]) { y0 = MIN(y0, y); y1 = y; x0 = MIN(x0, x); x1 = MAX(x1, x); }
    if (y1 < 0) return 0;
    y0 = MAX(0, y0 - r); y1 = MIN(ny, y1 + r + 1); x0 = MAX(0, x0 - r); x1 = MIN(nx, x1 + r + 1); h = y1 - y0; m = x1 - x0; K = h * m;
    g0 = (float *)buf(sizeof(float) * (size_t)(4 * K + 8 * (K + 4 * (h + m) + 256) + m + 2 * RMAX + 16)); v = (u8 *)buf((size_t)(2 * K)); if (!g0 || !v) goto end;
    dy = g0 + 2 * K; dx = dy + K; M = dx + K; L = M + 8 * (K + 4 * (h + m) + 256);
    for (int z = p; z < q; z++) {
        for (int k = 0; k < 2; k++) for (I y = 0; y < h; y++) { const float *s = a + ((I)(z + k) * ny + y + y0) * nx + x0; float *o = g0 + k * K + y * m; for (I x = 0; x < m; x++) { float t = s[x]; t = t > lo ? t : lo; o[x] = t < hi ? t : hi; } }
        flow(g0, g0 + K, h, m, px, dy, dx, M, L);
        for (int c = 0; c < 2; c++) {
            const float *s, *t; const u8 *k = w + y0 * nx + x0; I kw = nx; if (!im[c]) continue;
            s = im[c] + ((I)z * ny + y0) * nx + x0; t = s + N;
            if (c) {                                                                  /* 硬い画素: 近くに無い所は 0 のまま */
                float mx = 0.0f; int any = 0, d; u8 *v2 = v + K; for (I i = 0; i < K; i++) { float b = fabsf(dy[i]), f = fabsf(dx[i]); mx = MAX(mx, MAX(b, f)); } d = (int)ceilf(mx) + 1;
                for (I y = 0; y < h; y++) { u8 *o = v2 + y * m; I last = -((I)1 << 30); memset(o, 0, (size_t)m); for (I x = 0; x < m; x++) { if (s[y * nx + x] > 0.0f || t[y * nx + x] > 0.0f) { I f = MAX(MAX(0, x - d), last + 1), l = MIN(m, x + d + 1); if (l > f) memset(o + f, 1, (size_t)(l - f)); last = l - 1; any = 1; } } }
                if (!any) continue;
                memset(v, 0, (size_t)K); for (I y = 0; y < h; y++) { const u8 *o = v2 + y * m; if (!memchr(o, 1, (size_t)m)) continue; for (I u = MAX(0, y - d); u < MIN(h, y + d + 1); u++) { u8 *b = v + u * m; for (I x = 0; x < m; x++) b[x] |= o[x]; } }
                for (I y = 0; y < h; y++) for (I x = 0; x < m; x++) v[y * m + x] &= k[y * nx + x] != 0;
                k = v; kw = m;
            }
            for (int i = 1; i < n; i++) {
                float f = i / (float)n, g = 1.0f - f; float *o = ou[c] + (((I)z * n + i) * ny + y0) * nx + x0; 
                for (I y = 0; y < h; y++) { const u8 *b = k + y * kw; const float *ey = dy + y * m, *ex = dx + y * m; float *l = o + y * nx; for (I x = 0; x < m; x++) if (b[x]) {
                    float yy = (float)y, xx = (float)x; const float *S = s, *T = t;
                    /* 切り抜いた窓の中で読む（窓の外は、窓の端の値） */
                    float ya = yy - f * ey[x], xa = xx - f * ex[x], yb = yy + g * ey[x], xb = xx + g * ex[x], my = (float)(h - 1), mx = (float)(m - 1); I i0, j0, d, e_; float fy, fx, A, B, C;
#define RD(Sx, Y, X_, out) Y = Y > 0.0f ? Y : 0.0f; Y = Y < my ? Y : my; X_ = X_ > 0.0f ? X_ : 0.0f; X_ = X_ < mx ? X_ : mx; i0 = (I)Y; j0 = (I)X_; fy = Y - (float)i0; fx = X_ - (float)j0; d = i0 < h - 1 ? nx : 0; e_ = j0 < m - 1 ? 1 : 0; { const float *Z = Sx + i0 * nx + j0; A = Z[0] + fx * (Z[e_] - Z[0]); B = Z[d] + fx * (Z[d + e_] - Z[d]); out = A + fy * (B - A); }
                    RD(S, ya, xa, C) { float D; RD(T, yb, xb, D) l[x] = g * C + f * D; }
#undef RD
                } }
            }
        }
    }
    e = 0;
end: free(g0); free(v); return e;
}

/* 半分の細かさに（2 × 2 × 2 の平均。はみ出す所は端の値）。出力の z0〜z1 */
API int hv_half(const float *a, float *o, const int32_t *n3, int z0, int z1)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], my = (ny + 1) / 2, mx = (nx + 1) / 2, k = nx / 2;
    for (I z = z0; z < z1; z++) for (I y = 0; y < my; y++) {
        I u = MIN(2 * z + 1, nz - 1), v = MIN(2 * y + 1, ny - 1); const float *p = a + (2 * z * ny + 2 * y) * nx, *q = a + (2 * z * ny + v) * nx, *r = a + (u * ny + 2 * y) * nx, *s = a + (u * ny + v) * nx; float *RST w = o + (z * my + y) * mx;
        for (I x = 0; x < k; x++) w[x] = 0.125f * (p[2 * x] + p[2 * x + 1] + q[2 * x] + q[2 * x + 1] + r[2 * x] + r[2 * x + 1] + s[2 * x] + s[2 * x + 1]);
        if (mx > k) w[k] = 0.25f * (p[nx - 1] + q[nx - 1] + r[nx - 1] + s[nx - 1]);
    }
    return 0;
}

/* ================================================================ つながった塊に番号を付ける（26 方向。scipy.ndimage.label(m, ones(3, 3, 3)) と同じ番号） */
typedef struct { int32_t s, e, id; } Run;
INL int32_t root(int32_t *p, int32_t i) { while (p[i] != i) { p[i] = p[p[i]]; i = p[i]; } return i; }
/* 戻り値: 塊の数（失敗は -1）。o は全部書く */
API int hv_label(const u8 *m, int32_t *o, const int32_t *n3)
{
    I nz = n3[0], ny = n3[1], nx = n3[2], nr = 0, cap = 65536; Run *r = (Run *)buf(sizeof(Run) * (size_t)cap); I *at = (I *)buf(sizeof(I) * (size_t)(nz * ny + 1)); int32_t *p = NULL, k = 0; if (!r || !at) goto bad;
    for (I u = 0; u < nz * ny; u++) {
        const u8 *q = m + u * nx; I x = 0; at[u] = nr;
        while (x < nx) {
            uint64_t v; while (x + 8 <= nx) { memcpy(&v, q + x, 8); if (v) break; x += 8; }
            while (x < nx && !q[x]) x++;
            if (x == nx) break;
            if (nr == cap) { Run *t; if (cap > 1000000000) goto bad; t = (Run *)realloc(r, sizeof(Run) * (size_t)(cap *= 2)); if (!t) goto bad; r = t; }
            r[nr].s = (int32_t)x; while (x < nx && q[x]) x++; 
            r[nr].e = (int32_t)x; r[nr].id = (int32_t)nr; nr++;
        }
    }
    at[nz * ny] = nr; p = (int32_t *)buf(sizeof(int32_t) * (size_t)(nr + 1)); if (!p) goto bad;
    for (I i = 0; i < nr; i++) p[i] = (int32_t)i;
    for (I z = 0; z < nz; z++) for (I y = 0; y < ny; y++) {
        I u = z * ny + y; static const int dz[4] = {0, -1, -1, -1}, dy[4] = {-1, -1, 0, 1}; if (at[u] == at[u + 1]) continue;
        for (int d = 0; d < 4; d++) {
            I zz = z + dz[d], yy = y + dy[d], a = at[u], b, be; if (zz < 0 || yy < 0 || yy >= ny) continue;
            b = at[zz * ny + yy]; be = at[zz * ny + yy + 1];
            while (a < at[u + 1] && b < be) { if (r[b].s <= r[a].e && r[a].s <= r[b].e) { int32_t i = root(p, (int32_t)a), j = root(p, (int32_t)b); if (i < j) p[j] = i; else if (j < i) p[i] = j; } if (r[a].e < r[b].e) a++; else b++; }
        }
    }
    for (I i = 0; i < nr; i++) { int32_t t = root(p, (int32_t)i); if (t == (int32_t)i) r[i].id = ++k; else r[i].id = r[t].id; }      /* 根はいつも、いちばん前の走り */
    for (I u = 0; u < nz * ny; u++) { int32_t *w = o + u * nx; memset(w, 0, sizeof(int32_t) * (size_t)nx); for (I i = at[u]; i < at[u + 1]; i++) for (I x = r[i].s; x < r[i].e; x++) w[x] = r[i].id; }
    free(r); free(at); free(p); return k;
bad: free(r); free(at); free(p); return -1;
}
/* 番号ごとの画素の数。mask があれば、その中だけ。o: n 個（0 で埋めて渡す） */
API int hv_count(const int32_t *l, const u8 *mask, int64_t N, int64_t *o, int n)
{
    int32_t last = -1; int64_t c = 0;
    for (int64_t i = 0; i < N; i++) { int32_t v = l[i]; if (mask && !mask[i]) continue; if (v != last) { if (last >= 0) o[last] += c; if (v < 0 || v >= n) return -2; last = v; c = 0; } c++; }
    if (last >= 0) o[last] += c;
    return 0;
}

/* 硬い画素（a > thr）のある所を、粗い地図 o（cn）に印を付ける（まわり 1 画素も）。i: 元の画素 → 粗い画素の番号（z, y, x）。元の z0〜z1 */
API int hv_mark(const float *a, const int32_t *n3, float thr, const int32_t *iz, const int32_t *iy, const int32_t *ix, u8 *o, const int32_t *cn, int z0, int z1)
{
    I ny = n3[1], nx = n3[2], cz = cn[0], cy = cn[1], cx = cn[2];
    for (I z = z0; z < z1; z++) for (I y = 0; y < ny; y++) {
        const float *q = a + (z * ny + y) * nx; I x = 0, last = -1;
        for (; x < nx; x++) {
            I j; if (x + 8 <= nx) { float h = q[x]; for (int i = 1; i < 8; i++) h = h > q[x + i] ? h : q[x + i]; if (!(h > thr)) { x += 7; continue; } }
            if (!(q[x] > thr) || (j = ix[x]) == last) continue;
            last = j; for (I u = MAX(0, iz[z] - 1); u <= MIN(cz - 1, (I)iz[z] + 1); u++) for (I v = MAX(0, iy[y] - 1); v <= MIN(cy - 1, (I)iy[y] + 1); v++) for (I w = MAX(0, j - 1); w <= MIN(cx - 1, j + 1); w++) o[(u * cy + v) * cx + w] = 1;
        }
    }
    return 0;
}

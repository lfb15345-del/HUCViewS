/* この CPU で hucv.c の計算（AVX2・FMA の命令）を使ってよいか。ここは、どの CPU でも動く普通の命令だけで組み立てる（AVX2 の指定を付けない） */
#if defined(_MSC_VER)
#include <intrin.h>
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

API int hv_version(void) { return 1; }

API int hv_ok(void)
{
#if defined(_M_X64) || defined(__x86_64__)
#if defined(_MSC_VER)
    int r[4]; __cpuid(r, 0); if (r[0] < 7) return 0;
    __cpuid(r, 1); if ((r[2] & (1 << 27)) == 0 || (r[2] & (1 << 28)) == 0 || (r[2] & (1 << 12)) == 0) return 0;   /* OSXSAVE・AVX・FMA */
    if ((_xgetbv(0) & 6) != 6) return 0;                                                                          /* OS が AVX の値を保存しているか */
    __cpuidex(r, 7, 0); return (r[1] >> 5) & 1;                                                                   /* AVX2 */
#else
    __builtin_cpu_init(); return __builtin_cpu_supports("avx2") && __builtin_cpu_supports("fma");
#endif
#else
    return 1;                                                                                                     /* Mac（Apple の CPU）: 普通の命令で組み立てる */
#endif
}

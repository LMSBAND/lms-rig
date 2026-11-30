// What translated JSFX code (the output of jsfx_gen.py) is written in.
// Each helper does what the EEL2 interpreter does for the same instruction:
// see GLUE_CALL_CODE in WDL/eel2/glue_port.h.
#pragma once
#include "ysfx_aot.h"
#include "WDL/eel2/ns-eel-int.h"
#include "WDL/denormal.h"
#include <cmath>
#include <cstdint>
#include <cstring>

namespace jsfx_aot {

// an item of the interpreter's stack
union slot {
    double d;
    double *p;
    int i;
};

// what a called function leaves: its value by address or on the FP stack
struct ret {
    double *p1;
    double f;
};

static double *const yes = (double *)(intptr_t)1;

typedef double *(*gen1_t)(void *, double *);
typedef double *(*gen2_t)(void *, double *, double *);
typedef double *(*gen3_t)(void *, double *, double *, double *);
typedef double (*gen1d_t)(void *, double *);
typedef double (*gen2d_t)(void *, double *, double *);
typedef double (*gen3d_t)(void *, double *, double *, double *);
typedef double (*gen2xd_t)(void *, void *, double *, double *);

static inline double *megabuf(double **ram, double at)
{
    const unsigned int idx = (unsigned int)(at + NSEEL_CLOSEFACTOR);
    double *block;
    return (idx < NSEEL_RAM_BLOCKS * NSEEL_RAM_ITEMSPERBLOCK && (block = ram[idx / NSEEL_RAM_ITEMSPERBLOCK]))
               ? block + (idx & (NSEEL_RAM_ITEMSPERBLOCK - 1))
               : __NSEEL_RAMAlloc(ram, idx);
}

static inline double *gmegabuf(uintptr_t gram, double at)
{
    return __NSEEL_RAMAllocGMEM((double ***)gram, (unsigned int)(int)(at + NSEEL_CLOSEFACTOR));
}

static inline double filter(double a)
{
    return denormal_filter_double2(a);
}

static inline double mod(double a, double b)
{
    const int d = (int)std::fabs(b);
    return d ? (double)(((WDL_INT64)std::fabs(a)) % d) : 0.0;
}

static inline double invsqrt(double a)
{
    float y = (float)a;
    int i;
    memcpy(&i, &y, sizeof(i));
    i = 0x5f3759df - (i >> 1);
    memcpy(&y, &i, sizeof(y));
    return y * (1.5F - ((a * 0.5) * y * y));
}

static inline double sign(double a)
{
    return a < 0.0 ? -1.0 : a > 0.0 ? 1.0 : a;
}

static inline double from_bits(uint64_t bits)
{
    double v;
    memcpy(&v, &bits, sizeof(v));
    return v;
}

extern "C" double nseel_int_rand(double);

} // namespace jsfx_aot

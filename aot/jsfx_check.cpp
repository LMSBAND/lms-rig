// Run JSFX without a window and say what came out: for telling whether two
// builds of ysfx (with EEL2's JIT; with the JSFX translated to C++) make the
// same sound, and whether a build that should be running the translation is.
//
//   jsfx_check fx.jsfx...
//
// Each JSFX is given the same two seconds of stereo noise and tone at 48 kHz,
// with its sliders where they start. One line each: its name, whether it is
// running translated code, and a hash and the peak of everything it put out.
// In a build with the translation linked in (LMS_RIG_AOT) it is an error for
// a JSFX not to be running it: it would be left to the interpreter, which is
// some five times slower.
#include "ysfx.h"
#include "ysfx_aot.h"
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

#if defined(LMS_RIG_AOT)
void lms_rig_aot_register();
#endif

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "usage: jsfx_check fx.jsfx...\n");
        return 2;
    }
#if defined(LMS_RIG_AOT)
    lms_rig_aot_register();
#endif
    const double rate = 48000;
    const int block = 512, blocks = int(rate * 2 / block);
    int bad = 0;
    for (int a = 1; a < argc; ++a) {
        ysfx_config_t *cfg = ysfx_config_new();
        ysfx_register_builtin_audio_formats(cfg);
        ysfx_guess_file_roots(cfg, argv[a]);
        ysfx_t *fx = ysfx_new(cfg);
        const char *slash = strrchr(argv[a], '/');
        const char *name = slash ? slash + 1 : argv[a];
        if (!ysfx_load_file(fx, argv[a], 0) || !ysfx_compile(fx, 0)) {
            printf("%-34s cannot compile\n", name);
            ++bad;
            ysfx_free(fx);
            ysfx_config_free(cfg);
            continue;
        }
        ysfx_set_sample_rate(fx, rate);
        ysfx_set_block_size(fx, block);
        ysfx_init(fx);

        std::vector<float> in[2], out[2];
        for (int c = 0; c < 2; ++c) {
            in[c].resize(block);
            out[c].resize(block);
        }
        uint32_t seed = 12345;
        uint64_t hash = 1469598103934665603ull;
        double peak = 0;
        bool finite = true;
        long n = 0;
        for (int b = 0; b < blocks; ++b) {
            for (int i = 0; i < block; ++i, ++n) {
                seed = seed * 1664525u + 1013904223u;
                const double noise = (double(seed >> 8) / 8388608.0 - 1.0) * 0.25;
                const double t = double(n) / rate;
                // a guitar's worth: a low note that swells and dies twice a second, and hiss under it
                const double tone = 0.5 * std::sin(2 * 3.14159265358979323846 * 110.0 * t) * (0.5 - 0.5 * std::cos(2 * 3.14159265358979323846 * 2.0 * t));
                in[0][i] = float(tone + noise * 0.1);
                in[1][i] = float(tone * 0.8 - noise * 0.1);
            }
            const float *ins[2] = {in[0].data(), in[1].data()};
            float *outs[2] = {out[0].data(), out[1].data()};
            ysfx_process_float(fx, ins, outs, 2, 2, block);
            for (int c = 0; c < 2; ++c) {
                for (int i = 0; i < block; ++i) {
                    const float v = out[c][i];
                    if (!std::isfinite(v))
                        finite = false;
                    if (std::fabs(v) > peak)
                        peak = std::fabs(v);
                    uint32_t bits;
                    memcpy(&bits, &v, 4);
                    for (int k = 0; k < 4; ++k) {
                        hash ^= (bits >> (8 * k)) & 255;
                        hash *= 1099511628211ull;
                    }
                }
            }
        }
        const bool translated = ysfx_aot_active(fx);
        printf("%-34s translated=%d hash=%016llx peak=%.6f%s\n", name, translated ? 1 : 0, (unsigned long long)hash, peak, finite ? "" : " NOT FINITE");
        if (!finite)
            ++bad;
#if defined(LMS_RIG_AOT)
        if (!translated) {
            printf("%-34s is not running its translation\n", name);
            ++bad;
        }
#endif
        ysfx_free(fx);
        ysfx_config_free(cfg);
    }
    return bad ? 1 : 0;
}

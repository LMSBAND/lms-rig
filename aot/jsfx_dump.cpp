// Dump the bytecode of a JSFX, for jsfx_gen.py to translate to C++.
// Links a ysfx built with -DYSFX_PORTABLE=ON.
//
//   jsfx_dump fx.jsfx out.ir
#include "ysfx.h"
#include "ysfx_aot.h"
#include <cstdio>
#include <cstring>

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: jsfx_dump fx.jsfx out.ir\n");
        return 2;
    }

    ysfx_config_t *cfg = ysfx_config_new();
    ysfx_register_builtin_audio_formats(cfg);
    ysfx_guess_file_roots(cfg, argv[1]);
    ysfx_set_log_reporter(cfg, +[](intptr_t, ysfx_log_level level, const char *msg) {
        fprintf(stderr, "[%s] %s\n", ysfx_log_level_string(level), msg);
    });

    ysfx_t *fx = ysfx_new(cfg);
    if (!ysfx_load_file(fx, argv[1], 0) || !ysfx_compile(fx, 0)) {
        fprintf(stderr, "%s: cannot compile\n", argv[1]);
        return 1;
    }

    char *text = ysfx_aot_dump(fx, nullptr);
    if (!text) {
        fprintf(stderr, "%s: no bytecode (is ysfx built with YSFX_PORTABLE?)\n", argv[1]);
        return 1;
    }

    FILE *f = fopen(argv[2], "wb");
    if (!f || fwrite(text, 1, strlen(text), f) != strlen(text) || fclose(f)) {
        fprintf(stderr, "%s: cannot write\n", argv[2]);
        return 1;
    }

    ysfx_aot_free(text);
    ysfx_free(fx);
    ysfx_config_free(cfg);
    return 0;
}

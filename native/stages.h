// Times the expensive functions that ass_render.c calls.

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum Stage { STAGE_SHAPING, STAGE_GLYPHS, STAGE_BORDER, STAGE_RASTERIZING, STAGE_BLUR, STAGE_COUNT };

// Both only affect the calling thread.
void prof_stages_reset(void);
double prof_stage_seconds(enum Stage stage);

#ifdef __cplusplus
}
#endif

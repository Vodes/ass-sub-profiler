// build.zig renames the calls in ass_render.c to these wrappers. None of the
// wrapped functions calls another one, so no time is counted twice.

#include "config.h"
#include "ass_compat.h"

#include <string.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif

#include "ass_bitmap.h"
#include "ass_drawing.h"
#include "ass_font.h"
#include "ass_outline.h"
#include "ass_render.h"
#include "ass_shaper.h"
#include "stages.h"

static _Thread_local int64_t stage_ticks[STAGE_COUNT];

#ifdef _WIN32
static int64_t now(void)
{
    LARGE_INTEGER counter;
    QueryPerformanceCounter(&counter);
    return counter.QuadPart;
}

static double ticks_per_second(void)
{
    LARGE_INTEGER frequency;
    QueryPerformanceFrequency(&frequency);
    return (double) frequency.QuadPart;
}
#else
static int64_t now(void)
{
    struct timespec time;
    clock_gettime(CLOCK_MONOTONIC, &time);
    return (int64_t) time.tv_sec * 1000000000 + time.tv_nsec;
}

static double ticks_per_second(void)
{
    return 1e9;
}
#endif

void prof_stages_reset(void)
{
    memset(stage_ticks, 0, sizeof(stage_ticks));
}

double prof_stage_seconds(enum Stage stage)
{
    return (double) stage_ticks[stage] / ticks_per_second();
}

#define TIMED(stage, call)                       \
    do {                                         \
        const int64_t begin = now();             \
        call;                                    \
        stage_ticks[stage] += now() - begin;     \
    } while (0)

bool prof_ass_shaper_shape(ASS_Shaper *shaper, TextInfo *text_info)
{
    bool result;
    TIMED(STAGE_SHAPING, result = ass_shaper_shape(shaper, text_info));
    return result;
}

bool prof_ass_font_get_glyph(ASS_Font *font, int face_index, int index, ASS_Hinting hinting)
{
    bool result;
    TIMED(STAGE_GLYPHS, result = ass_font_get_glyph(font, face_index, index, hinting));
    return result;
}

bool prof_ass_get_glyph_outline(ASS_Outline *outline, int32_t *advance, FT_Face face, unsigned flags)
{
    bool result;
    TIMED(STAGE_GLYPHS, result = ass_get_glyph_outline(outline, advance, face, flags));
    return result;
}

bool prof_ass_drawing_parse(ASS_Outline *outline, ASS_Rect *cbox, const char *text, ASS_Library *lib)
{
    bool result;
    TIMED(STAGE_GLYPHS, result = ass_drawing_parse(outline, cbox, text, lib));
    return result;
}

bool prof_ass_outline_stroke(ASS_Outline *result, ASS_Outline *result1, const ASS_Outline *path, int xbord, int ybord, int eps)
{
    bool success;
    TIMED(STAGE_BORDER, success = ass_outline_stroke(result, result1, path, xbord, ybord, eps));
    return success;
}

bool prof_ass_outline_to_bitmap(RenderContext *state, Bitmap *bm, ASS_Outline *outline1, ASS_Outline *outline2)
{
    bool result;
    TIMED(STAGE_RASTERIZING, result = ass_outline_to_bitmap(state, bm, outline1, outline2));
    return result;
}

void prof_ass_synth_blur(const BitmapEngine *engine, Bitmap *bm, int be, double blur_r2x, double blur_r2y)
{
    TIMED(STAGE_BLUR, ass_synth_blur(engine, bm, be, blur_r2x, blur_r2y));
}

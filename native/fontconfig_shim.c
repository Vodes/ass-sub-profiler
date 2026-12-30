// Implements the part of the fontconfig API that libass uses by forwarding to
// the fontconfig of the system. It is loaded at runtime so that the wheel also
// works where it isn't installed: every call then fails, libass reports that no
// configuration was found and only uses the fonts it was given.

#include <dlfcn.h>
#include <pthread.h>
#include <stddef.h>

#include <fontconfig/fontconfig.h>

static void *library;
static pthread_once_t library_once = PTHREAD_ONCE_INIT;

static void load_library(void)
{
    library = dlopen("libfontconfig.so.1", RTLD_LAZY | RTLD_LOCAL);
}

static void *find(const char *name)
{
    pthread_once(&library_once, load_library);
    return library ? dlsym(library, name) : NULL;
}

// Looking a symbol up again returns the same address, so racing is harmless.
#define RESOLVE(name)                                              \
    static __typeof__(&name) function;                             \
    if (!function)                                                 \
        function = (__typeof__(&name)) find(#name)

#define FORWARD(result, name, parameters, arguments, fallback)     \
    result name parameters                                         \
    {                                                              \
        RESOLVE(name);                                             \
        return function ? function arguments : (fallback);         \
    }

#define FORWARD_VOID(name, parameters, arguments)                  \
    void name parameters                                           \
    {                                                              \
        RESOLVE(name);                                             \
        if (function)                                              \
            function arguments;                                    \
    }

FORWARD_VOID(FcCharSetDestroy, (FcCharSet *set), (set))
FORWARD(FcBool, FcCharSetHasChar, (const FcCharSet *set, FcChar32 ucs4), (set, ucs4), FcFalse)

FORWARD(FcConfig *, FcConfigCreate, (void), (), NULL)
FORWARD_VOID(FcConfigDestroy, (FcConfig *config), (config))
FORWARD(FcConfig *, FcInitLoadConfig, (void), (), NULL)
FORWARD(FcBool, FcConfigBuildFonts, (FcConfig *config), (config), FcFalse)
FORWARD(FcBool, FcConfigParseAndLoad, (FcConfig *config, const FcChar8 *file, FcBool complain), (config, file, complain), FcFalse)
FORWARD(FcBool, FcConfigSubstitute, (FcConfig *config, FcPattern *pattern, FcMatchKind kind), (config, pattern, kind), FcFalse)
FORWARD_VOID(FcDefaultSubstitute, (FcPattern *pattern), (pattern))

FORWARD(FcFontSet *, FcFontSetCreate, (void), (), NULL)
FORWARD_VOID(FcFontSetDestroy, (FcFontSet *set), (set))
FORWARD(FcFontSet *, FcFontSort, (FcConfig *config, FcPattern *pattern, FcBool trim, FcCharSet **set, FcResult *result),
        (config, pattern, trim, set, result), NULL)

FORWARD(FcPattern *, FcPatternCreate, (void), (), NULL)
FORWARD_VOID(FcPatternDestroy, (FcPattern *pattern), (pattern))
FORWARD_VOID(FcPatternReference, (FcPattern *pattern), (pattern))
FORWARD(FcBool, FcPatternAddBool, (FcPattern *pattern, const char *object, FcBool value), (pattern, object, value), FcFalse)
FORWARD(FcBool, FcPatternAddString, (FcPattern *pattern, const char *object, const FcChar8 *value), (pattern, object, value), FcFalse)
FORWARD(FcBool, FcPatternDel, (FcPattern *pattern, const char *object), (pattern, object), FcFalse)
FORWARD(FcResult, FcPatternGetBool, (const FcPattern *pattern, const char *object, int n, FcBool *value),
        (pattern, object, n, value), FcResultNoMatch)
FORWARD(FcResult, FcPatternGetCharSet, (const FcPattern *pattern, const char *object, int n, FcCharSet **value),
        (pattern, object, n, value), FcResultNoMatch)
FORWARD(FcResult, FcPatternGetDouble, (const FcPattern *pattern, const char *object, int n, double *value),
        (pattern, object, n, value), FcResultNoMatch)
FORWARD(FcResult, FcPatternGetInteger, (const FcPattern *pattern, const char *object, int n, int *value),
        (pattern, object, n, value), FcResultNoMatch)
FORWARD(FcResult, FcPatternGetString, (const FcPattern *pattern, const char *object, int n, FcChar8 **value),
        (pattern, object, n, value), FcResultNoMatch)

// Added in fontconfig 2.17, older versions only know the global variant.
void FcConfigSetDefaultSubstitute(FcConfig *config, FcPattern *pattern)
{
    RESOLVE(FcConfigSetDefaultSubstitute);
    if (function)
        function(config, pattern);
    else
        FcDefaultSubstitute(pattern);
}

// Added in fontconfig 2.12.92, older versions only convert integers.
double FcWeightToOpenTypeDouble(double weight)
{
    RESOLVE(FcWeightToOpenTypeDouble);
    if (function)
        return function(weight);
    int (*convert)(int) = (int (*)(int)) find("FcWeightToOpenType");
    return convert ? convert((int) (weight + 0.5)) : 400;
}

const std = @import("std");

const Module = std.Build.Module;
const LazyPath = std.Build.LazyPath;

const Context = struct {
    b: *std.Build,
    target: std.Build.ResolvedTarget,
    optimize: std.builtin.Optimize,

    fn os(ctx: Context) std.Target.Os.Tag {
        return ctx.target.result.os.tag;
    }

    fn arch(ctx: Context) std.Target.Cpu.Arch {
        return ctx.target.result.cpu.arch;
    }

    fn staticLibrary(ctx: Context, name: []const u8) *std.Build.Step.Compile {
        return ctx.b.addLibrary(.{
            .name = name,
            .linkage = .static,
            .root_module = ctx.b.createModule(.{
                .target = ctx.target,
                .optimize = ctx.optimize,
                .link_libc = true,
                .pic = true,
                .sanitize_c = .off,
            }),
        });
    }
};

pub fn build(b: *std.Build) void {
    const ctx: Context = .{
        .b = b,
        .target = b.standardTargetOptions(.{}),
        .optimize = b.standardOptimizeOption(.{}),
    };
    const nanobind = b.option([]const u8, "nanobind", "Path of the installed nanobind package") orelse
        @panic("-Dnanobind=<path> is required; build through hatch to have it set for you");
    const use_asm = b.option(bool, "asm", "Use the assembly routines of libass (default: true)") orelse true;
    const system_fonts = b.option(bool, "system-fonts", "Look up fonts installed on the system (default: true)") orelse true;

    const macos_sdk: ?LazyPath = if (b.option([]const u8, "macos-sdk", "Path of the macOS SDK")) |path| .{ .cwd_relative = path } else null;

    const libass = buildLibass(ctx, use_asm, system_fonts, macos_sdk);
    const extension = buildExtension(ctx, .{ .cwd_relative = nanobind }, libass);
    // The frameworks of libass are linked here, but its search paths are not passed on.
    if (macos_sdk) |sdk| addSdkLibraries(b, extension.root_module, sdk);

    const file_name = if (ctx.os() == .windows) "_native.pyd" else "_native.abi3.so";
    b.getInstallStep().dependOn(&b.addInstallFile(extension.getEmittedBin(), file_name).step);
}

fn addSdkLibraries(b: *std.Build, module: *Module, sdk: LazyPath) void {
    module.addSystemFrameworkPath(sdk.path(b, "System/Library/Frameworks"));
    module.addLibraryPath(sdk.path(b, "usr/lib"));
}

fn buildExtension(ctx: Context, nanobind: LazyPath, libass: *std.Build.Step.Compile) *std.Build.Step.Compile {
    const b = ctx.b;
    const module = b.createModule(.{
        .target = ctx.target,
        .optimize = ctx.optimize,
        .link_libc = true,
        .link_libcpp = true,
        .pic = true,
        .strip = ctx.optimize != .debug,
        .sanitize_c = .off,
    });

    // The headers are pinned so that native and cross builds are the same.
    const cpython = b.path("deps/cpython");
    module.addIncludePath(cpython.path(ctx.b, "Include"));
    module.addIncludePath(if (ctx.os() == .windows) cpython.path(ctx.b, "PC") else b.path("python"));
    module.addIncludePath(nanobind.path(b, "include"));
    module.addIncludePath(nanobind.path(b, "ext/robin_map/include"));

    const flags = [_][]const u8{
        "-std=c++17",
        "-fvisibility=hidden",
        "-fno-strict-aliasing",
        "-DPy_LIMITED_API=0x030C0000",
        "-DNB_COMPACT_ASSERTIONS",
    };
    module.addCSourceFile(.{ .file = nanobind.path(b, "src/nb_combined.cpp"), .flags = &flags });
    module.addCSourceFile(.{ .file = b.path("profiler.cpp"), .flags = &flags });
    module.linkLibrary(libass);

    if (ctx.os() == .windows) {
        const dlltool = b.addRunFile(.zig_exe);
        dlltool.addArgs(&.{ "dlltool", "-m", switch (ctx.arch()) {
            .x86_64 => "i386:x86-64",
            .aarch64 => "arm64",
            else => @panic("unsupported Windows architecture"),
        }, "-d" });
        dlltool.addFileArg(cpython.path(ctx.b, "PC/python3.def"));
        dlltool.addArg("-l");
        module.addObjectFile(dlltool.addOutputFileArg("python3.lib"));
    }

    const extension = b.addLibrary(.{
        .name = "_native",
        .linkage = .dynamic,
        .root_module = module,
    });
    // The interpreter provides the Python symbols when it loads the module.
    if (ctx.os() != .windows) extension.linker_allow_shlib_undefined = true;
    return extension;
}

fn buildLibass(ctx: Context, use_asm: bool, system_fonts: bool, macos_sdk: ?LazyPath) *std.Build.Step.Compile {
    const b = ctx.b;
    const upstream = b.path("deps/libass");
    const lib = ctx.staticLibrary("ass");
    const module = lib.root_module;

    const windows = ctx.os() == .windows;
    const macos = ctx.os() == .macos;
    const linux = ctx.os() == .linux;
    const x86_64 = ctx.arch() == .x86_64;
    const aarch64 = ctx.arch() == .aarch64;
    const assembly = use_asm and (x86_64 or aarch64);

    const config = b.addConfigHeader(.{ .include_path = "config.h" }, .{
        .HAVE_STRDUP = 1,
        .HAVE_STRNDUP = if (windows) null else @as(?i64, 1),
        .HAVE_FSTAT = 1,
        .CONFIG_UNIBREAK = 1,
        .CONFIG_DIRECTWRITE = if (windows and system_fonts) @as(?i64, 1) else null,
        .CONFIG_CORETEXT = if (macos and system_fonts) @as(?i64, 1) else null,
        .CONFIG_FONTCONFIG = if (linux and system_fonts) @as(?i64, 1) else null,
        .ARCH_X86 = if (assembly and x86_64) @as(?i64, 1) else null,
        .ARCH_X86_64 = if (assembly and x86_64) @as(?i64, 1) else null,
        .ARCH_AARCH64 = if (assembly and aarch64) @as(?i64, 1) else null,
        .CONFIG_ASM = if (assembly) @as(?i64, 1) else null,
        .CONFIG_LARGE_TILES = 0,
        .CONFIG_SOURCEVERSION = "ass-sub-profiler",
    });
    module.addConfigHeader(config);
    module.addIncludePath(upstream);
    module.addIncludePath(upstream.path(ctx.b, "libass"));

    const flags = [_][]const u8{ "-std=gnu99", "-D_GNU_SOURCE", "-D_XPLATFORM_SOURCE", "-fno-math-errno", "-fvisibility=hidden" };
    module.addCSourceFiles(.{ .root = upstream.path(ctx.b, "libass"), .files = libass_sources, .flags = &flags });
    // Calls the wrappers in stages.c instead, everything else is unchanged.
    module.addCSourceFile(.{ .file = upstream.path(ctx.b, "libass/ass_render.c"), .flags = &(flags ++ timed_functions) });
    module.addCSourceFile(.{ .file = b.path("stages.c"), .flags = &flags });

    if (system_fonts) switch (ctx.os()) {
        .windows => {
            module.addCSourceFile(.{ .file = upstream.path(ctx.b, "libass/ass_directwrite.c"), .flags = &flags });
            module.linkSystemLibrary("gdi32", .{});
        },
        .macos => {
            module.addCSourceFile(.{ .file = upstream.path(ctx.b, "libass/ass_coretext.c"), .flags = &flags });
            if (macos_sdk) |sdk| {
                addSdkLibraries(b, module, sdk);
                module.addSystemIncludePath(sdk.path(b, "usr/include"));
            }
            module.linkFramework("ApplicationServices", .{});
            module.linkFramework("CoreFoundation", .{});
        },
        .linux => {
            // Forwards to the fontconfig of the system, loaded at runtime.
            const fontconfig = b.path("deps/fontconfig");
            module.addIncludePath(fontconfig);
            module.addCSourceFile(.{ .file = upstream.path(ctx.b, "libass/ass_fontconfig.c"), .flags = &flags });
            module.addCSourceFile(.{ .file = b.path("fontconfig_shim.c"), .flags = &flags });
        },
        else => {},
    };

    if (assembly and x86_64) {
        const nasm = b.dependency("nasm", .{ .optimize = .fast }).artifact("nasm");
        for (nasm_sources) |source| {
            const run = b.addRunArtifact(nasm);
            run.addArgs(switch (ctx.os()) {
                .windows => &.{ "-f", "win64", "-DWIN64" },
                .macos => &.{ "-f", "macho64", "-DMACHO", "-DPREFIX", "-DSTACK_ALIGNMENT=16" },
                else => &.{ "-f", "elf64", "-DELF", "-DSTACK_ALIGNMENT=16" },
            });
            run.addArgs(&.{ "-D__x86_64__", "-Dprivate_prefix=ass", "-DPIC=1", "-DARCH_X86_64=1" });
            // nasm joins include paths and file names without a separator.
            run.addDecoratedDirectoryArg("-I", upstream, "/");
            run.addDecoratedDirectoryArg("-I", upstream.path(ctx.b, "libass"), "/");
            run.addArg("-o");
            const object = run.addOutputFileArg(b.fmt("{s}.o", .{std.fs.path.stem(source)}));
            run.addFileArg(upstream.path(ctx.b, b.fmt("libass/{s}", .{source})));
            module.addObjectFile(object);
        }
    } else if (assembly) {
        const asm_flags: []const []const u8 = if (macos) &.{"-DPREFIX"} else &.{};
        module.addCSourceFiles(.{ .root = upstream.path(ctx.b, "libass"), .files = aarch64_sources, .flags = asm_flags });
    }

    module.linkLibrary(buildFreetype(ctx));
    module.linkLibrary(buildHarfbuzz(ctx));
    module.linkLibrary(buildFribidi(ctx));
    module.linkLibrary(buildUnibreak(ctx));

    lib.installHeader(upstream.path(ctx.b, "libass/ass.h"), "ass.h");
    lib.installHeader(upstream.path(ctx.b, "libass/ass_types.h"), "ass_types.h");
    return lib;
}

fn buildFreetype(ctx: Context) *std.Build.Step.Compile {
    const upstream = ctx.b.path("deps/freetype");
    const lib = ctx.staticLibrary("freetype");
    const module = lib.root_module;

    module.addIncludePath(upstream.path(ctx.b, "include"));
    const flags = [_][]const u8{"-DFT2_BUILD_LIBRARY"};
    module.addCSourceFiles(.{ .root = upstream.path(ctx.b, "src"), .files = freetype_sources, .flags = &flags });
    module.addCSourceFile(.{
        .file = upstream.path(ctx.b, if (ctx.os() == .windows) "builds/windows/ftsystem.c" else "src/base/ftsystem.c"),
        .flags = &flags,
    });
    module.addCSourceFile(.{
        .file = upstream.path(ctx.b, if (ctx.os() == .windows) "builds/windows/ftdebug.c" else "src/base/ftdebug.c"),
        .flags = &flags,
    });

    lib.installHeadersDirectory(upstream.path(ctx.b, "include"), "", .{ .include_extensions = &.{".h"} });
    return lib;
}

fn buildHarfbuzz(ctx: Context) *std.Build.Step.Compile {
    const upstream = ctx.b.path("deps/harfbuzz");
    const lib = ctx.staticLibrary("harfbuzz");
    const module = lib.root_module;

    module.link_libcpp = true;
    const threads = [_][]const u8{"-DHAVE_PTHREAD=1"};
    module.addCSourceFile(.{
        .file = upstream.path(ctx.b, "src/harfbuzz.cc"),
        .flags = if (ctx.os() == .windows) &.{} else &threads,
    });

    lib.installHeadersDirectory(upstream.path(ctx.b, "src"), "", .{ .include_extensions = &.{".h"} });
    return lib;
}

fn buildFribidi(ctx: Context) *std.Build.Step.Compile {
    const b = ctx.b;
    const upstream = b.path("deps/fribidi");
    const lib = ctx.staticLibrary("fribidi");
    const module = lib.root_module;

    const config = b.addConfigHeader(.{
        .style = .{ .autoconf_at = upstream.path(ctx.b, "lib/fribidi-config.h.in") },
        .include_path = "fribidi-config.h",
    }, .{
        .configure_input = "Generated by build.zig",
        .PACKAGE = "fribidi",
        .PACKAGE_NAME = "GNU FriBidi",
        .PACKAGE_BUGREPORT = "https://github.com/fribidi/fribidi/issues/new",
        .FRIBIDI_VERSION = "1.0.18",
        .FRIBIDI_MAJOR_VERSION = 1,
        .FRIBIDI_MINOR_VERSION = 0,
        .FRIBIDI_MICRO_VERSION = 18,
        .FRIBIDI_INTERFACE_VERSION = 4,
        .SIZEOF_INT = 4,
        .FRIBIDI_MSVC_BUILD_PLACEHOLDER = "",
    });
    module.addConfigHeader(config);
    module.addIncludePath(upstream.path(ctx.b, "lib"));
    module.addCSourceFiles(.{
        .root = upstream.path(ctx.b, "lib"),
        .files = fribidi_sources,
        .flags = &.{ "-DFRIBIDI_LIB_STATIC", "-DHAVE_STDLIB_H=1", "-DHAVE_STRING_H=1", "-DHAVE_STRINGIZE=1", "-DDONT_HAVE_FRIBIDI_CONFIG_H=0" },
    });

    lib.installHeadersDirectory(upstream.path(ctx.b, "lib"), "", .{ .include_extensions = &.{".h"} });
    lib.installConfigHeader(config);
    return lib;
}

fn buildUnibreak(ctx: Context) *std.Build.Step.Compile {
    const upstream = ctx.b.path("deps/libunibreak");
    const lib = ctx.staticLibrary("unibreak");
    lib.root_module.addCSourceFiles(.{ .root = upstream.path(ctx.b, "src"), .files = unibreak_sources });
    lib.installHeadersDirectory(upstream.path(ctx.b, "src"), "", .{ .include_extensions = &.{".h"} });
    return lib;
}

const libass_sources: []const []const u8 = &.{
    "c/c_be_blur.c", "c/c_blend_bitmaps.c",  "c/c_blur.c",    "c/c_rasterizer.c",
    "ass.c",         "ass_arabic_charmap.c", "ass_bitmap.c",  "ass_bitmap_engine.c",
    "ass_blur.c",    "ass_cache.c",          "ass_drawing.c", "ass_filesystem.c",
    "ass_font.c",    "ass_fontselect.c",     "ass_library.c", "ass_outline.c",
    "ass_parse.c",   "ass_rasterizer.c",     "ass_shaper.c",  "ass_render_api.c",
    "ass_string.c",  "ass_strtod.c",         "ass_utils.c",
};

const timed_functions = [_][]const u8{
    "-Dass_shaper_shape=prof_ass_shaper_shape",
    "-Dass_font_get_glyph=prof_ass_font_get_glyph",
    "-Dass_get_glyph_outline=prof_ass_get_glyph_outline",
    "-Dass_drawing_parse=prof_ass_drawing_parse",
    "-Dass_outline_stroke=prof_ass_outline_stroke",
    "-Dass_outline_to_bitmap=prof_ass_outline_to_bitmap",
    "-Dass_synth_blur=prof_ass_synth_blur",
};

const nasm_sources: []const []const u8 = &.{
    "x86/be_blur.asm",
    "x86/blend_bitmaps.asm",
    "x86/blur.asm",
    "x86/cpuid.asm",
    "x86/rasterizer.asm",
};

const aarch64_sources: []const []const u8 = &.{
    "aarch64/asm.S",
    "aarch64/be_blur.S",
    "aarch64/blend_bitmaps.S",
    "aarch64/blur.S",
    "aarch64/rasterizer.S",
};

const fribidi_sources: []const []const u8 = &.{
    "fribidi.c",
    "fribidi-arabic.c",
    "fribidi-bidi.c",
    "fribidi-bidi-types.c",
    "fribidi-char-sets.c",
    "fribidi-char-sets-cap-rtl.c",
    "fribidi-char-sets-cp1255.c",
    "fribidi-char-sets-cp1256.c",
    "fribidi-char-sets-iso8859-6.c",
    "fribidi-char-sets-iso8859-8.c",
    "fribidi-char-sets-utf8.c",
    "fribidi-deprecated.c",
    "fribidi-joining.c",
    "fribidi-joining-types.c",
    "fribidi-mirroring.c",
    "fribidi-brackets.c",
    "fribidi-run.c",
    "fribidi-shape.c",
};

// The other data files are included by these.
const unibreak_sources: []const []const u8 = &.{
    "unibreakbase.c",
    "unibreakdef.c",
    "linebreak.c",
    "linebreakdata.c",
    "linebreakdef.c",
    "eastasianwidthdef.c",
    "emojidef.c",
    "graphemebreak.c",
    "wordbreak.c",
};

const freetype_sources: []const []const u8 = &.{
    "autofit/autofit.c",
    "base/ftbase.c",
    "base/ftbbox.c",
    "base/ftbitmap.c",
    "base/ftglyph.c",
    "base/ftinit.c",
    "base/ftmm.c",
    "base/ftstroke.c",
    "base/ftsynth.c",
    "base/fttype1.c",
    "base/ftwinfnt.c",
    "base/ftbdf.c",
    "base/ftcid.c",
    "base/ftfstype.c",
    "base/ftgasp.c",
    "base/ftgxval.c",
    "base/ftotval.c",
    "base/ftpatent.c",
    "base/ftpfr.c",
    "bdf/bdf.c",
    "bzip2/ftbzip2.c",
    "cache/ftcache.c",
    "cff/cff.c",
    "cid/type1cid.c",
    "gzip/ftgzip.c",
    "lzw/ftlzw.c",
    "pcf/pcf.c",
    "pfr/pfr.c",
    "psaux/psaux.c",
    "pshinter/pshinter.c",
    "psnames/psnames.c",
    "raster/raster.c",
    "sdf/sdf.c",
    "sfnt/sfnt.c",
    "smooth/smooth.c",
    "svg/svg.c",
    "truetype/truetype.c",
    "type1/type1.c",
    "type42/type42.c",
    "winfonts/winfnt.c",
};

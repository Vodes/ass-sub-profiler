// Thin nanobind wrapper around libass. File access, argument handling and
// statistics live in Python; this only loads a script and times its frames.

#include <nanobind/nanobind.h>
#include <nanobind/stl/pair.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/vector.h>

#include <algorithm>
#include <chrono>
#include <climits>
#include <cstdarg>
#include <cstdio>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_set>
#include <utility>
#include <vector>

#include <ass.h>

#include "stages.h"

// Internal to libass, reachable because it is linked statically.
extern "C" unsigned ass_get_cpu_flags(unsigned mask);

namespace nb = nanobind;
using namespace nb::literals;

namespace {

// From ass_utils.h of libass.
constexpr int level_warning = 2;
constexpr int level_info = 4;

struct StageTimes {
    double shaping;
    double glyphs;
    double border;
    double rasterizing;
    double blur;
};

struct FrameStats {
    double seconds;
    StageTimes stages;
    long long total_area;
    long long largest_area;
    int bitmap_count;
};

struct BitmapStats {
    long long visible_area;
    int reused_count;
};

struct EventInfo {
    long long start;
    long long duration;
    int layer;
    std::string style;
    std::string text;
};

struct LibraryDeleter {
    void operator()(ASS_Library *library) const { ass_library_done(library); }
};
struct RendererDeleter {
    void operator()(ASS_Renderer *renderer) const { ass_renderer_done(renderer); }
};
struct TrackDeleter {
    void operator()(ASS_Track *track) const { ass_free_track(track); }
};

// Makes the track look like it only contains one event.
class SingleEventScope {
public:
    SingleEventScope(ASS_Track *track, int index) : track_(track), events_(track->events), count_(track->n_events) {
        track->events = events_ + index;
        track->n_events = 1;
    }
    ~SingleEventScope() {
        track_->events = events_;
        track_->n_events = count_;
    }
    SingleEventScope(const SingleEventScope &) = delete;
    SingleEventScope &operator=(const SingleEventScope &) = delete;

private:
    ASS_Track *track_;
    ASS_Event *events_;
    int count_;
};

class Profiler {
public:
    Profiler(nb::bytes script, const std::vector<std::pair<std::string, nb::bytes>> &fonts, int width, int height, bool system_fonts)
        : library_(ass_library_init()), system_fonts_(system_fonts) {
        if (!library_)
            throw std::runtime_error("libass could not be initialised");
        ass_set_message_cb(library_.get(), &Profiler::on_message, this);
        ass_set_extract_fonts(library_.get(), 1);

        for (const auto &[name, data] : fonts) {
            if (data.size() > INT_MAX)
                throw std::invalid_argument("font is too large: " + name);
            ass_add_font(library_.get(), name.c_str(), data.c_str(), static_cast<int>(data.size()));
        }

        // libass copies the buffer, it only lacks a const qualifier.
        track_.reset(ass_read_memory(library_.get(), const_cast<char *>(script.c_str()), script.size(), nullptr));
        if (!track_)
            throw std::invalid_argument("not a valid ASS script");

        width_ = width > 0 ? width : track_->PlayResX;
        height_ = height > 0 ? height : track_->PlayResY;
        if (width_ <= 0 || height_ <= 0)
            throw std::invalid_argument("no resolution given and the script has no PlayResX/PlayResY");

        reset();
    }

    // Starts over with empty caches.
    void reset() {
        previous_ = -1;
        previous_bitmaps_.clear();
        loaded_fonts_.clear();
        renderer_.reset();
        renderer_.reset(ass_renderer_init(library_.get()));
        if (!renderer_)
            throw std::runtime_error("the libass renderer could not be initialised");
        ass_set_frame_size(renderer_.get(), width_, height_);
        // LayoutRes takes precedence over this in libass.
        const bool has_play_res = track_->PlayResX > 0 && track_->PlayResY > 0;
        ass_set_storage_size(renderer_.get(), has_play_res ? track_->PlayResX : width_, has_play_res ? track_->PlayResY : height_);
        const int provider = system_fonts_ ? ASS_FONTPROVIDER_AUTODETECT : ASS_FONTPROVIDER_NONE;
        ass_set_fonts(renderer_.get(), nullptr, "sans-serif", provider, nullptr, 1);
    }

    std::vector<FrameStats> render_batch(const std::vector<long long> &times) {
        std::vector<FrameStats> stats;
        stats.reserve(times.size());
        for (const long long time : times) {
            font_loaded_ = false;
            FrameStats frame = render(time);
            // Loading a font is slow but only happens once, so it must not count
            // towards whichever frame happens to need it first.
            if (font_loaded_) {
                clear_bitmap_caches();
                if (previous_ >= 0)
                    render(previous_);
                frame = render(time);
            }
            stats.push_back(frame);
            previous_ = time;
        }
        return stats;
    }

    // Looks at the pixels, which would slow down timed frames by evicting the
    // data of libass from the CPU caches.
    std::vector<BitmapStats> analyze_batch(const std::vector<long long> &times) {
        std::vector<BitmapStats> stats;
        stats.reserve(times.size());
        std::unordered_set<const unsigned char *> bitmaps;
        for (const long long time : times) {
            BitmapStats frame{0, 0};
            bitmaps.clear();
            // libass frees the previous frame only after rendering this one, so
            // the same address always means the same bitmap.
            for (const ASS_Image *image = ass_render_frame(renderer_.get(), track_.get(), time, nullptr); image; image = image->next) {
                frame.visible_area += visible_area(*image);
                frame.reused_count += static_cast<int>(previous_bitmaps_.count(image->bitmap));
                bitmaps.insert(image->bitmap);
            }
            stats.push_back(frame);
            previous_bitmaps_.swap(bitmaps);
            previous_ = time;
        }
        return stats;
    }

    // Renders the lines of a frame one by one, returns them by event index.
    // The frame has to be rendered before, so that its fonts are loaded.
    std::vector<std::pair<int, FrameStats>> render_lines(long long previous, long long time) {
        std::vector<int> active;
        for (int i = 0; i < track_->n_events; i++) {
            const ASS_Event &event = track_->events[i];
            if (event.Start <= time && time < event.Start + event.Duration)
                active.push_back(i);
        }

        clear_bitmap_caches();
        // What was already visible is cached, just like during playback.
        if (previous >= 0)
            for (const int index : active)
                render_single(index, previous);

        // The caches are kept in between: the strips of a gradient share one
        // bitmap, which is only expensive once.
        std::vector<std::pair<int, FrameStats>> stats;
        stats.reserve(active.size());
        for (const int index : active)
            stats.emplace_back(index, render_single(index, time));
        return stats;
    }

    EventInfo event(int index) const {
        if (index < 0 || index >= track_->n_events)
            throw std::out_of_range("event index out of range");
        const ASS_Event &event = track_->events[index];
        const bool has_style = event.Style >= 0 && event.Style < track_->n_styles;
        return {event.Start,
                event.Duration,
                event.Layer,
                text_or_empty(has_style ? track_->styles[event.Style].Name : nullptr),
                text_or_empty(event.Text)};
    }

    int event_count() const { return track_->n_events; }
    int width() const { return width_; }
    int height() const { return height_; }

    long long duration() const {
        long long end = 0;
        for (int i = 0; i < track_->n_events; i++)
            end = std::max(end, track_->events[i].Start + track_->events[i].Duration);
        return end;
    }

    // Warnings and errors.
    const std::vector<std::string> &messages() const { return messages_; }

private:
    static std::string text_or_empty(const char *text) { return text ? text : ""; }

    static void on_message(int level, const char *format, va_list args, void *data) {
        if (level > level_info)
            return;
        char buffer[1024];
        std::vsnprintf(buffer, sizeof(buffer), format, args);
        auto *self = static_cast<Profiler *>(data);
        if (level > level_warning) {
            // A font that lacks a glyph is reported again, but was loaded before.
            if (std::string_view(buffer).rfind("fontselect: (", 0) == 0 &&self->loaded_fonts_.insert(buffer).second)
                self->font_loaded_ = true;
        } else if (self->seen_.insert(buffer).second) {
            // The same missing glyph is reported on every frame.
            self->messages_.emplace_back(buffer);
        }
    }

    FrameStats render_single(int index, long long time) {
        const SingleEventScope scope(track_.get(), index);
        return render(time);
    }

    // libass does this whenever the frame size changes, but keeps the fonts.
    void clear_bitmap_caches() {
        ass_set_frame_size(renderer_.get(), width_ + 1, height_);
        ass_set_frame_size(renderer_.get(), width_, height_);
    }

    static long long visible_area(const ASS_Image &image) {
        long long area = 0;
        for (int y = 0; y < image.h; y++) {
            const unsigned char *row = image.bitmap + static_cast<ptrdiff_t>(y) * image.stride;
            int visible = 0;
            for (int x = 0; x < image.w; x++)
                visible += row[x] != 0;
            area += visible;
        }
        return area;
    }

    FrameStats render(long long time) {
        // Their addresses can be used again from now on.
        previous_bitmaps_.clear();
        prof_stages_reset();
        const auto begin = std::chrono::steady_clock::now();
        const ASS_Image *image = ass_render_frame(renderer_.get(), track_.get(), time, nullptr);
        const auto end = std::chrono::steady_clock::now();

        const StageTimes stages{prof_stage_seconds(STAGE_SHAPING), prof_stage_seconds(STAGE_GLYPHS), prof_stage_seconds(STAGE_BORDER),
                                prof_stage_seconds(STAGE_RASTERIZING), prof_stage_seconds(STAGE_BLUR)};
        FrameStats stats{std::chrono::duration<double>(end - begin).count(), stages, 0, 0, 0};
        for (; image; image = image->next) {
            // Not stride * h: images cut out by a rectangular clip keep the
            // stride of the bitmap they came from.
            const long long area = static_cast<long long>(image->w) * image->h;
            stats.total_area += area;
            stats.largest_area = std::max(stats.largest_area, area);
            stats.bitmap_count++;
        }
        return stats;
    }

    // Destroyed in reverse order: renderer, track, library, then the message
    // storage that libass may still write to while shutting down.
    std::vector<std::string> messages_;
    std::unordered_set<std::string> seen_;
    std::unordered_set<std::string> loaded_fonts_;
    bool font_loaded_ = false;
    std::unique_ptr<ASS_Library, LibraryDeleter> library_;
    std::unique_ptr<ASS_Track, TrackDeleter> track_;
    std::unique_ptr<ASS_Renderer, RendererDeleter> renderer_;
    bool system_fonts_;
    int width_ = 0;
    int height_ = 0;
    // The time of the last frame, negative if there is none.
    long long previous_ = -1;
    // Of the last analyzed frame.
    std::unordered_set<const unsigned char *> previous_bitmaps_;
};

// Script text can contain invalid UTF-8, which must not make it unreadable.
nb::str decode(const std::string &text) {
    return nb::steal<nb::str>(PyUnicode_DecodeUTF8(text.data(), static_cast<Py_ssize_t>(text.size()), "replace"));
}

// The meaning of the flags depends on the architecture.
std::vector<std::string> simd() {
    std::vector<std::string> names;
    const unsigned flags = ass_get_cpu_flags(~0u);
#if defined(__aarch64__)
    if (flags & 0x1)
        names.emplace_back("NEON");
#elif defined(__x86_64__)
    if (flags & 0x1)
        names.emplace_back("SSE2");
    if (flags & 0x2)
        names.emplace_back("SSSE3");
    if (flags & 0x4)
        names.emplace_back("AVX2");
#endif
    return names;
}

std::string libass_version() {
    const int version = ass_library_version();
    char buffer[32];
    // Encoded as BCD, e.g. 0x01705000 for 0.17.5.
    std::snprintf(buffer, sizeof(buffer), "%x.%x.%x", static_cast<unsigned>(version) >> 28, (version >> 20) & 0xFF, (version >> 12) & 0xFF);
    return buffer;
}

} // namespace

NB_MODULE(_native, m) {
    m.doc() = "Times libass while it renders the frames of a subtitle script.";

    nb::class_<StageTimes>(m, "StageTimes")
        .def_ro("shaping", &StageTimes::shaping)
        .def_ro("glyphs", &StageTimes::glyphs)
        .def_ro("border", &StageTimes::border)
        .def_ro("rasterizing", &StageTimes::rasterizing)
        .def_ro("blur", &StageTimes::blur);

    nb::class_<FrameStats>(m, "FrameStats")
        .def_ro("seconds", &FrameStats::seconds)
        .def_ro("stages", &FrameStats::stages)
        .def_ro("total_area", &FrameStats::total_area)
        .def_ro("largest_area", &FrameStats::largest_area)
        .def_ro("bitmap_count", &FrameStats::bitmap_count);

    nb::class_<BitmapStats>(m, "BitmapStats")
        .def_ro("visible_area", &BitmapStats::visible_area)
        .def_ro("reused_count", &BitmapStats::reused_count);

    nb::class_<EventInfo>(m, "EventInfo")
        .def_ro("start", &EventInfo::start)
        .def_ro("duration", &EventInfo::duration)
        .def_ro("layer", &EventInfo::layer)
        .def_prop_ro("style", [](const EventInfo &event) { return decode(event.style); })
        .def_prop_ro("text", [](const EventInfo &event) { return decode(event.text); });

    const auto release_gil = nb::call_guard<nb::gil_scoped_release>();

    nb::class_<Profiler>(m, "Profiler")
        .def(nb::init<nb::bytes, const std::vector<std::pair<std::string, nb::bytes>> &, int, int, bool>(), "script"_a, "fonts"_a,
             nb::kw_only(), "width"_a = 0, "height"_a = 0, "system_fonts"_a = true)
        .def("reset", &Profiler::reset, release_gil)
        .def("render_batch", &Profiler::render_batch, "times"_a, release_gil)
        .def("analyze_batch", &Profiler::analyze_batch, "times"_a, release_gil)
        .def("render_lines",&Profiler::render_lines, "previous"_a, "time"_a, release_gil)
        .def("event", &Profiler::event, "index"_a, release_gil)
        .def("messages",
             [](const Profiler &profiler) {
                 nb::typed<nb::list, nb::str> messages;
                 for (const std::string &message : profiler.messages())
                     messages.append(decode(message));
                 return messages;
             })
        .def_prop_ro("event_count", &Profiler::event_count)
        .def_prop_ro("duration", &Profiler::duration)
        .def_prop_ro("width", &Profiler::width)
        .def_prop_ro("height", &Profiler::height);

    m.def("libass_version", &libass_version);
    m.def("simd", &simd, "SIMD instruction sets libass uses on this CPU.");
}

// Tiny C ABI over libprojectM 3.x (C++ API) so Zebamp can drive it via ctypes.
#include <libprojectM/projectM.hpp>
#define GL_GLEXT_PROTOTYPES
#include <GL/gl.h>
#include <GL/glext.h>
#include <cstring>
#include <exception>
#include <string>
#include <vector>

namespace {
std::string g_error;
struct PM {
    projectM *pm;
    std::string name;
    // Two pixel-pack buffers for reading frames back without stalling: frame N
    // is queued into one while frame N-1 is copied out of the other.
    GLuint pbo[2] = {0, 0};
    int pbo_w = 0, pbo_h = 0, pbo_next = 0;
    bool pbo_filled = false;
};

bool is_native(projectM *pm, unsigned i) {
    const std::string n = pm->getPresetName(i);
    return n.size() > 3 && n.compare(n.size() - 3, 3, ".so") == 0;
}

void free_pbos(PM *p) {
    if (p->pbo[0]) glDeleteBuffers(2, p->pbo);
    p->pbo[0] = p->pbo[1] = 0;
    p->pbo_w = p->pbo_h = 0;
    p->pbo_filled = false;
}
}

extern "C" {

void *zpm_create(const char *presets, const char *datadir, int w, int h, int fps,
                 int mesh_x, int mesh_y, int tex, int duration, int smooth, int shuffle,
                 int hardcut, int hardcut_duration, float hardcut_sens, float beat_sens, int aspect) {
    try {
        projectM::Settings s;
        s.meshX = mesh_x;
        s.meshY = mesh_y;
        s.fps = fps;
        s.textureSize = tex;
        s.windowWidth = w;
        s.windowHeight = h;
        s.presetURL = presets;
        s.datadir = datadir;
        s.titleFontURL = std::string(datadir) + "/fonts/Vera.ttf";
        s.menuFontURL = std::string(datadir) + "/fonts/VeraMono.ttf";
        s.presetDuration = duration;
        s.smoothPresetDuration = smooth;
        s.hardcutEnabled = hardcut != 0;
        s.hardcutDuration = hardcut_duration;
        s.hardcutSensitivity = hardcut_sens;
        s.beatSensitivity = beat_sens;
        s.aspectCorrection = aspect != 0;
        s.easterEgg = 1.0f;
        s.shuffleEnabled = shuffle != 0;
        s.softCutRatingsEnabled = false;
        PM *p = new PM;
        p->pm = new projectM(s, 0);
        return p;
    } catch (const std::exception &e) {
        g_error = e.what();
        return nullptr;
    } catch (...) {
        g_error = "unknown error";
        return nullptr;
    }
}

const char *zpm_error() { return g_error.c_str(); }

void zpm_destroy(void *h) {
    PM *p = static_cast<PM *>(h);
    if (!p) return;
    free_pbos(p);           // the caller makes the GL context current first
    // projectM 3.1 unloads the native preset libraries (lib*.so) before it
    // deletes its two presets (the active one and the one fading in): if
    // either is native, the destructor then calls into unloaded code and
    // crashes.  Replace both with .milk presets first: a soft select fills
    // the fading-in slot, a hard cut the active one.
    std::vector<unsigned> milk;
    for (unsigned i = 0, n = p->pm->getPlaylistSize(); i < n && milk.size() < 2; ++i)
        if (!is_native(p->pm, i)) milk.push_back(i);
    if (!milk.empty()) {
        p->pm->selectPreset(milk[0], false);
        p->pm->selectPreset(milk.back(), true);
    }
    delete p->pm;
    delete p;
}

void zpm_resize(void *h, int w, int hh) { static_cast<PM *>(h)->pm->projectM_resetGL(w, hh); }
void zpm_render(void *h) { static_cast<PM *>(h)->pm->renderFrame(); }

// Queue a read of the frame just rendered into the bound framebuffer and copy
// the previous frame into dst (w*h BGRA pixels, which is QImage::Format_RGB32
// on little-endian machines).  Rows stay in GL order: projectM draws its frame
// upside down, so GL's bottom-up order is the picture the right way up.  A synchronous read would
// make the CPU wait for the GPU to finish the frame and leave the GPU idle
// while the CPU paints; one frame of latency (~16 ms) lets both work at once.
// Returns 1 when dst received a frame, 0 on the first frame after a resize.
int zpm_readback(void *h, unsigned char *dst, int w, int hh) {
    PM *p = static_cast<PM *>(h);
    const size_t row = (size_t)w * 4, size = row * (size_t)hh;
    if (p->pbo_w != w || p->pbo_h != hh) {
        free_pbos(p);
        glGenBuffers(2, p->pbo);
        for (GLuint b : p->pbo) {
            glBindBuffer(GL_PIXEL_PACK_BUFFER, b);
            glBufferData(GL_PIXEL_PACK_BUFFER, (GLsizeiptr)size, nullptr, GL_STREAM_READ);
        }
        p->pbo_w = w;
        p->pbo_h = hh;
        p->pbo_next = 0;
    }
    // leave the GL state as projectM had it
    GLint old_align = 4, old_pack = 0;
    glGetIntegerv(GL_PACK_ALIGNMENT, &old_align);
    glGetIntegerv(GL_PIXEL_PACK_BUFFER_BINDING, &old_pack);
    glPixelStorei(GL_PACK_ALIGNMENT, 4);
    glBindBuffer(GL_PIXEL_PACK_BUFFER, p->pbo[p->pbo_next]);
    glReadPixels(0, 0, w, hh, GL_BGRA, GL_UNSIGNED_BYTE, nullptr);
    const int other = p->pbo_next ^ 1;
    int got = 0;
    if (p->pbo_filled) {
        glBindBuffer(GL_PIXEL_PACK_BUFFER, p->pbo[other]);
        auto *src = static_cast<const unsigned char *>(
            glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, (GLsizeiptr)size, GL_MAP_READ_BIT));
        if (src) {
            std::memcpy(dst, src, size);
            glUnmapBuffer(GL_PIXEL_PACK_BUFFER);
            got = 1;
        }
    }
    glBindBuffer(GL_PIXEL_PACK_BUFFER, (GLuint)old_pack);
    glPixelStorei(GL_PACK_ALIGNMENT, old_align);
    p->pbo_filled = true;
    p->pbo_next = other;
    return got;
}

void zpm_pcm_float(void *h, const float *data, int n) {
    static_cast<PM *>(h)->pm->pcm()->addPCMfloat(data, n);
}

void zpm_next(void *h, int hard) { static_cast<PM *>(h)->pm->selectNext(hard != 0); }
void zpm_prev(void *h, int hard) { static_cast<PM *>(h)->pm->selectPrevious(hard != 0); }
void zpm_random(void *h, int hard) { static_cast<PM *>(h)->pm->selectRandom(hard != 0); }
void zpm_lock(void *h, int on) { static_cast<PM *>(h)->pm->setPresetLock(on != 0); }
int zpm_locked(void *h) { return static_cast<PM *>(h)->pm->isPresetLocked() ? 1 : 0; }
void zpm_shuffle(void *h, int on) { static_cast<PM *>(h)->pm->setShuffleEnabled(on != 0); }
unsigned zpm_count(void *h) { return static_cast<PM *>(h)->pm->getPlaylistSize(); }

int zpm_index(void *h) {
    unsigned i = 0;
    return static_cast<PM *>(h)->pm->selectedPresetIndex(i) ? (int)i : -1;
}

const char *zpm_name(void *h, unsigned i) {
    PM *p = static_cast<PM *>(h);
    if (i >= p->pm->getPlaylistSize()) return "";
    p->name = p->pm->getPresetName(i);
    return p->name.c_str();
}

void zpm_select(void *h, unsigned i, int hard) { static_cast<PM *>(h)->pm->selectPreset(i, hard != 0); }
void zpm_title(void *h, const char *t) { static_cast<PM *>(h)->pm->projectM_setTitle(t ? t : ""); }
void zpm_duration(void *h, int sec) { static_cast<PM *>(h)->pm->changePresetDuration(sec); }
void zpm_toast(void *h, const char *t) { static_cast<PM *>(h)->pm->setToastMessage(t ? t : ""); }
void zpm_key(void *h, int ev, int key, int mod) {
    static_cast<PM *>(h)->pm->key_handler((projectMEvent)ev, (projectMKeycode)key, (projectMModifier)mod);
}

}

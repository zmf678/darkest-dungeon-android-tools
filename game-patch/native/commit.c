#define _GNU_SOURCE
#define _XOPEN_SOURCE 700

#include <dlfcn.h>
#include <GLES3/gl3.h>
#include <ftw.h>
#include <jni.h>
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "intro_flow.h"
#include "video_planes.h"

/* Offsets for the hash-checked Wicked 2.2.2 libddnx.so.
 * All import targets live on the same GOT data page (0x127000), so hooking
 * only toggles PROT_READ <-> PROT_READ|PROT_WRITE and never triggers SELinux execmod.
 */
static const uintptr_t COMMIT_CALL = 0xab338;
static const uintptr_t NX_START_IMPORT = 0x127360;
static const uintptr_t NX_START = 0xa92b4;
static const uintptr_t NX_BASE = 0x12c528;
static const uintptr_t NX_SIZE = 0x12c538;
static const uintptr_t NFTW_IMPORT = 0x127590;
static const uintptr_t DLSYM_IMPORT = 0x127738;
static const uintptr_t EGL_GET_PROC_IMPORT = 0x127798;
static const uintptr_t TARGET_FPS_DATA = 0x12bdc8;
static const uint32_t EXPECTED_CALL = 0x9401782e;

typedef int (*WalkCallback)(const char *, const struct stat *, int, struct FTW *);
typedef int (*Walk)(const char *, WalkCallback, int, int);
typedef void *(*DlsymFn)(void *, const char *);
typedef void *(*EglGetProcFn)(const char *);
typedef int32_t (*SetFrameRateFn)(void *, float, int8_t);
typedef unsigned int (*EglPresentationTimeFn)(void *, void *, int64_t);

static JavaVM *vm;
static jclass bridge;
static jmethodID after_commit;
static Walk original_walk;
static uintptr_t commit_return;
static uintptr_t ddnx_base;
static int intro_fd = -1;
static int (*original_start)(void);

static DlsymFn original_dlsym;
static EglGetProcFn original_egl_get_proc;
static SetFrameRateFn real_set_frame_rate;
static EglPresentationTimeFn real_presentation_time;
static PFNGLTEXIMAGE2DPROC real_tex_image;
static int target_fps = 60;
static int64_t last_pts_ns = 0;

static void capture(void) {
    JNIEnv *env;
    jint status = (*vm)->GetEnv(vm, (void **)&env, JNI_VERSION_1_6);
    int attach = status == JNI_EDETACHED;
    if (status != JNI_OK && !attach) return;
    if (attach && (*vm)->AttachCurrentThread(vm, &env, NULL) != JNI_OK) return;
    (*env)->CallStaticVoidMethod(env, bridge, after_commit);
    if ((*env)->ExceptionCheck(env)) {
        (*env)->ExceptionDescribe(env);
        (*env)->ExceptionClear(env);
    }
    if (attach) (*vm)->DetachCurrentThread(vm);
}

static int walk_then_capture(const char *root, WalkCallback callback, int fd_limit, int flags) {
    int result = original_walk(root, callback, fd_limit, flags);
    if (result == 0 && (uintptr_t)__builtin_return_address(0) == commit_return) capture();
    return result;
}

static int32_t hooked_set_frame_rate(void *window, float frame_rate, int8_t compatibility) {
    SetFrameRateFn fn = __atomic_load_n(&real_set_frame_rate, __ATOMIC_ACQUIRE);
    if (!fn) return 0;
    int fps = __atomic_load_n(&target_fps, __ATOMIC_ACQUIRE);
    if (fps > 60 && frame_rate > 35.0f) {
        frame_rate = (float)fps;
    }
    return fn(window, frame_rate, compatibility);
}

static void *hooked_dlsym(void *handle, const char *symbol) {
    void *res = original_dlsym(handle, symbol);
    if (res && symbol && strcmp(symbol, "ANativeWindow_setFrameRate") == 0) {
        __atomic_store_n(&real_set_frame_rate, (SetFrameRateFn)res, __ATOMIC_RELEASE);
        return (void *)hooked_set_frame_rate;
    }
    return res;
}

static unsigned int hooked_presentation_time(void *dpy, void *surface, int64_t pts) {
    EglPresentationTimeFn fn = __atomic_load_n(&real_presentation_time, __ATOMIC_ACQUIRE);
    if (!fn) return 1;
    int fps = __atomic_load_n(&target_fps, __ATOMIC_ACQUIRE);
    if (fps <= 60) {
        return fn(dpy, surface, pts);
    }
    /* Preserve 30 fps cutscene pacing when libddnx.so explicitly selects 30.0f. */
    if (ddnx_base) {
        float engine_fps = *(const float *)(ddnx_base + TARGET_FPS_DATA);
        if (engine_fps > 1.0f && engine_fps <= 35.0f) {
            last_pts_ns = 0;
            return fn(dpy, surface, pts);
        }
    }
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    int64_t now_ns = (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
    int64_t period_ns = 1000000000LL / (int64_t)fps;
    int64_t next_ns = last_pts_ns + period_ns;
    if (next_ns < now_ns) next_ns = now_ns;
    last_pts_ns = next_ns;
    return fn(dpy, surface, next_ns);
}

static void GL_APIENTRY __attribute__((noinline))
movie_tex_image(GLenum target, GLint level, GLint internal, GLsizei width, GLsizei height,
                GLint border, GLenum format, GLenum type, const void *pixels) {
    PFNGLTEXIMAGE2DPROC upload = __atomic_load_n(&real_tex_image, __ATOMIC_ACQUIRE);
    if (!pixels && (internal == GL_R8 || internal == GL_RG8)) {
        uintptr_t image = *(const uintptr_t *)(ddnx_base + NX_BASE);
        uintptr_t caller = (uintptr_t)__builtin_extract_return_addr(__builtin_return_address(0));
        int value = image && caller >= image ? movie_plane_value(caller - image, target, level,
                            internal, border, format, type, pixels) : 0;
        if (value) {
            GLint buffer = -1, alignment = 0, row_length = -1, skip_rows = -1, skip_pixels = -1;
            glGetIntegerv(GL_PIXEL_UNPACK_BUFFER_BINDING, &buffer);
            glGetIntegerv(GL_UNPACK_ALIGNMENT, &alignment);
            glGetIntegerv(GL_UNPACK_ROW_LENGTH, &row_length);
            glGetIntegerv(GL_UNPACK_SKIP_ROWS, &skip_rows);
            glGetIntegerv(GL_UNPACK_SKIP_PIXELS, &skip_pixels);
            size_t bytes = movie_plane_bytes(value, width, height, alignment, buffer,
                                             row_length, skip_rows, skip_pixels);
            void *black = bytes ? malloc(bytes) : NULL;
            if (black) {
                memset(black, value, bytes);
                upload(target, level, internal, width, height, border, format, type, black);
                free(black);
                return;
            }
        }
    }
    upload(target, level, internal, width, height, border, format, type, pixels);
}

static void *hooked_egl_get_proc(const char *procname) {
    void *res = original_egl_get_proc(procname);
    if (res && procname && strcmp(procname, "glTexImage2D") == 0) {
        __atomic_store_n(&real_tex_image, (PFNGLTEXIMAGE2DPROC)res, __ATOMIC_RELEASE);
        return (void *)movie_tex_image;
    }
    if (res && procname && strcmp(procname, "eglPresentationTimeANDROID") == 0 &&
        __atomic_load_n(&target_fps, __ATOMIC_ACQUIRE) > 60) {
        __atomic_store_n(&real_presentation_time, (EglPresentationTimeFn)res, __ATOMIC_RELEASE);
        return (void *)hooked_presentation_time;
    }
    return res;
}

static int find_library(struct dl_phdr_info *image, size_t size, void *result) {
    (void)size;
    const char *name = strrchr(image->dlpi_name, '/');
    name = name ? name + 1 : image->dlpi_name;
    if (strcmp(name, "libddnx.so") != 0) return 0;
    *(uintptr_t *)result = image->dlpi_addr;
    return 1;
}

static int patch_got_slot(uintptr_t slot_addr, void *expected, void *replacement, void **saved_out) {
    void **entry = (void **)slot_addr;
    void *current = __atomic_load_n(entry, __ATOMIC_ACQUIRE);
    if (current == replacement) return 0;
    if (!current || (expected && current != expected)) return 2;

    long page_size = sysconf(_SC_PAGESIZE);
    if (page_size <= 0) return 6;
    void *page = (void *)((uintptr_t)entry & ~((uintptr_t)page_size - 1));
    if (mprotect(page, (size_t)page_size, PROT_READ | PROT_WRITE) != 0) return 7;
    if (saved_out) *saved_out = current;
    __atomic_store_n(entry, replacement, __ATOMIC_RELEASE);
    if (mprotect(page, (size_t)page_size, PROT_READ) != 0) return 8;
    return 0;
}

/* Called once in :nx after nx_load and before the game thread starts.
 * The normal launch path never installs this callback or changes media APIs. */
static int start_without_intro(void) {
    void *image = *(void **)(ddnx_base + NX_BASE);
    size_t size = *(size_t *)(ddnx_base + NX_SIZE);
    int route = intro_route(image, size, 1);
    if (intro_fd >= 0) dprintf(intro_fd, "intro.route=%d\n", route);
    int result = route < 0 ? 0 : original_start();
    if (intro_fd >= 0) {
        dprintf(intro_fd, "nx.start=%d\n", result);
        close(intro_fd);
        intro_fd = -1;
    }
    return result;
}

JNIEXPORT jint JNICALL
Java_dev_torcharchive_game_IntroPlayback_installSkip(JNIEnv *env, jclass type, jint fd) {
    (void)env;
    (void)type;
    if (!ddnx_base || original_start) return 1;
    intro_fd = dup(fd);
    if (intro_fd < 0) return 2;
    void *expected = (void *)(ddnx_base + NX_START);
    original_start = (int (*)(void))expected;
    int rc = patch_got_slot(ddnx_base + NX_START_IMPORT, expected, (void *)start_without_intro, NULL);
    if (rc) {
        close(intro_fd);
        intro_fd = -1;
        return 10 + rc;
    }
    return 0;
}

JNIEXPORT jint JNICALL
Java_dev_torcharchive_game_GameArchive_installCommitCallback(JNIEnv *env, jclass type) {
    if (original_walk) return 0;
    uintptr_t base = 0;
    dl_iterate_phdr(find_library, &base);
    if (!base || *(const uint32_t *)(base + COMMIT_CALL) != EXPECTED_CALL) return 1;
    ddnx_base = base;

    if ((*env)->GetJavaVM(env, &vm) != JNI_OK) return 3;
    after_commit = (*env)->GetStaticMethodID(env, type, "afterCommit", "()V");
    if (!after_commit) return 4;
    bridge = (*env)->NewGlobalRef(env, type);
    if (!bridge) return 5;

    commit_return = base + COMMIT_CALL + sizeof(uint32_t);
    void *saved = NULL;
    int rc = patch_got_slot(base + NFTW_IMPORT, dlsym(RTLD_DEFAULT, "nftw"),
                            (void *)walk_then_capture, &saved);
    if (rc != 0) return rc;
    original_walk = (Walk)saved;
    return 0;
}

JNIEXPORT jint JNICALL
Java_dev_torcharchive_game_GameArchive_setNativeTargetFps(JNIEnv *env, jclass type, jint fps) {
    (void)env;
    (void)type;
    if (fps < 30) fps = 30;
    if (fps > 165) fps = 165;
    __atomic_store_n(&target_fps, (int)fps, __ATOMIC_RELEASE);
    last_pts_ns = 0;

    uintptr_t base = ddnx_base;
    if (!base) {
        dl_iterate_phdr(find_library, &base);
        if (!base) return 1;
        ddnx_base = base;
    }

    /* The player requests its texture function on 60 Hz devices too.
     * Keep the frame pacing and ANativeWindow changes exclusive to high refresh. */
    if (!original_egl_get_proc) {
        void *egl_proc = dlsym(RTLD_DEFAULT, "eglGetProcAddress");
        void *saved_egl = NULL;
        int rc = patch_got_slot(base + EGL_GET_PROC_IMPORT, egl_proc,
                                (void *)hooked_egl_get_proc, &saved_egl);
        if (saved_egl) original_egl_get_proc = (EglGetProcFn)saved_egl;
        if (rc != 0) return 20 + rc;
    }

    if (fps > 60 && !original_dlsym) {
        void *saved_dlsym = NULL;
        int rc1 = patch_got_slot(base + DLSYM_IMPORT, (void *)dlsym,
                                 (void *)hooked_dlsym, &saved_dlsym);
        if (rc1 != 0) return 10 + rc1;
        original_dlsym = (DlsymFn)saved_dlsym;
    }

    return 0;
}

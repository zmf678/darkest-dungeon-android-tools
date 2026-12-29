/* Compiled only for --lab, included by commit.c. Observe the Android calls
 * made by the NX player, including failures before VideoPlayback::Start. */
#pragma once
#include <media/NdkMediaExtractor.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include "intro_flow.h"

static int trial_fd = -1;
static int trial_skip;
static unsigned int trial_lines;
static int (*real_nx_start)(void);

/* Write complete lines to the app-private file before control goes back to
 * the game. Do not retain filenames, pointers, user data or Android logs. */
static void trial_note(const char *format, ...) __attribute__((format(printf, 1, 2)));
static void trial_note(const char *format, ...) {
    if (trial_fd < 0 || __atomic_fetch_add(&trial_lines, 1, __ATOMIC_RELAXED) >= 64) return;
    int saved_errno = errno;
    char buf[112];
    va_list args;
    va_start(args, format);
    int n = vsnprintf(buf, sizeof(buf) - 1, format, args);
    va_end(args);
    if (n > 0 && (size_t)n < sizeof(buf) - 1) {
        buf[n++] = '\n';
        ssize_t written = write(trial_fd, buf, (size_t)n);
        (void)written;
    }
    errno = saved_errno;
}

static int trial_start(void) {
    /* nxStart invokes nx_start synchronously after nx_load succeeds, before
     * spawning nnMain. No race with a running front-end or video thread. */
    void *image = *(void **)(ddnx_base + 0x12c528);  /* nx_base */
    size_t size = *(size_t *)(ddnx_base + 0x12c538); /* nx_size */
    int route = intro_route(image, size, trial_skip);
    trial_note("intro.route=%d", route);
    if (route < 0) return 0;
    int result = real_nx_start();
    trial_note("nx.start=%d", result);
    return result;
}

static AMediaExtractor *(*real_extractor)(void);
static AMediaExtractor *trial_extractor(void) {
    AMediaExtractor *result = real_extractor();
    trial_note("extractor.new=%s", result ? "ok" : "null");
    return result;
}

static media_status_t (*real_fd)(AMediaExtractor *, int, off64_t, off64_t);
static media_status_t trial_source_fd(AMediaExtractor *e, int fd, off64_t offset, off64_t length) {
    trial_note("source.fd offset=%lld length=%lld", (long long)offset, (long long)length);
    media_status_t status = real_fd(e, fd, offset, length);
    trial_note("source.fd.rc=%d", status);
    return status;
}

static media_status_t (*real_custom)(AMediaExtractor *, AMediaDataSource *);
static media_status_t trial_custom(AMediaExtractor *e, AMediaDataSource *source) {
    trial_note("source.custom.begin");
    media_status_t status = real_custom(e, source);
    trial_note("source.custom.rc=%d", status);
    return status;
}

static size_t (*real_count)(AMediaExtractor *);
static size_t trial_count(AMediaExtractor *e) {
    size_t count = real_count(e);
    trial_note("tracks=%zu", count);
    return count;
}

static const char *trial_type(const char *mime) {
    if (!mime) return "none";
    if (!strcmp(mime, "video/avc")) return "avc";
    if (!strcmp(mime, "audio/mp4a-latm")) return "aac";
    return "other";
}

static AMediaFormat *(*real_format)(AMediaExtractor *, size_t);
static AMediaFormat *trial_format(AMediaExtractor *e, size_t index) {
    AMediaFormat *format = real_format(e, index);
    if (!format) {
        trial_note("track[%zu]=null", index);
        return NULL;
    }
    const char *mime = NULL;
    int32_t width = 0, height = 0, rate = 0, channels = 0;
    AMediaFormat_getString(format, "mime", &mime);
    AMediaFormat_getInt32(format, "width", &width);
    AMediaFormat_getInt32(format, "height", &height);
    AMediaFormat_getInt32(format, "sample-rate", &rate);
    AMediaFormat_getInt32(format, "channel-count", &channels);
    trial_note("track[%zu]=%s %dx%d %dHz %dch", index, trial_type(mime), width, height, rate, channels);
    return format;
}

static media_status_t (*real_select)(AMediaExtractor *, size_t);
static media_status_t trial_select(AMediaExtractor *e, size_t index) {
    media_status_t status = real_select(e, index);
    trial_note("select[%zu].rc=%d", index, status);
    return status;
}

static AMediaCodec *(*real_decoder)(const char *);
static AMediaCodec *trial_decoder(const char *mime) {
    trial_note("decoder.create=%s", trial_type(mime));
    AMediaCodec *codec = real_decoder(mime);
    trial_note("decoder.created=%s", codec ? "ok" : "null");
    return codec;
}

static media_status_t (*real_configure)(AMediaCodec *, const AMediaFormat *, ANativeWindow *, AMediaCrypto *, uint32_t);
static media_status_t trial_configure(AMediaCodec *codec, const AMediaFormat *format, ANativeWindow *surface,
                                     AMediaCrypto *crypto, uint32_t flags) {
    trial_note("decoder.configure.begin");
    media_status_t status = real_configure(codec, format, surface, crypto, flags);
    trial_note("decoder.configure.rc=%d", status);
    return status;
}

static media_status_t (*real_codec_start)(AMediaCodec *);
static media_status_t trial_codec_start(AMediaCodec *codec) {
    trial_note("decoder.start.begin");
    media_status_t status = real_codec_start(codec);
    trial_note("decoder.start.rc=%d", status);
    return status;
}

JNIEXPORT jint JNICALL
Java_dev_torcharchive_game_IntroTrial_install(JNIEnv *env, jclass type, jint fd, jboolean skip) {
    (void)env;
    (void)type;
    if (!ddnx_base || trial_fd >= 0) return 1;
    trial_fd = dup(fd);
    if (trial_fd < 0) return 2;
    trial_skip = skip;
    void *saved = NULL;
    int rc = patch_got_slot(ddnx_base + 0x127360, (void *)(ddnx_base + 0xa92b4),
                            (void *)trial_start, &saved);
    if (rc) {
        trial_note("bridge.start.error=%d", rc);
        return 10 + rc;
    }
    real_nx_start = (int (*)(void))saved;
    /* Resolve by symbol as well as offset. An unavailable media observation
     * must never change the original player's return values or block skip. */
    void *media = dlopen("libmediandk.so", RTLD_NOW | RTLD_LOCAL);
    if (!media) {
        trial_note("media.unavailable");
        return 0;
    }
    int installed = 0;
#define OBSERVE(offset, name, handler, original) do { \
        void *expected = dlsym(media, #name); \
        original = (__typeof__(original))expected; \
        if (expected && patch_got_slot(ddnx_base + (offset), expected, (void *)(handler), NULL) == 0) { \
            ++installed; \
        } else trial_note("unavailable=" #name); \
    } while (0)
    OBSERVE(0x127a18, AMediaExtractor_new, trial_extractor, real_extractor);
    OBSERVE(0x127a20, AMediaExtractor_setDataSourceFd, trial_source_fd, real_fd);
    OBSERVE(0x127aa8, AMediaExtractor_setDataSourceCustom, trial_custom, real_custom);
    OBSERVE(0x127a28, AMediaExtractor_getTrackCount, trial_count, real_count);
    OBSERVE(0x127a30, AMediaExtractor_getTrackFormat, trial_format, real_format);
    OBSERVE(0x127a38, AMediaExtractor_selectTrack, trial_select, real_select);
    OBSERVE(0x127ac8, AMediaCodec_createDecoderByType, trial_decoder, real_decoder);
    OBSERVE(0x127ae0, AMediaCodec_configure, trial_configure, real_configure);
    OBSERVE(0x127af0, AMediaCodec_start, trial_codec_start, real_codec_start);
#undef OBSERVE
    dlclose(media);
    trial_note("media.observers=%d/9", installed);
    return 0;
}

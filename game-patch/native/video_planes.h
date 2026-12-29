#pragma once
#include <stddef.h>
#include <stdint.h>

/* The pinned NX renderer creates R8 and RG8 with NULL pixels, then draws
 * while waiting for the first NV12 upload. Zero UV is green. The shader
 * expects limited-range black (Y=16, Cb=Cr=128). Only match the two
 * allocation sites. Actual frames arrive separately via glTexSubImage2D. */
enum { VIDEO_Y_RETURN = 0x8c8a14, VIDEO_UV_RETURN = 0x8c8adc };

static inline int movie_plane_value(uintptr_t caller, unsigned target, int level,
                                    int internal, int border, unsigned format,
                                    unsigned type, const void *pixels) {
    if (pixels || target != 0x0de1 /* GL_TEXTURE_2D */ || level || border ||
        type != 0x1401 /* GL_UNSIGNED_BYTE */) return 0;
    if (caller == VIDEO_Y_RETURN && internal == 0x8229 && format == 0x1903) return 16;  /* R8, RED */
    if (caller == VIDEO_UV_RETURN && internal == 0x822b && format == 0x8227) return 128; /* RG8, RG */
    return 0;
}

/* Respect unpack alignment without modifying any GL state. A NULL pointer
 * with a pixel buffer bound means offset zero, not an empty allocation. */
static inline size_t movie_plane_bytes(int value, int width, int height, int alignment,
                                       int buffer, int row_length, int skip_rows, int skip_pixels) {
    if (buffer || row_length || skip_rows || skip_pixels) return 0;
    if (alignment != 1 && alignment != 2 && alignment != 4 && alignment != 8) return 0;
    if (value != 16 && value != 128) return 0;
    int limit = value == 16 ? 4096 : 2048;
    if (width < 1 || height < 1 || width > limit || height > limit) return 0;
    size_t row = (size_t)width * (value == 16 ? 1 : 2);
    size_t mask = (size_t)alignment - 1;
    return ((row + mask) & ~mask) * (size_t)height;
}

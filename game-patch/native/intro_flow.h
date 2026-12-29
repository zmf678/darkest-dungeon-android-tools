/* Only the front-end state table of the bundled NX build is supported.
 * The two splash exits (normal and alternate) both queue house_of_ruin.
 * The following state already implements leaving the trailer, including
 * loading the save list. Never skip the campaign or other movie states. */
#pragma once
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

enum { INTRO_TABLE = 0xf18baa, INTRO_STATES = 12 };

static int intro_route(void *image, size_t size, int skip) {
    if (!skip) return 0;
    if (!image || size < INTRO_TABLE + INTRO_STATES * sizeof(uint16_t)) return -1;
    uint8_t *base = image;
    uint16_t *states = (uint16_t *)(base + INTRO_TABLE);
    /* Each entry is a displacement in instructions from the dispatcher.
     * Validate both its lookup and all destinations before changing data. */
    static const uint16_t expected[INTRO_STATES] = {
        0, 0x238, 0x157, 0x19a, 0xae, 0x291, 0x2e0, 0x1d5, 0x33b, 0x11e, 0x315, 0xa5
    };
    if (memcmp(states, expected, sizeof(expected)) ||
        memcmp(base + 0xeb51c3, "video/house_of_ruin.ogv", sizeof("video/house_of_ruin.ogv")) ||
        memcmp(base + 0x94eda0, "\x49\x2e\x00\xd0\x29\xa9\x2e\x91", 8)) return -2;
    long bytes = sysconf(_SC_PAGESIZE);
    if (bytes <= 0) return -3;
    uintptr_t start = (uintptr_t)&states[2];
    void *page = (void *)(start - start % (uintptr_t)bytes);
    if ((uintptr_t)&states[4] - (uintptr_t)page > (uintptr_t)bytes) return -3;
    /* nx_load has already copied the module to private memory and marked
     * this data segment read-only. No executable pages or files are edited. */
    if (mprotect(page, (size_t)bytes, PROT_READ | PROT_WRITE)) return -4;
    states[2] = states[4];
    states[3] = states[4];
    if (mprotect(page, (size_t)bytes, PROT_READ)) return -5;
    return 1;
}

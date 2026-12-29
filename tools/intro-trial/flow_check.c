#include <assert.h>
#include <stdio.h>
#include "../../game-patch/native/intro_flow.h"

int main(void) {
    const size_t length = INTRO_TABLE + INTRO_STATES * sizeof(uint16_t);
    unsigned char *image = mmap(NULL, length, PROT_READ | PROT_WRITE,
                                 MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(image != MAP_FAILED);
    assert(fread(image, 1, length, stdin) == length);
    uint16_t *table = (uint16_t *)(image + INTRO_TABLE);
    uint16_t original[INTRO_STATES];
    memcpy(original, table, sizeof(original));
    assert(intro_route(NULL, 0, 1) < 0);
    assert(intro_route(image, length - 1, 1) < 0);
    table[9] ^= 1;
    assert(intro_route(image, length, 1) < 0);
    table[9] ^= 1;
    image[0xeb51c3] ^= 1;
    assert(intro_route(image, length, 1) < 0);
    image[0xeb51c3] ^= 1;
    assert(mprotect(image, length, PROT_READ) == 0);
    assert(intro_route(image, length, 0) == 0);
    assert(!memcmp(original, table, sizeof(original)));
    assert(intro_route(image, length, 1) == 1);
    for (int state = 0; state < INTRO_STATES; ++state) {
        int next = state == 2 || state == 3 ? 4 : state;
        assert(table[state] == original[next]);
    }
    assert(intro_route(image, length, 1) < 0);
    assert(munmap(image, length) == 0);
    puts("Intro routing OK: normal, unsupported, both splash exits, later states.");
    return 0;
}

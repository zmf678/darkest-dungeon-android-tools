#include "../../game-patch/native/video_planes.h"

/* Return the failing line so this also works as a freestanding host test. */
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
int main(void) {
    const unsigned tex = 0xde1, byte = 0x1401;
    const int red = 0x1903, rg = 0x8227, r8 = 0x8229, rg8 = 0x822b;
    int y = movie_plane_value(VIDEO_Y_RETURN, tex, 0, r8, 0, red, byte, NULL);
    int uv = movie_plane_value(VIDEO_UV_RETURN, tex, 0, rg8, 0, rg, byte, NULL);
    CHECK(y == 16 && uv == 128);
    CHECK(movie_plane_bytes(y, 1920, 1080, 4, 0, 0, 0, 0) == 2073600);
    CHECK(movie_plane_bytes(uv, 960, 540, 4, 0, 0, 0, 0) == 1036800);
    CHECK(movie_plane_bytes(uv, 641, 360, 8, 0, 0, 0, 0) == 1288 * 360);
    CHECK(movie_plane_bytes(y, 1280, 720, 1, 0, 0, 0, 0) == 921600);
    CHECK(movie_plane_value(VIDEO_Y_RETURN, tex, 0, r8, 0, red, byte, &y) == 0);
    CHECK(movie_plane_value(VIDEO_UV_RETURN, tex, 0, rg8, 0, rg, byte, &uv) == 0);
    CHECK(movie_plane_value(VIDEO_Y_RETURN + 4, tex, 0, r8, 0, red, byte, NULL) == 0);
    CHECK(movie_plane_value(VIDEO_Y_RETURN, tex, 0, rg8, 0, rg, byte, NULL) == 0);
    CHECK(movie_plane_value(VIDEO_UV_RETURN, tex, 0, r8, 0, red, byte, NULL) == 0);
    CHECK(movie_plane_value(VIDEO_UV_RETURN, tex, 1, rg8, 0, rg, byte, NULL) == 0);
    CHECK(movie_plane_value(VIDEO_UV_RETURN, tex, 0, rg8, 0, rg, 0x1403, NULL) == 0);
    CHECK(!movie_plane_bytes(uv, 960, 540, 4, 1, 0, 0, 0));
    CHECK(!movie_plane_bytes(uv, 960, 540, 4, 0, 1024, 0, 0));
    CHECK(!movie_plane_bytes(uv, 960, 540, 4, 0, 0, 1, 0));
    CHECK(!movie_plane_bytes(uv, 960, 540, 4, 0, 0, 0, 1));
    CHECK(!movie_plane_bytes(uv, 960, 540, 0, 0, 0, 0, 0));
    CHECK(!movie_plane_bytes(y, 0, 1080, 4, 0, 0, 0, 0));
    CHECK(!movie_plane_bytes(y, 1920, -1, 4, 0, 0, 0, 0));
    CHECK(!movie_plane_bytes(y, 0x7fffffff, 1080, 4, 0, 0, 0, 0));
    return 0;
}

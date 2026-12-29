"""Exercise the native route on the exact private data layout used by nx_load."""
import hashlib
import struct
import subprocess
import sys
import zipfile


with zipfile.ZipFile("switch-runtime/switch-diff-layer.zip") as archive:
    nso = archive.read("assets/nx/exefs/main")
assert nso[:4] == b"NSO0" and not (nso[12] & 7)
image = bytearray()
for segment in range(3):
    offset, start, size = struct.unpack_from("<III", nso, 16 + segment * 16)
    assert len(image) <= start and offset + size <= len(nso)
    image.extend(bytes(start - len(image)))
    image.extend(nso[offset:offset + size])

with zipfile.ZipFile("switch-runtime/wicked-runtime-shell.apk") as archive:
    bridge = archive.read("lib/arm64-v8a/libddnx.so")
assert hashlib.sha256(bridge).hexdigest() == "81534ed3d3cdfac049596b75c93cd1939b51767f595541ac3c24f1c14667d8c0"
assert image[0xf18baa:0xf18baa+24] == struct.pack(
    "<12H", *((address - 0x94edbc) // 4 for address in (
        0x94edbc, 0x94f69c, 0x94f318, 0x94f424, 0x94f074, 0x94f800,
        0x94f93c, 0x94f510, 0x94faa8, 0x94f234, 0x94fa10, 0x94f050)))
print("Checked the pinned runtime and the 12 front-end destinations.")
# The guest resolves glTexImage2D via eglGetProcAddress. Check that both
# return addresses still follow a NULL allocation of the expected format.
for ret, internal, fmt, clear in ((0x8c8a14, 0x8229, 0x1903, 0x8c89ec),
                                  (0x8c8adc, 0x822b, 0x8227, 0x8c8ad0)):
    block = struct.unpack_from("<12I", image, ret - 48)
    assert block[-1] == 0xd63f0100  # blr x8
    assert 0x52800002 | (internal << 5) in block
    assert 0x52800006 | (fmt << 5) in block
    assert struct.unpack_from("<I", image, clear)[0] == 0xf90003ff  # str xzr, [sp]
assert image[0xe9d482:].startswith(b"glTexImage2D\0")
print("Checked the two empty NV12 allocation sites.")
if len(sys.argv) > 1:
    subprocess.run([sys.argv[1]], input=image, check=True)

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
if len(sys.argv) > 1:
    subprocess.run([sys.argv[1]], input=image, check=True)

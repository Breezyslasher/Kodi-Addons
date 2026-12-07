#!/usr/bin/python3
import os
import sys
import fcntl
import struct
from PIL import Image
import numpy as np

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
FB_VAR_SCREENINFO_FORMAT = "6I2I3I3I3I3III2II10II4I"
FB_FIX_SCREENINFO_FORMAT = "16sL4I3HIL2I3H2x"  # native alignment and padding, like the C struct (80 bytes)


def read_screeninfo(path):
    fbdev = os.open(path, os.O_RDONLY)
    try:
        var = bytearray(struct.calcsize(FB_VAR_SCREENINFO_FORMAT))
        fcntl.ioctl(fbdev, FBIOGET_VSCREENINFO, var)
        fix = bytearray(struct.calcsize(FB_FIX_SCREENINFO_FORMAT))
        fcntl.ioctl(fbdev, FBIOGET_FSCREENINFO, fix)
    finally:
        os.close(fbdev)
    v = struct.unpack(FB_VAR_SCREENINFO_FORMAT, var)
    info = dict(xres=v[0], yres=v[1], bits_per_pixel=v[6],
                red=(v[8], v[9]), green=(v[11], v[12]), blue=(v[14], v[15]), transp=(v[17], v[18]))
    info['line_length'] = struct.unpack(FB_FIX_SCREENINFO_FORMAT, fix)[9]
    return info


def to_framebuffer(im, info):
    """Pack an RGB image (xres x yres) into the framebuffer's pixel format.

    Works for 16 bpp (RGB565) and 24/32 bpp (XRGB8888 and the like): each
    channel is cut to its length and shifted to its offset, as the driver
    reports them. Rows are padded to the driver's line length.
    """
    bpp = info['bits_per_pixel']
    if bpp not in (16, 24, 32):
        raise ValueError(f'Unsupported framebuffer depth: {bpp} bpp')
    pixels = np.array(im.convert('RGB')).astype(np.uint32)
    value = np.zeros(pixels.shape[:2], dtype=np.uint32)
    for channel, (offset, length) in enumerate((info['red'], info['green'], info['blue'])):
        value |= (pixels[:, :, channel] >> (8 - length)) << offset
    offset, length = info['transp']
    if length:
        value |= np.uint32((1 << length) - 1) << offset  # opaque
    bytes_per_pixel = bpp // 8
    # Little-endian bytes of each pixel, lowest byte first, as the CPU stores them
    raw = value.astype('<u4').view(np.uint8).reshape(value.shape + (4,))[:, :, :bytes_per_pixel]
    rows = raw.reshape(value.shape[0], -1)
    stride = max(info['line_length'], rows.shape[1])
    out = np.zeros((rows.shape[0], stride), dtype=np.uint8)
    out[:, :rows.shape[1]] = rows
    return out.tobytes()


def main():
    if len(sys.argv) != 3:
        print("Usage: png2fb.py fbdev infile", file=sys.stderr)
        return 1

    print(f"Reading {sys.argv[1]}...")
    info = read_screeninfo(sys.argv[1])
    xres, yres = info['xres'], info['yres']
    print(f"Resolution: {xres}x{yres}, {info['bits_per_pixel']} bpp, line length {info['line_length']}")
    print(f"rgba (offset/length): {info['red']} {info['green']} {info['blue']} {info['transp']}")

    if sys.argv[2] == '-':
        print("Reading stdin...")
        im = Image.open(sys.stdin.buffer)
    else:
        print(f"Reading {sys.argv[2]}")
        im = Image.open(sys.argv[2])

    im.thumbnail((xres, yres))  # Ensure picture fits within framebuffer size
    im2 = Image.new("RGB", (xres, yres), (0, 0, 0))
    im2.paste(im, ((xres - im.width) // 2, (yres - im.height) // 2))

    data = to_framebuffer(im2, info)
    print(f"Writing to {sys.argv[1]}...")
    with open(sys.argv[1], 'wb') as fb:
        fb.write(data)
    return 0


if __name__ == '__main__':
    sys.exit(main())

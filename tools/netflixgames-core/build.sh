#!/bin/sh
# Builds the helper and the game core of plugin.program.netflixgames for x86_64 and arm64.
# Needs Go, make, nasm and Python with the "ziglang" package (its C compiler builds for both, for old systems too).
# FFmpeg (LGPL 2.1 or later, only the H.264 and Opus decoders) is linked into the core.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$HERE/../../plugin.program.netflixgames
WORK=${WORK:-$HERE/build}
FFMPEG=n7.1.1
mkdir -p "$WORK/bin"
cd "$WORK"
[ -d FFmpeg-$FFMPEG ] || curl -fsSL "https://codeload.github.com/FFmpeg/FFmpeg/tar.gz/refs/tags/$FFMPEG" | tar xz
for tool in ar ranlib; do printf '#!/bin/sh\nexec python3 -m ziglang %s "$@"\n' $tool > bin/zig-$tool; done
for pair in x64:x86_64 arm64:aarch64; do
  name=${pair%%:*} arch=${pair##*:}
  printf '#!/bin/sh\nexec python3 -m ziglang cc -target %s-linux-gnu.2.28 "$@"\n' $arch > bin/zcc-$name
  chmod +x bin/*
  if [ ! -f out-$name/lib/libavcodec.a ]; then
    mkdir -p ff-$name
    (cd ff-$name && ../FFmpeg-$FFMPEG/configure --prefix="$WORK/out-$name" --cc="$WORK/bin/zcc-$name" \
      --ar="$WORK/bin/zig-ar" --ranlib="$WORK/bin/zig-ranlib" --enable-cross-compile --target-os=linux --arch=$arch \
      --disable-everything --disable-programs --disable-doc --disable-avformat --disable-avdevice --disable-avfilter \
      --disable-network --disable-autodetect --enable-decoder=h264,opus --enable-parser=h264 --enable-swscale \
      --enable-swresample --enable-static --disable-shared --enable-pic --disable-debug
    # The C library of zig announces sysctl without its header
    sed -i 's/#define HAVE_\(SYSCTL[A-Z_]*\|SYS_SYSCTL_H\) 1/#define HAVE_\1 0/' config.h
    make -j"$(nproc)" install)
  fi
  mkdir -p "$OUT/resources/$name"
  bin/zcc-$name -O2 -Wall -Wextra -fPIC -shared -Iout-$name/include "$HERE/core/core.c" \
    -o "$OUT/resources/$name/netflixgames_libretro.so" -Wl,--version-script="$HERE/core/exports.map" -Wl,-Bsymbolic \
    -Lout-$name/lib -lavcodec -lswscale -lswresample -lavutil -lm -lpthread -ldl -Wl,-z,defs -s
  (cd "$HERE/helper" && CGO_ENABLED=0 GOOS=linux GOARCH=$([ $name = x64 ] && echo amd64 || echo arm64) \
    go build -trimpath -ldflags='-s -w' -o "$OUT/resources/$name/nfhelper" .)
done
# The core Kodi loads, the add-on puts the one of the machine here
cp "$OUT/resources/x64/netflixgames_libretro.so" "$OUT/netflixgames_libretro.so"

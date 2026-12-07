#!/usr/bin/env bash
# Native Windows x64 build. Run inside MSYS2 UCRT64, not MSYS or WSL.
set -Eeuo pipefail
export LC_ALL=C

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $# == 1 && -n $1 ]] || fail "Usage: bash $0 OUTPUT_DIRECTORY"
[[ ${MSYSTEM:-} == UCRT64 ]] || fail 'Run in an MSYS2 UCRT64 shell.'
# Never pick MSYS gcc or a different MinGW toolchain from inherited PATH.
export PATH="/ucrt64/bin:/usr/bin:/bin"
for tool in gcc g++ ar ranlib strip objdump make nasm pkgconf diff tar curl xz bzip2 gzip sha256sum awk sed tee mktemp cygpath; do
    command -v "$tool" >/dev/null || fail "Missing tool: $tool (see README.md)"
done
[[ $(gcc -dumpmachine) == x86_64-w64-mingw32 ]] || fail 'Expected native MinGW x64 GCC.'
[[ $(command -v gcc) == /ucrt64/bin/gcc ]] || fail 'Expected /ucrt64/bin/gcc.'
jobs=${JOBS:-${NUMBER_OF_PROCESSORS:-4}}
[[ $jobs =~ ^[1-9][0-9]*$ ]] || fail 'JOBS must be a positive integer.'
recipe=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/$(basename -- "${BASH_SOURCE[0]}")
output=$(cygpath -au -- "$1")
mkdir -p -- "$output"
# A failed build is deliberately kept for diagnosis; use a fresh output on retry.
[[ -z $(ls -A -- "$output") ]] || fail 'Output directory must be empty; existing files are preserved.'
mkdir -p "$output/bin" "$output/licenses" "$output/licenses/sources" "$output/licenses/recipe"
cp -- "$recipe" "$output/licenses/recipe/build_windows_media.sh"
cp -- "$(dirname -- "$recipe")/README.md" "$output/licenses/recipe/README.md"
exec > >(tee "$output/build.log") 2>&1
# Keep configure/compiler paths short and free of spaces, even if OUTPUT has spaces.
work=$(mktemp -d /tmp/feiyu-media.XXXXXXXX)
trap 'rc=$?; if (( rc != 0 )); then printf "Build failed (%s); output: %s; work retained: %s\n" "$rc" "$output" "$work" >&2; fi' EXIT
prefix="$work/installed"
mkdir -p "$prefix"
# Prevent host include/library overrides and packages from leaking into this build.
unset CFLAGS CXXFLAGS CPPFLAGS LDFLAGS LIBRARY_PATH CPATH C_INCLUDE_PATH CPLUS_INCLUDE_PATH PKG_CONFIG_SYSROOT_DIR
export CC=gcc CXX=g++ AR=ar RANLIB=ranlib STRIP=strip
export PKG_CONFIG=pkgconf PKG_CONFIG_PATH= PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig"
{
    printf 'MSYSTEM=%s\nJOBS=%s\n' "$MSYSTEM" "$jobs"
    gcc --version
    ld --version
    make --version
    nasm -v
    pkgconf --version
    pacman -Q
} > "$output/licenses/recipe/toolchain.txt"

# Locked identically to packaging/macos/media-sources.json. Keep archive names.
cat > "$output/licenses/recipe/media-sources.tsv" <<'SOURCES'
ffmpeg-7.1.1.tar.xz	733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1	https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz
x264-current.tar.bz2	6eeb82934e69fd51e043bd8c5b0d152839638d1ce7aa4eea65a3fedcf83ff224	https://code.videolan.org/videolan/x264/-/archive/b35605ace3ddf7c1a5d67a2eb553f034aef41d55/x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55.tar.bz2
lame-3.100.tar.gz	ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e	https://downloads.sourceforge.net/project/lame/lame/3.100/lame-3.100.tar.gz
SOURCES
while IFS=$'\t' read -r archive hash url; do
    printf 'Downloading %s\n' "$archive"
    curl --fail --location --http1.1 --proto '=https' --proto-redir '=https' \
        --retry 3 --retry-all-errors --retry-max-time 300 --connect-timeout 30 --max-time 900 \
        --output "$output/licenses/sources/$archive.part" "$url"
    printf '%s  %s\n' "$hash" "$output/licenses/sources/$archive.part" | sha256sum --check --strict -
    mv -- "$output/licenses/sources/$archive.part" "$output/licenses/sources/$archive"
    tar -xf "$output/licenses/sources/$archive" -C "$work"
done < "$output/licenses/recipe/media-sources.tsv"

# Trace every configure/build command into the distributed build log.
set -x
(
    cd "$work/x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55"
    ./configure --prefix="$prefix" --host=x86_64-w64-mingw32 \
        --enable-static --disable-cli --disable-opencl \
        --extra-cflags='-O2' --extra-ldflags='-static -static-libgcc'
    make -j"$jobs"
    make install
)
(
    cd "$work/lame-3.100"
    # Legacy configure probes need pre-C23 semantics with modern GCC.
    # Keep implicit declaration diagnostics visible, scoped only to LAME.
    ./configure --prefix="$prefix" --host=x86_64-w64-mingw32 \
        --enable-static --disable-shared --disable-frontend --disable-decoder \
        --disable-asm CFLAGS='-O2 -std=gnu17 -Wno-error=implicit-function-declaration' \
        LDFLAGS='-static -static-libgcc'
    make -j"$jobs"
    make install
)
(
    cd "$work/ffmpeg-7.1.1"
    ./configure --prefix="$prefix" --target-os=mingw32 --arch=x86_64 \
        --cc=gcc --cxx=g++ --ar=ar --ranlib=ranlib --strip=strip \
        --enable-static --disable-shared --disable-autodetect --disable-network \
        --disable-doc --disable-debug --disable-ffplay \
        --enable-gpl --enable-libx264 --enable-libmp3lame \
        --pkg-config=pkgconf --pkg-config-flags=--static \
        --extra-cflags="-O2 -I$prefix/include" \
        --extra-ldflags="-L$prefix/lib -static -static-libgcc -static-libstdc++"
    make -j"$jobs"
    make install
)
set +x

cp "$prefix/bin/ffmpeg.exe" "$prefix/bin/ffprobe.exe" "$output/bin/"
for name in COPYING.GPLv2 COPYING.GPLv3 COPYING.LGPLv2.1 COPYING.LGPLv3 LICENSE.md; do
    cp "$work/ffmpeg-7.1.1/$name" "$output/licenses/FFmpeg-$name"
done
cp "$work/x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55/COPYING" "$output/licenses/x264-COPYING"
cp "$work/lame-3.100/COPYING" "$output/licenses/LAME-COPYING"
cp "$work/ffmpeg-7.1.1/ffbuild/config.log" "$output/licenses/recipe/ffmpeg-config.log"
cp "$work/ffmpeg-7.1.1/ffbuild/config.mak" "$output/licenses/recipe/ffmpeg-config.mak"
cp "$work/lame-3.100/config.log" "$output/licenses/recipe/lame-config.log"
cp "$work/x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55/config.mak" "$output/licenses/recipe/x264-config.mak"

# Only Windows system DLLs are allowed. Fail closed on additional DLL imports;
# never copy MSYS, libgcc, libstdc++, libwinpthread or other runtime DLLs along.
for exe in ffmpeg ffprobe; do
    objdump -p "$output/bin/$exe.exe" > "$output/licenses/recipe/$exe-pe.txt"
    awk '/DLL Name:/ {sub(/\r$/, "", $3); print tolower($3)}' "$output/licenses/recipe/$exe-pe.txt" > "$output/licenses/recipe/$exe-imports.txt"
    [[ -s $output/licenses/recipe/$exe-imports.txt ]] || fail "No PE imports found for $exe"
    while IFS= read -r dll; do
        case "$dll" in
            kernel32.dll|ntdll.dll|ucrtbase.dll|msvcrt.dll|advapi32.dll|bcrypt.dll|crypt32.dll|ole32.dll|oleaut32.dll|shell32.dll|user32.dll|gdi32.dll|secur32.dll|ws2_32.dll|winmm.dll|psapi.dll|version.dll|shlwapi.dll|vfw32.dll|avicap32.dll|strmiids.dll|api-ms-win-*.dll) ;;
            *) fail "Unexpected non-system DLL import in $exe: $dll" ;;
        esac
    done < "$output/licenses/recipe/$exe-imports.txt"
done

# Execute without UCRT64/MSYS DLL directories in PATH. Test both linked codecs.
windows_system=$(cygpath -au "${SYSTEMROOT:-C:\\Windows}/System32")
(
    export PATH="$windows_system"
    "$output/bin/ffmpeg.exe" -version
    "$output/bin/ffprobe.exe" -version
    "$output/bin/ffmpeg.exe" -nostdin -hide_banner -v error \
        -f lavfi -i 'color=c=black:s=64x64:r=10:d=1' \
        -f lavfi -i 'sine=frequency=440:duration=1' \
        -c:v libx264 -pix_fmt yuv420p -c:a libmp3lame -shortest "$work/smoke.mkv"
    "$output/bin/ffprobe.exe" -v error -show_entries stream=codec_name \
        -of default=noprint_wrappers=1 "$work/smoke.mkv"
) > "$output/licenses/recipe/smoke.txt" 2>&1
# Retain the smoke evidence and require both streams, not just successful exit.
sed -i 's/\r$//' "$output/licenses/recipe/smoke.txt"
grep -qx 'codec_name=h264' "$output/licenses/recipe/smoke.txt" || fail 'H.264 smoke stream missing'
grep -qx 'codec_name=mp3' "$output/licenses/recipe/smoke.txt" || fail 'MP3 smoke stream missing'
(
    cd "$output"
    sha256sum bin/*.exe licenses/sources/* > SHA256SUMS
)
rm -rf -- "$work"
printf 'Build and local smoke passed: %s\n' "$output"

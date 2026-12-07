# Windows x64 媒体工具构建

接口（在 **MSYS2 UCRT64** shell 内运行）：

```bash
bash packaging/source-runtime/build_windows_media.sh /c/feiyu-media
# 可选并行度；默认 NUMBER_OF_PROCESSORS，没有则为 4
JOBS=4 bash packaging/source-runtime/build_windows_media.sh /c/feiyu-media
```

唯一位置参数是输出目录，可用 MSYS 路径或带引号的 Windows 绝对路径，支持空格。目录必须为空或不存在；已有产物不会覆盖。成功返回 0，任何下载、校验、构建、DLL 检查或冒烟失败返回非零。失败保留输出日志和打印的临时工作目录；修复后使用新的空输出目录重跑。脚本不安装系统软件、不要求 Python、不修改运行时发布清单。

## 环境与包

使用原生 Windows x64 的 MSYS2 **UCRT64** 环境，不支持 MSYS 编译器、MINGW64、WSL 或跨平台构建。先由主任务安装/更新 MSYS2，再准备以下包：

```bash
pacman -S --needed --noconfirm \
  mingw-w64-ucrt-x86_64-gcc \
  mingw-w64-ucrt-x86_64-nasm \
  mingw-w64-ucrt-x86_64-pkgconf \
  make diffutils tar curl xz patch
```

基础 MSYS2 环境还需提供 bzip2、gzip、coreutils、grep、sed、gawk（脚本会检查工具；缺少时安装对应包）。其中 gcc 包提供 g++ 并依赖 binutils（ar、ranlib、strip、objdump、ld）；bash、pacman、cygpath 随基础 MSYS2 环境提供。`make` 使用 MSYS 包，编译器、nasm 和 pkgconf 使用 UCRT64 包。GitHub Actions 应使用 `msys2 {0}` shell，并将 `msystem` 设置为 `UCRT64`；主工作流负责权限、依赖安装和调用，不要直接在 PowerShell 中执行 shell 配方。

## 固定输入与构建策略

下载 URL 与 SHA-256 固定自 `packaging/macos/media-sources.json`：FFmpeg **7.1.1**、x264 提交 **b35605ace3ddf7c1a5d67a2eb553f034aef41d55**、LAME **3.100**。脚本内保存相同锁定记录，输出 `licenses/recipe/media-sources.tsv`；以后更新时必须同步核对原清单。每份完整归档下载后先校验 SHA-256，再解包；HTTPS 重定向仅允许 HTTPS，失败不跳过校验。

原生 MinGW GCC 编译 x264 和 LAME 静态库；FFmpeg 禁用 autodetect、network、doc、debug、ffplay 和共享库，启用 GPL、libx264、libmp3lame。仅从本次构建前缀读取 pkg-config 元数据，静态链接外部库与 GCC 运行库，保留 Windows 系统 DLL 依赖。未启用 nonfree，也不自动引入系统上碰巧存在的额外编解码库。临时编译路径不含空格，输出路径可含空格。

完成后检查两个 PE 文件的直接 DLL 导入，任何不在 Windows 系统 DLL 白名单内的依赖都会失败（包括 MSYS、libwinpthread、libgcc、libstdc++ DLL）。随后移除 PATH 中的 MSYS/UCRT64 工具目录，实际运行两个程序，用本地合成素材编码 H.264 + MP3，并用 ffprobe 确认两条流。该检查不替代主任务在干净 Windows 机器上的重定位验证。

LAME 3.100 单独使用 `CFLAGS="-O2 -std=gnu17 -Wno-error=implicit-function-declaration"`，为旧 configure 探测保留 GNU17 语义，并将隐式函数声明诊断保留为警告。此兼容设置不应用到 x264 或 FFmpeg；实际兼容性仍以 Windows CI 构建及编码冒烟结果为准。构建缓存应包含脚本哈希，本次配方变更需要重新构建。

## 输出接口与再分发

```text
OUTPUT/
  bin/ffmpeg.exe
  bin/ffprobe.exe
  licenses/                 # FFmpeg 许可文本、x264 COPYING、LAME COPYING
    sources/                # 三份完整、未修改、哈希已校验的源码归档
      ffmpeg-7.1.1.tar.xz
      x264-current.tar.bz2
      lame-3.100.tar.gz
    recipe/
      build_windows_media.sh  # 本次完整配方
      README.md
      media-sources.tsv       # 固定来源和哈希
      toolchain.txt           # 工具和 MSYS2 包版本
      *config*                # 配置证据
      *-pe.txt                # PE 检查原始输出
      *-imports.txt
      smoke.txt               # 实际编码、探测记录
  SHA256SUMS                # 两个程序及三份源码归档的哈希
  build.log
```

主任务的 Windows 输入准备器从 `bin/` 获取两个工具；分发时递归携带整个 `licenses/`（含 `sources/` 和 `recipe/`），不能只带二进制或用源码链接代替三份归档。启用 x264 使组合 FFmpeg 构建适用 GPL；保留许可证、完整对应源码和构建方法。本脚本未修改上游源码，完整原始归档与配方共同记录对应源码输入；未来如加补丁，须一并分发补丁与应用步骤。工具链版本有记录，但包安装未锁定，因此不宣称不同时间构建得到逐字节一致结果。

构建和 Windows 原生验收由主任务执行；仅通过 shell 语法检查不代表产物已经构建或已发布。

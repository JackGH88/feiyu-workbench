# 个人口播视频HUD 安装与迁移说明

“个人口播视频HUD”是此 Skill 的用户可见名称；技术目录名和调用名仍为 `personal-video-director` / `$personal-video-director`，以保证已存在的项目、引用和迁移路径保持兼容。

这是一套用于中文口播型 AI、产品与技术讲解视频的 Codex Skill。它提供逐词时间码分镜、语义 HUD、个人深色科技风格、HyperFrames 预览与审核规范；不包含源视频、项目工程、对齐模型、模型权重或任何账号凭证。

当前个人 HUD 档案为 `jack-dark-tech-hud v1.1`。复制时必须完整保留 `SKILL.md`、`assets/`、`references/` 与 `agents/`。

## 1. 复制到新电脑

先安装并登录支持本地 Skills 的 Codex 桌面端或 CLI，然后将整个目录复制到目标电脑的 `$CODEX_HOME/skills/`。未设置 `CODEX_HOME` 时，通常使用 `~/.codex/skills/`。

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
cp -R /path/to/personal-video-director "${CODEX_HOME:-$HOME/.codex}/skills/"
```

目标目录应是：

```text
${CODEX_HOME:-~/.codex}/skills/personal-video-director/
├── SKILL.md
├── README.md
├── agents/
├── assets/
└── references/
```

重启 Codex 或刷新 Skills 列表后，使用 `$personal-video-director` 调用。不要只复制 `SKILL.md`；那会丢失模板、个人风格档案、token 和验收规范。

## 2. 基础运行环境

HyperFrames 预览、检查与最终渲染需要以下本地环境：

| 组件 | 用途 | 要求 |
|---|---|---|
| Codex | 加载和执行 Skill | 支持本地 Skills 的桌面端或 CLI |
| Node.js | 运行 HyperFrames CLI | 22 或更高版本 |
| FFmpeg / ffprobe | 媒体探测、代理与渲染 | 两个命令都必须可用 |
| 浏览器运行时 | HyperFrames 检查与 Studio 预览 | 首次使用由 HyperFrames / npx 按提示准备 |
| Python + uv | 仅本地 ForcedAligner 逐词对齐需要 | 推荐 Python 3.11 或 3.12，以及最新 uv |

macOS 使用 Homebrew 时，可安装基础依赖：

```bash
brew install node@22 ffmpeg uv
```

确认 Node 22 已在 `PATH` 中。若系统中并存多个 Node 版本，请将 Homebrew 的 `node@22` bin 目录加入 shell `PATH`，或使用官方 Node 22 安装包；不要依赖缺失的 `nvm`。

安装后运行：

```bash
node --version
npm --version
ffmpeg -version
ffprobe -version
uv --version
```

其中 `node --version` 必须显示 `v22` 或更高。Windows 建议在 WSL2 内配置同一套 Node、FFmpeg 与 Python 环境；Linux 使用发行版包管理器安装 Node 22、FFmpeg 和 uv 后执行相同验证。

## 3. 本地逐词对齐（按需）

本 Skill 强制要求每个新源视频或音频先取得逐词时间码，但**不绑定某一个 ForcedAligner 实现**。选择 Doubao/云端 ASR、WhisperX、Qwen/MLX ForcedAligner 或其他能够产出词级起止时间的实现均可；项目必须保留原始结果为：

```text
analysis/forcedaligner/word-timestamps.json
```

若采用本地模型：

1. 使用 Python 3.11 或 3.12 创建独立虚拟环境，例如 `uv venv`。
2. 按所选对齐器的官方安装说明安装其依赖与模型；不要把某一个项目的 `venv`、模型缓存或绝对路径复制进 Skill。
3. 保证 `ffmpeg` 可从该环境调用，并预留至少约 20 GB 磁盘空间用于依赖、模型缓存与临时媒体。
4. 用一段真实中文音频跑通一次，确认输出具有 `text`、`start`、`end` 与词序信息后，再进入分镜。

源视频、源音频、原始对齐 JSON 和复核说明都属于**项目资产**，不属于 Skill。换源、改口播或改音频后必须重新对齐；SRT 只能用于文本审阅，不可取代词级时间码。

## 4. 新项目的 HyperFrames 验证

每个视频项目独立固定 HyperFrames 版本。遵循项目 `package.json` 中的脚本；不要因为复制了 Skill 就修改旧项目的版本。以当前项目为例，常用命令形态为：

```bash
cd /path/to/video-project/edit/preview-hyperframes
npx --yes hyperframes@latest upgrade --project . --check
npm run check -- --snapshots
npx --yes hyperframes@0.8.29 preview --background --port 3007
curl -I http://localhost:3007/
```

只在用户明确说“渲染成视频”或“导出视频”后才运行最终渲染。预览通过不等于获得 MP4 导出授权。

完成预览时应提供 Studio 项目地址，而不是 `index.html` 文件路径：

```text
http://localhost:3007/#project/<project-name>
```

## 5. 迁移后的验收清单

```bash
test -f "${CODEX_HOME:-$HOME/.codex}/skills/personal-video-director/SKILL.md"
test -f "${CODEX_HOME:-$HOME/.codex}/skills/personal-video-director/references/personal-hud-tokens.json"
```

若 Codex 安装中带有内置 `skill-creator`，再运行其同目录的 `scripts/quick_validate.py` 对该 Skill 目录校验；不同 Codex 版本的内置路径可能不同，因此不要复制其他电脑的绝对路径。

然后用一个已有或测试项目确认：

- `npm run check -- --snapshots` 无错误，且手动查看关键帧；
- `preview --status` 显示后台预览在运行；
- `curl -I` 对实际端口返回 `200`；
- Studio 中能看到完整时间线，而不是 `00:00/00:00` 的空项目；
- 完整 1920×1080 画幅下，标题、节点、步骤号、状态和图标标签都可读。

## 6. 常见问题

### 预览链接打不开

后台预览进程可能被系统回收。进入项目目录后重新启动，并以实际输出端口验证：

```bash
npx hyperframes preview --status
npx hyperframes preview --background --port 3007
curl -I http://localhost:3007/
```

`localhost` 只对启动预览的这台电脑有效；其他设备不能直接使用该地址。

### `ffmpeg` 或 `ffprobe` 找不到

重新安装 FFmpeg，并打开一个新的终端验证 `ffmpeg -version` 与 `ffprobe -version`。不要只验证编辑器内的环境变量。

### 本地对齐失败或模型无法安装

先确认实际使用的对齐器、Python 版本、磁盘余量和模型缓存路径。不要因为某个对齐器的安装失败，就假设另一个已安装的 ASR 包具备词级 ForcedAligner 能力。

### 检查通过但画面仍不对

`check` 不能代替目视审看。必须查看场景首帧、每个语义锚点前后帧、场景切点前后帧和最终停留帧；尤其关注提前泄露、连线悬空/交叉、小字号、PiP 残留和渐变掉帧。

## 7. 更新 Skill

迁移后若修改个人风格规则、`personal-hud-profile.md` 或 token，请同时更新 `references/feedback-log.md` 记录原因与确认来源，并运行 Skill 校验。单个项目的坐标、素材绝对路径和临时修复不要升级为全局个人风格。

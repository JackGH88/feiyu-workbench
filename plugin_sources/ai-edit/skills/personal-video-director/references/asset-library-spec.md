# 资产库与项目素材规范

## 两层资产结构

Skill 自带资产位于本 Skill 的 `assets/` 目录，用于复制或改造；项目资产位于每支视频项目根目录的 `assets/` 下，用于实际预览与渲染。不要直接在项目中引用另一台机器上的 Skill 绝对路径。

```text
视频项目/
└── assets/
    ├── source/                 # 原始人物出镜、原始采访或主视频
    ├── audio/                  # 口播、配乐、音效
    ├── materials/              # 按分镜交付的截图、录屏、产品演示
    │   └── S02_流程引入/
    │       ├── S02_gateway-deploy_REC_take01.mov
    │       └── S02_provider-console_IMG_v01.png
    ├── hud/                    # 从 Skill 复制并项目化的 HUD 样式或 SVG
    │   └── style-packs/         # 本项目采用的风格包令牌
    ├── templates/              # 从 Skill 复制并项目化的页面模板
    ├── fonts/                  # 用户提供或确认可用的字体文件
    └── brand/                  # Logo、色板、图标等品牌资产
```

## 文件命名

使用可跨平台读取的英文数字文件名；中文仅用于场景文件夹名，便于人工识别。统一格式：

```text
S{两位场景号}_{内容短名}_{类型}_{版本或镜次}.{扩展名}
```

- 场景号：`S01`、`S02`，必须与分镜表一致。
- 内容短名：简短英文，如 `gateway-deploy`、`provider-console`、`talking-head`。
- 类型：`SRC` 原始视频、`REC` 录屏、`IMG` 截图、`DEMO` 产品演示、`VO` 口播音频、`SFX` 音效。
- 版本或镜次：静态图使用 `v01`、`v02`；录屏或人物素材使用 `take01`、`take02`。

示例：

```text
assets/source/S00_talking-head_SRC_take01.mp4
assets/audio/S00_narration_VO_v01.wav
assets/materials/S02_流程引入/S02_gateway-deploy_REC_take01.mov
assets/materials/S03_配置接入/S03_provider-console_IMG_v01.png
```

保留用户原始文件；复制进项目后再按此规则重命名。不要用“最终版”“新建”“截图 1”或日期作为唯一识别信息。

类型已经写入文件名，因此一个场景文件夹内直接存放截图、录屏和演示素材即可；不要再额外创建 `recordings`、`screenshots`、`demos` 等中间文件夹。

## Skill 资产库

- `assets/hud/hud-base.css`：单层渐变、无卡片边框的 HUD 基础样式。
- `assets/templates/talking-head-hud.html`：人物全屏 + 左侧 HUD 的可复用结构。
- `assets/style-packs/`：可切换的视觉令牌；复制一个主风格包到项目后，再按品牌色调整。
- 已提供 `dark-tech`、`clean-product`、`warm-human`、`demo-focus`、`code-lab`、`architecture-map`、`proof-report` 七套基础风格包。
- `assets/manifests/style-manifest.json`：项目级风格清单模板，记录主风格与接入的 HyperFrames 原件。
- 字体不随 Skill 自动复制或下载。仅在用户提供字体文件，或明确确认授权与使用范围后，复制到项目 `assets/fonts/` 并在项目中注册。

复制模板后，按项目分辨率、品牌色、人物安全区域和分镜需求调整；资产库提供起点，不替代每支视频的构图判断。

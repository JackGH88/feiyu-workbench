# 风格路由与 HyperFrames 原件规范

## 两层职责

**个人风格包**决定颜色、字体层级、渐变、HUD 边界、字幕安全区和人物构图规则；它是视频的统一视觉语言。

**HyperFrames Registry 原件**提供可复用的结构或动作，例如数据计数、图表、连接线绘制、代码高亮、字幕、光效和转场。它们是实现手段，不应直接决定视频的视觉皮肤。

**个人 HUD 风格档案**是优先级最高的个人默认值。每个个人视频项目先加载[个人 HUD 风格档案](personal-hud-profile.md)和[设计 token](personal-hud-tokens.json)，再选择本项目的主风格包。项目只可在用户明确批准时偏离 token，并把例外、原因和影响场景写入 `style-manifest.json`；不能因为沿用旧模板而静默覆盖个人偏好。

## 匹配顺序

每支视频按以下顺序选择，不能反过来先挑一个炫酷组件再硬塞进叙事：

1. 根据口播和分镜判断人物模式：人物全屏，或主画面 + 右上角小 PiP。
2. 加载个人 HUD token，并为整支视频选一个主风格包；只有明确转场或章节对比时，单个场景才可例外切换风格包。
3. 为每个场景写出需要证明的动作，例如“额度从 0 计到 98”“说到路由时绘制连线”。
4. 先检查个人资产库是否已有相应模板；没有时，才用英文按动作检索 HyperFrames Registry。
5. 选定一个原件后，导入到项目，先替换其颜色、字体、边距和背景为个人 HUD token，再补充当前风格包的场景变量；将动作对齐到对应的口播关键词。
6. 将个人档案版本、选用结果与已批准例外写回项目 `style-manifest.json` 和分镜表，预览审核后才扩大复用范围。

## 风格包选择

| 风格包 | 适用视频 | 画面气质 | 常见 Registry 动作 |
|---|---|---|---|
| `dark-tech` | AI、开发者、自动化、系统流程 | 深色、高对比、荧光强调 | 计数器、节点、连接线、网格 |
| `clean-product` | 产品功能、SaaS、界面演示 | 明亮、克制、清晰留白 | 光标、高亮、局部放大、步骤提示 |
| `warm-human` | 创始人表达、观点、客户故事 | 柔和、人物优先、低侵入 | 关键词强调、低调字幕、轻确认脉冲 |
| `demo-focus` | 录屏教学、配置操作、教程 | 内容优先、HUD 最少 | 鼠标路径、区域高亮、代码/终端显示 |
| `code-lab` | vibe coding、终端实操、调试、配置 | 代码密度高、等宽字体、状态明确 | 逐行代码、终端输出、命令确认、错误定位 |
| `architecture-map` | Agent、模型路由、工作流、系统关系 | 结构化、层级清晰、关系可视 | 节点激活、数据流、连接线、层级展开 |
| `proof-report` | 效率结果、额度消耗、前后对比、案例复盘 | 结论优先、指标可信、对比直接 | 数值计数、对比图、进度条、结果锁定 |

不要在同一个普通场景混用多个主风格包。可以在同一风格包内组合多个 Registry 原件，但它们必须共享同一组令牌。

## AI 与 vibe coding 口播路由

| 口播内容 | 推荐主风格包 | 常见章节切换 |
|---|---|---|
| 个人观点、踩坑、经验结论 | `warm-human` | 进入操作时切换 `code-lab` 或 `demo-focus` |
| AI 工具、模型能力、自动化趋势 | `dark-tech` | 解释系统关系时切换 `architecture-map` |
| 终端、代码、配置、调试实操 | `code-lab` | 展示真实界面时切换 `demo-focus` |
| Agent、模型协作、网关、流程架构 | `architecture-map` | 回到人物观点时切换 `warm-human` |
| 产品功能、项目上线、界面走查 | `clean-product` | 操作教学部分切换 `demo-focus` |
| 效率、成本、额度、结果或前后对比 | `proof-report` | 结论与感受部分切换 `warm-human` |

全片保留一个主风格包；章节切换只在叙事目标确实变化时发生，并在切换处使用清晰的版式变化或转场提示。

## Registry 调用约束

先用英文描述所需动作，再安装明确选中的原件：

```bash
npx hyperframes catalog --query "subtle animated metric counter"
npx hyperframes add <选中的原件名称>
```

- Registry 的 **block** 是独立子合成，安装后按时间、时长和图层接入项目。
- Registry 的 **component** 是代码片段，安装后将所需 HTML、CSS、脚本合入项目。
- 原件安装到项目内，不引用 Skill 的绝对路径。
- 若检索结果没有合适原件，使用个人资产库或手写一个最小、可寻址的动作；不要为了“用了 Registry”而增加无关动效。

## 项目风格清单

每个项目根目录保留 `style-manifest.json`。复制 `assets/manifests/style-manifest.json` 后填写：个人档案名与版本、主风格包、人物规则、允许强调色、已安装原件和使用场景。它是设计决策记录，不是渲染配置。

最少包含：

```json
{
  "personalHudProfile": "jack-dark-tech-hud",
  "personalHudProfileVersion": "1.0",
  "tokenSource": "references/personal-hud-tokens.json",
  "approvedExceptions": []
}
```

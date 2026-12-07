---
name: video-workbench-return
description: 将工作台 AI 剪辑任务已渲染完成的视频回传到任务绑定的脚本，并关联为待发布视频。
---
# 成片回传工作台

只处理本次任务 context.md 指定的 returnDescriptor，不搜索其他任务。不打印凭证，不直接修改工作台数据库。

用户确认预览并授权导出后再渲染。渲染成功后自动回传，无需再次确认回传。必须提交真实、可播放的最终视频，不能提交工程文件、预览网址或未完成文件。

读取 returnDescriptor 内的 python 路径，用该解释器运行本 Skill 下的 scripts/return_video.py：

`<python> <本技能绝对路径>/scripts/return_video.py --descriptor <returnDescriptor绝对路径> --video <成片绝对路径>`

脚本创建 outbox.json，网络失败后保留。工作台恢复后以同一命令重试，不重新渲染。返回 publishStatus=linked 才能说“已回传并关联发布”；failed 表示文件已保存但发布关联失败，重试同一命令；history 表示成片已保留，但新任务已经取代它，不再覆盖当前发布视频。

请求拒绝、插件停用或卸载时说明原因，不修改凭证绕过验证。不自动发布到任何平台。

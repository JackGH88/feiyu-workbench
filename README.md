# 飞鱼工作台

<img src="static/images/feiyu-logo.png" width="96" height="96" alt="飞鱼工作台 F 标志">

飞鱼工作台用于本机短视频选题、脚本、素材和剪辑管理。可在「模型配置」中接入自己的服务账号。数字人和配音可分别选择服务商。

## 本机启动

使用 64 位 Python 3.11 或 3.12。在 macOS 或 Linux 终端执行：

```sh
git clone https://github.com/JackGH88/feiyu-workbench.git
cd feiyu-workbench
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18427
```

Windows 可用 `py -3.11 -m venv .venv` 创建环境，将上面的 Python 路径换为 `.venv\Scripts\python.exe`。打开 <http://127.0.0.1:18427/>，健康检查位于 `/api/health`。音视频处理功能需要 FFmpeg 和 FFprobe，浏览器自动化功能需要本机 Chrome。

## 模型和剪辑插件

在「模型配置」中选择数字人平台、填写服务地址和个人密钥，然后点击连接测试。外部服务按各自的账户授权和计费规则使用。macOS 的服务密钥保存在钥匙串，其他平台需要可用的系统 keyring 后端。

在工作台的插件管理中导入 `plugin_dist/ai-edit-0.1.20.zip`，确认安装后重启飞鱼工作台，再启用插件。插件源码位于 `plugin_sources/ai-edit/`。需要重新构建时，运行：

```sh
.venv/bin/python scripts/build_plugin.py plugin_sources/ai-edit plugin_dist/ai-edit-0.1.20.zip
```

macOS 默认将运行数据存放于 `~/Library/Application Support/FeiyuWorkbenchStandalone/`。独立数据目录可通过 `FEIYU_DATA_DIR` 指定。第三方 Python 依赖及外部程序各自适用其上游许可证。项目源代码采用 [MIT 许可证](LICENSE)。

测试用短视频由 FFmpeg 生成，连接测试使用的中文语音由 eSpeak NG 合成。仓库中的飞鱼图标为本项目生成。仓库仅提供应用源码、剪辑插件和测试资源，Python、FFmpeg 与浏览器由使用者另行安装。

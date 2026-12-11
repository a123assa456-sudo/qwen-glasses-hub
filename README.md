# 千问 G1 Pro 眼镜 AI 中枢桌面软件（Qwen Glasses Hub）

将 **千问 G1 Pro AI 眼镜** 与你电脑本地的编程智能体 CLI（Antigravity、Codex、腾讯 WorkBuddy/CodeBuddy、字节豆包 CLI、阿里 Qwen Code、自定义 CLI）打通的独立 Windows 桌面软件。支持 **关键词路由、实时日志、QQ 扫码登录与多通道通知回传**。

---

## 一、快速启动

1. **源码直接运行**：双击 [run.bat](run.bat) 即可弹出独立桌面界面并常驻右下角系统托盘。
2. **正式安装版打包（推荐分发）**：运行 `.\build_installer.ps1`（或 `.\build.ps1 -Installer`），会在 `release\` 目录生成正式的 Windows 安装向导 `QwenGlassesHub-Setup-1.0.0-win64.exe` 及 `.sha256` 校验文件（支持简体中文向导、开始菜单/桌面快捷方式、可选开机自启、可选内置 `cloudflared.exe`、标准系统卸载与升级保留用户数据）。
   - 安装版运行数据自动存放在 `%LOCALAPPDATA%\QwenGlassesHub\data`，默认工作区位于 `%USERPROFILE%\QwenGlassesWorkspace`。
3. **绿色便携版打包**：运行 `.\build.ps1` 打包生成 `dist\QwenGlassesHub\` 绿色文件夹（或 `.\build.ps1 -OneFile` 生成单文件 `.exe`），压缩后发给朋友解压即用。

---

## 二、核心能力

1. **人性化本机 CLI 检测**：
   - 自动扫描本机已安装的 **Antigravity (`agy`)**、**OpenAI Codex (`codex`)**、**腾讯 WorkBuddy / CodeBuddy（国内直连）**、**字节豆包 CLI（国内直连）**、**阿里 Qwen Code（国内直连）** 以及用户自定义的任意 CLI。
   - **未安装的软件默认灰显禁止勾选**，防止眼镜发指令后执行报错。
2. **关键词路由与防误唤醒**：
   - 支持按前缀、包含、正则表达式匹配眼镜语音指令，自动分发到指定项目目录并套用提示词模板。
   - 可开启「严格关键词模式」，未命中关键词的闲聊不会触发本地 CLI。
3. **内置 QQ 客户端扫码登录与选人推送**：
   - 在软件「QQ 通知与登录」页面可直接启动内置托管 NapCatQQ / Lagrange（或直连外部 OneBot 11）。
   - 界面直接显示登录二维码、在线头像、昵称、QQ 号，并可一键拉取好友列表和 QQ 群列表，**勾选要接收通知的 QQ 号或群**。
4. **多样化通知回传（含千问眼镜预留接口）**：
   - 已预留「千问眼镜官方通知接口」插件位（待官方开放推送接口后填写回调地址即可启用）。
   - 内置 **QQ 推送、企业微信群机器人、PushPlus（推个人微信）、Server酱（推个人微信）、WxPusher、钉钉群机器人、飞书群机器人、通用自定义 Webhook、Windows 桌面弹窗**。
5. **三分钟眼镜接入向导**：
   - 内置一键启动 **Cloudflare 临时 HTTPS 隧道**（也支持自填域名 / FRP），自动生成可直接导入千问开放平台 / 阿里云百炼的 **OpenAPI Schema**、**MCP Server (SSE / Streamable HTTP)** 与 **OpenAI 兼容接口** 配置。

---

## 三、常见问题（国内网络环境下怎么用？）

如果当前网络无法访问海外服务（Antigravity / Codex）：
- 推荐安装并勾选 **国内直连引擎**：
  - **腾讯 WorkBuddy / CodeBuddy**：`npm install -g @tencent-ai/codebuddy-code`，安装后终端运行 `codebuddy` 微信扫码登录即可国内直连使用。
  - **字节 豆包 CLI**：`npm install -g @bytedance/doubao-cli --foreground-scripts`，安装后运行 `doubao login`。
  - **阿里 Qwen Code CLI**：`npm install -g @qwen-code/qwen-code`，在软件界面填入阿里云百炼 API Key 即可高速直连。

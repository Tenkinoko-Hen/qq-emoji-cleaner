<div align="center">
  <img src="assets/app_icon_master.png" alt="QQ 表情管家" width="112" />
  <h1>QQ 表情管家 (QQEmojiCleaner)</h1>
  <p><strong>零注入、零封号风险的 Windows 电脑端 QQ（QQNT）收藏表情大屏管理与全自动批量清理工具</strong></p>
  <p>
    <a href="https://github.com/Tenkinoko-Hen/qq-emoji-cleaner/releases/latest">
      <img src="https://img.shields.io/github/v/release/Tenkinoko-Hen/qq-emoji-cleaner?color=1CF2FF&label=Latest%20Release&style=flat-square" alt="Latest Release" />
    </a>
    <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%2064--bit-0078D6?style=flat-square" alt="Windows 10/11" />
    <img src="https://img.shields.io/badge/Python-3.11%2B%20%7C%20PySide6-3776AB?style=flat-square" alt="Python PySide6" />
    <img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="MIT License" />
  </p>
</div>

---

## 为什么做这个工具？

电脑端新版 QQ（QQNT）的收藏表情攒到几百上千张后，不仅动图和重复图混作一团，而且想删表情只能**一张一张右键点删除**。  
**QQ 表情管家**完全不注入 QQ 进程、不改任何客户端文件、也不走第三方协议：浏览、去重、备份全部为**本地只读缓存扫描**；同步云端批删则通过**本地屏幕视觉匹配 + 模拟原生右键删除**完成，全程可视化托管且随时可按 `Esc` 急停。

---

## 核心功能（v2.4.2）

- **毫秒级大屏图库浏览**：自动定位本机 QQNT `personal_emoji` 目录，还原真实 `GIF / PNG / JPG / WEBP` 扩展名，自动跳过 0 字节损坏占位图，支持按格式、体积、时间筛选及流畅动图预览。
- **单击即选 + Shift 连续多选**：默认单击表情卡片直接加入待清理队列，按住 `Shift` 点击另一张即可一键连选一整片。
- **像素级智能去重**：结合文件字节哈希（精确重复）与感知差值哈希 `dHash`（视觉相似）自动分组，优先推荐保留高清动图，一键勾选冗余副本。
- **视觉托管自动清理（防漏图 / 防误点）**：
  - 自动剥离 QQ 表情面板底部静态导航栏，自适应控制滚动步长不漏页；
  - 0.5× 图像金字塔 + 批量 FFT 极速识别，自动等待 QQ 云端「删除成功」居中弹窗消退后再继续；
  - 底部到顶自动 Pass-2 补漏复扫，一轮尽量清干净；
  - 屏幕边缘呼吸光晕 + 底部可拖拽控制条（支持一键**接管/继续**与 **`Esc` 秒急停**）；
  - 内置 **安全演习模式（Dry-Run）**：先悬停核对光标确实落在右键菜单「删除」行，确认无误再真删。
- **两步安全删除「备份站」**：同步清理或隐藏的表情都会以真实扩展名自动暂存到左侧「备份站」，随时支持预览、无损导出或一键还原到图库；确认不要后再二次彻底清除。

---

## 界面预览

| 收藏图库全景 & 智能筛选 | 单击即选 + Shift 范围连选 |
| :---: | :---: |
| ![收藏图库全景](docs/screenshots/gallery_overview.png) | ![Shift 连续多选](docs/screenshots/shift_select.png) |

---

## 下载与安装（推荐直接用编译好的版本）

前往右侧 **[Releases 页面](https://github.com/Tenkinoko-Hen/qq-emoji-cleaner/releases/latest)** 下载：

| 发行包 | 适用场景 | 说明 |
| :--- | :--- | :--- |
| **`QQEmojiCleaner-v2.4.2-win64-portable.zip`** | **日常自用首选** | 秒开便携版：解压到任意文件夹，双击 `QQ表情管家.exe` 约 2 秒直接打开 |
| **`QQEmojiCleaner-v2.4.2-win64-standalone.exe`** | 发给朋友 / 单文件即用 | 绿色单文件版：双击先展示启动卡片，数秒后打开主界面 |

> **适用环境**：仅支持 **Windows 10 / 11（64 位）电脑端新版 QQ（QQNT）**，不支持手机端、iPad、Mac 及老旧非 NT 版本。  
> **关于 Windows SmartScreen 提示**：本软件完全开源且未购买商业代码签名，若系统弹出“未知发布者”提示，点击「更多信息 → 仍要运行」即可，亦可直接拉取本仓库源码自行编译。

---

## 5 步快速上手

1. **双击打开**：自动识别本机 QQNT 表情缓存，无需登录账号。
2. **挑选要删的表情**：单击卡片直接勾选，按住 `Shift` 可连续多选；也可以切到左侧「智能去重」一键选中重复图。
3. **框选 QQ 面板**：打开电脑 QQ 任意聊天框的收藏表情面板，在软件右侧点「框选 QQ 面板区域」拉框锁定（顺带框到底部栏也能自动剥离）。
4. **先演习再正式清理**：建议首次先打开「安全演习模式」跑一遍，肉眼确认光标精准停在右键菜单「删除」行后，再关闭演习正式启动；全程可随时按 `Esc` 急停。
5. **备份站防误删**：已清理的表情都在左侧「备份站」暂存，误删随时无损还原，确认彻底不要再二次清空。

---

## 从源码运行与自行打包

### 1. 环境准备

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

### 2. 运行程序与测试

```powershell
# 启动主程序
.\.venv\Scripts\python.exe main.py

# 运行单元测试
.\.venv\Scripts\pytest.exe -v
```

### 3. 本地打包 EXE / 便携版

```powershell
.\.venv\Scripts\pip install pyinstaller
.\build_exe.ps1
```

---

## 隐私与安全声明

- 本工具为纯本地桌面程序，**不联网、不收集任何数据、不注入 QQ 进程、不修改 QQ 客户端文件**。
- 备份站、已删过滤记录与运行日志均仅保存在本机 `%LOCALAPPDATA%\QQEmojiCleaner\`。

## License

[MIT License](LICENSE)

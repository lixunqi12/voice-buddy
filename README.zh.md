# voice-buddy

> 中文 | [English](README.md)

一个 Windows 桌面 **Clicky 风格的屏幕感知 AI 语音助手**。按住快捷键说话，AI 念出回答 — 它能看见你所有显示器上的内容（包括鼠标在哪一屏）。

由 [Claude Code](https://claude.com/claude-code) 协同开发的 pair-programming 实验。LLM 之外的所有处理都在本地，LLM 通过 `.env` 里改一行可以切换 6 家服务商。

```
按住快捷键 → 说话 → 松开
    ↓
Whisper 转文字 (faster-whisper large-v3, CUDA)
    ↓
截屏（每屏一张图）+ 鼠标位置红十字标记
    ↓
LLM 调用（小米 MiMo-V2-Omni / GPT-4o / Claude / DeepSeek / MiniMax / Ollama）
   - 支持工具调用：web_search / fetch_url / open_url / list_dir / read_file
   - 纯文本模型（DeepSeek V4 / MiniMax M2.x）自动走 OCR 路径
    ↓
edge-tts → 扬声器
```

端到端延迟：视觉问答 ~5-15 秒，硬编码关键字规则 < 1 秒。

## 特性

- **6 家 LLM 路由** — `.env` 改一行切换：
  - `claude` (Anthropic，含视觉)
  - `openai` (GPT，含视觉)
  - `minimax` (MiniMax-M2.x，中国端点，纯文本 → 走 OCR)
  - `deepseek` (DeepSeek-V4-Flash/Pro，preview 阶段纯文本 → 走 OCR)
  - `xiaomi` (小米 MiMo-V2-Omni，真原生多模态，262K 上下文)
  - `ollama` (本地任意 OpenAI 兼容模型，比如 Qwen2.5-VL)
  - `custom` (任意 OpenAI 兼容端点)
  - `skip` (不调 LLM，纯回声测试音频链路)
- **多显示器分别截图** — 每屏作为独立图像发给模型，保持原生比例（竖屏副屏不会被压扁拼接）。
- **鼠标可见** — 鼠标所在那张截图上画一个高对比度红十字+红圈，绝对坐标同时作为文本传给模型。问"鼠标附近是什么"能稳定答对。
- **只读工具调用**（OpenAI function calling 格式）：
  - `web_search` — DuckDuckGo 搜索
  - `fetch_url` — **静默** HTTP GET + 剥 HTML（无浏览器弹窗）
  - `open_url` — 弹可见浏览器窗口（只在用户明说"打开"时调用）
  - `list_dir` / `read_file` — 文件读取，白名单 + 黑名单（屏蔽 `.env` / `*.key` / `.ssh/` / `Cookies` 等敏感路径）。白名单外触发语音确认流程。
  - 工具循环上限 6 轮；最后一轮强制不传 tools，模型必须给文字回答（不会出现"工具次数超上限"的哑火）。
- **OCR 降级** — 不支持图像输入的模型走 RapidOCR（ONNX，不依赖 PaddlePaddle，中英文识别快）。
- **按住说话快捷键** — 默认 `Pause`（避开 F 键跟 IDE / Office 冲突）。可通过 `HOTKEY` 环境变量改。
- **系统托盘客户端** — 灰=未连，蓝=就绪，红=录音，琥=思考，绿=说话。右键 Quit 清理它后台拉起的 server。
- **一键启动器** — `start.cmd` 用 `pythonw.exe` 跑客户端（无控制台闪），客户端自动后台拉起 bridge server。
- **自定义规则**（`rules.py`）— 关键词 → 本地动作快捷方式，绕过 LLM。默认空；附带一个 pypinyin 拼音模糊匹配 + 本地文件播放的示例注释。
- **静音/幻觉防护** — peak < 0.01 的音频直接拒绝，避免 Whisper 在静音输入下幻觉出"请不吝点赞订阅"那句固定咒语。推理模型的 `<think>...</think>` 思考链在 TTS 前剥掉。

## 快速上手

需要 Python 3.12、CUDA GPU（推荐）、一个能用的麦克风。

```powershell
# 1. 装依赖
$py = "C:\Path\To\Python312\python.exe"
cd pc-bridge
& $py -m pip install -r requirements.txt

# 2. 配置
copy .env.example .env
notepad .env
#   - 设 LLM_PROVIDER + 对应的 *_API_KEY
#   - 按需改 HOTKEY、MULTI_MONITOR、MAX_SCREEN_DIM

# 3. 跑
& $py voice_buddy.py     # 托盘 app，自动拉起 server
```

要一键体验：改 `start.cmd` 里 `pythonw.exe` 路径 → 双击。把快捷方式扔到 `shell:startup` 文件夹可开机自启。

## 目录结构

```
voice-buddy/
├── README.md              (英文)
├── README.zh.md           (本文件)
├── pc-bridge/
│   ├── server.py          WebSocket 桥接：Whisper、截屏、LLM 路由、OCR、工具调用
│   ├── voice_buddy.py     托盘客户端：快捷键、麦克风、音频播放、自动拉 server
│   ├── tools.py           工具实现（web_search / fetch_url / open_url / list_dir / read_file）
│   ├── rules.py           硬编码关键词规则，绕过 LLM。默认空，自己加。
│   ├── start.cmd          静默启动器（pythonw）
│   ├── requirements.txt
│   ├── .env.example
│   ├── test_client_pc_mic.py     麦克风版调试客户端
│   ├── test_client_synth.py      无麦版（用 TTS 合成音频跑 E2E）
│   ├── probe_*.py                各 provider 探针（文本 + 视觉）
│   ├── diag_mic.py / list_mics.py
│   └── probe_cursor.py           验证红十字是否压在你真实鼠标位置
└── docs/
    ├── protocol.md        WebSocket 协议（控制 JSON + 二进制音频）
    └── wiring.md          （历史）ESP32-S3-KORVO-2 硬件接线笔记
```

## 为啥路径叫 "korvo-voice-buddy"

最初目标是 **ESP32-S3-KORVO-2** 开发板（双麦远场 + 喇叭功放）做前端。验证硬件健康后做架构 review，发现"智能"部分全在 PC，板子只能加远场 + 唤醒词，性价比不够，砍掉了板子方向。文件夹名是历史包袱。

## 安全说明

- 设计上只读。没有 `Bash`、`Write`、`Edit` 之类的改状态工具。
- `read_file` / `list_dir` 守门：
  - 路径白名单（`.env` 里的 `ALLOWED_READ_DIRS`）
  - 硬黑名单（`.env`、`*.key`、`.ssh`、`Cookies`、`Login Data`…）— **白名单内也拦**
  - 单文件大小上限（`MAX_READ_BYTES`）
  - 文本扩展名白名单（不读 `.db`、`.pdf`、浏览器 profile 文件）
  - 白名单外的访问触发**语音确认**
- API key 只在 `.env` 里，`.gitignore` 排除。

## License

MIT.

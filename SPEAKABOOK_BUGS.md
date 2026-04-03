# Speakabook Bug List

## 项目概述
电子书转语音 Web 应用，基于 Flask + Edge TTS，支持 EPUB/PDF/DOCX/TXT/RTF/ODT/MOBI/DOC。

**位置**: `/home/longzi/openclaw/longzi/projects/speakabook/`
**负责 agent**: builder（原子）

---

## 已知 Bug

### [BUG-001] Edge TTS NoAudioReceived
**严重程度**: 高
**状态**: 待修复
**最后出现**: 2026-04-02

**现象**: `/api/voices/test` 接口返回 500，`edge_tts.exceptions.NoAudioReceived: No audio was received`

**可能原因**:
1. WSL 网络访问微软 TTS 服务器受限
2. voice 参数配置错误
3. 微软 TTS 服务端限流

**日志位置**: `app.log`（末尾有 6 条重复报错）

**建议排查**:
- `python3 -c "import edge_tts; asyncio.run(edge_tts.Communicate('测试', 'zh-CN-XiaoxiaoNeural').save('/tmp/test.mp3'))"` 先测试 Edge TTS 是否在 WSL 内可用
- 检查 WSL 是否有出站 HTTPS 限制

---

## 待确认问题

### [Q-001] 代码中的旧路径引用
**描述**: `app.py` 从 `app.log` 的 traceback 看到路径是 `/home/longzi/openclaw/main/projects/speakabook/app.py`，但目录已迁移到 `longzi/`。需要确认代码中是否有硬编码的旧路径（已初步排查 `app.py` 无旧路径硬编码）。

---

## 代码概况

| 文件 | 行数 | 说明 |
|------|------|------|
| `app.py` | ~450 | Flask 主应用 |
| `app.js` | — | 前端 JS（未查看） |
| `index.html` | — | 主页模板（未查看） |
| `generate_worker.py` | — | 生成 worker（未查看） |
| `utils/ebook_reader.py` | — | 文本提取工具 |

**依赖**: `requirements.txt`（edge-tts, flask, werkzeug 等）

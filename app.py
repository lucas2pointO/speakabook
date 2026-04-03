"""
电子书转语音 Web 应用
基于 Flask + Edge TTS
支持 EPUB / PDF / DOCX / TXT / RTF / ODT / MOBI / DOC
"""

import asyncio
import os
import uuid
import logging
import threading
import time
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_file
import edge_tts
from werkzeug.utils import secure_filename

from utils.ebook_reader import extract_text

# 配置
UPLOAD_FOLDER = Path(__file__).parent / 'uploads'
AUDIO_FOLDER = Path(__file__).parent / 'audio'
TEMP_FOLDER = Path(__file__).parent / 'temp'
TASK_FOLDER = Path(__file__).parent / 'tasks'

# 确保目录存在
for folder in [UPLOAD_FOLDER, AUDIO_FOLDER, TEMP_FOLDER, TASK_FOLDER]:
    folder.mkdir(exist_ok=True)

app = Flask(__name__, template_folder='templates', static_folder='static')
app.config['STATIC_URL'] = '/static'
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB
app.config['UPLOAD_FOLDER'] = str(UPLOAD_FOLDER)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Edge TTS 支持的中文语音
VOICE_OPTIONS = [
    # 中文语音
    {"value": "zh-CN-XiaoxiaoNeural", "label": "晓晓（女声，年轻）"},
    {"value": "zh-CN-XiaoyiNeural", "label": "小艺（女声，温柔）"},
    {"value": "zh-CN-YunxiNeural", "label": "云希（男声，稳重）"},
    {"value": "zh-CN-YunyangNeural", "label": "云扬（男声，新闻）"},
    {"value": "zh-CN-liaoning-XiaobaiNeural", "label": "小白（女声，辽宁）"},
    {"value": "zh-CN-shaanxi-XiaoxiaoNeural", "label": "晓晓（陕西版）"},
    # 英文语音
    {"value": "en-US-AriaNeural", "label": "Aria（美音，女声）"},
    {"value": "en-US-GuyNeural", "label": "Guy（美音，男声）"},
    {"value": "en-US-JennyNeural", "label": "Jenny（美音，青年女声）"},
    {"value": "en-US-SaraNeural", "label": "Sara（美音，女声）"},
    {"value": "en-GB-SoniaNeural", "label": "Sonia（英音，女声）"},
    {"value": "en-GB-RyanNeural", "label": "Ryan（英音，男声）"},
]

# 后台任务状态存储
tasks = {}  # task_id -> {'status': 'pending'|'processing'|'done'|'error', 'progress': 0-100, 'result': ..., 'error': ...}
tasks_lock = threading.Lock()


@app.route('/')
def index():
    return render_template('index.html', voices=VOICE_OPTIONS)


ALLOWED_EXTENSIONS = {'.epub', '.pdf', '.docx', '.txt', '.rtf', '.odt', '.mobi', '.doc'}


def allowed_file(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    return ext in ALLOWED_EXTENSIONS


@app.route('/api/upload', methods=['POST'])
def upload_file():
    """接收电子书文件，返回书籍信息"""
    if 'file' not in request.files:
        return jsonify({'error': '没有上传文件'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '没有选择文件'}), 400
    
    if not allowed_file(file.filename):
        return jsonify({'error': f'不支持的格式。支持：.epub / .pdf / .docx / .txt / .rtf / .odt / .mobi / .doc'}), 400
    
    # 保存文件
    filename = secure_filename(file.filename)
    unique_filename = f"{uuid.uuid4().hex}_{filename}"
    filepath = UPLOAD_FOLDER / unique_filename
    file.save(str(filepath))
    
    try:
        # 提取文本（多格式自动识别）
        book_info = extract_text(filepath)
        book_info['filename'] = unique_filename
        book_info['filename_original'] = filename
        book_info['estimated_minutes'] = round(book_info['total_chars'] / 450, 1)
        return jsonify(book_info)
    except ImportError as e:
        import traceback
        logger.error(f"缺少依赖: {e}\n{traceback.format_exc()}")
        return jsonify({'error': f'缺少依赖库，请联系管理员: {str(e)}'}), 500
    except Exception as e:
        import traceback
        logger.error(f"解析失败: {e}\n{traceback.format_exc()}")
        return jsonify({'error': f'解析失败: {str(e)}'}), 500


@app.route('/api/generate', methods=['POST'])
def generate_audio():
    """
    启动后台音频生成任务
    
    请求体: {
        "filename": "xxx.epub",
        "voice": "zh-CN-XiaoxiaoNeural",
        "speed": 1.0,
        "mode": "full" | "chapters" | "pages",
        "from_chapter": 1,   # 起始章节（mode=chapters 时）
        "to_chapter": 5,     # 结束章节（mode=chapters 时）
        "from_page": 1,      # 起始页（mode=pages 时，按500字/页估算）
        "to_page": 10        # 结束页（mode=pages 时）
    }
    返回: {"task_id": "xxx"}
    """
    data = request.json
    filename = data.get('filename')
    voice = data.get('voice', 'zh-CN-XiaoxiaoNeural')
    speed = float(data.get('speed', 1.0))
    mode = data.get('mode', 'full')
    
    if not filename:
        return jsonify({'error': '缺少文件名'}), 400
    
    # 安全检查: 防止目录穿越漏洞 (Directory Traversal)
    filename = os.path.basename(filename)
    filepath = UPLOAD_FOLDER / filename
    if not filepath.exists():
        return jsonify({'error': '文件不存在，请重新上传'}), 404
    
    # 创建任务
    task_id = uuid.uuid4().hex
    
    with tasks_lock:
        tasks[task_id] = {
            'status': 'pending',
            'progress': 0,
            'result': None,
            'error': None,
            '_created_at': time.time()
        }
    
    # 后台启动生成
    def background_generate():
        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]['status'] = 'processing'
        
        try:
            # 使用 asyncio.run() 每次创建新 event loop，避免线程冲突
            result = asyncio.run(_generate_audio_async(task_id, filepath, voice, speed, mode, data))
            with tasks_lock:
                if task_id in tasks:
                    tasks[task_id]['status'] = 'done'
                    tasks[task_id]['result'] = result
                    tasks[task_id]['progress'] = 100
        except Exception as e:
            import traceback
            logger.error(f"生成音频失败: {e}\n{traceback.format_exc()}")
            with tasks_lock:
                if task_id in tasks:
                    tasks[task_id]['status'] = 'error'
                    tasks[task_id]['error'] = str(e)
    
    thread = threading.Thread(target=background_generate)
    thread.daemon = True
    thread.start()
    
    return jsonify({
        'task_id': task_id,
        'message': '任务已启动，请稍后查询结果'
    })


async def _generate_audio_async(task_id: str, filepath: Path, voice: str, speed: float, mode: str, data: dict):
    """异步生成音频，支持范围选择"""
    # 提取文本（多格式自动识别）
    book_info = extract_text(filepath)
    chapters = book_info['chapters']
    
    if not chapters:
        raise ValueError('没有可转换的章节')
    
    # 保存原始章节总数（用于描述）
    total_chapters = len(chapters)
    
    # 根据模式筛选章节
    if mode == 'chapters':
        from_ch = int(data.get('from_chapter', 1))
        to_ch = int(data.get('to_chapter', len(chapters)))
        chapters = [c for c in chapters if from_ch <= c['order'] <= to_ch]
        logger.info(f"章节模式: 第{from_ch}章 - 第{to_ch}章，共{len(chapters)}章")
    
    elif mode == 'pages':
        from_page = int(data.get('from_page', 1))
        to_page = int(data.get('to_page', book_info.get('total_pages', 1)))
        chars_per_page = 500
        from_char = (from_page - 1) * chars_per_page
        to_char = to_page * chars_per_page
        
        selected = []
        char_count = 0
        for ch in chapters:
            ch_len = len(ch['content'])
            if char_count + ch_len >= from_char and char_count < to_char:
                # 这个章节在范围内
                start_pos = max(0, from_char - char_count)
                end_pos = min(ch_len, to_char - char_count)
                selected_text = ch['content'][start_pos:end_pos]
                selected.append({**ch, 'content': selected_text, 'order': len(selected) + 1})
                if char_count + ch_len >= to_char:
                    break
            char_count += ch_len
        chapters = selected
        logger.info(f"页码模式: 第{from_page}页 - 第{to_page}页")
    
    # mode == 'full' 时使用全部章节
    
    # 合并文本
    full_text = '\n\n'.join([f"{ch['title']}\n\n{ch['content']}" for ch in chapters])
    
    # 生成音频文件
    audio_filename = f"{filepath.stem}_audio.mp3"
    audio_path = AUDIO_FOLDER / audio_filename
    
    logger.info(f"开始生成音频: {audio_filename}, 字符数: {len(full_text)}, 语音: {voice}, 速度: {speed}")
    
    # 分段处理（每段最多 10000 字符，减少 HTTP 请求次数提速）
    chunk_size = 10000
    chunks = []
    current_pos = 0
    text_len = len(full_text)
    
    while current_pos < text_len:
        end_pos = min(current_pos + chunk_size, text_len)
        if end_pos < text_len:
            for i in range(end_pos, max(current_pos + 800, end_pos - 300), -1):
                if full_text[i] in '。！？；\n！？.':
                    end_pos = i + 1
                    break
        chunk = full_text[current_pos:end_pos]
        chunks.append(chunk)
        current_pos = end_pos
    
    total_chunks = len(chunks)
    logger.info(f"分段数量: {total_chunks}")
    
    # 逐段生成并合并，直接收集 msg['data'] 字节
    Communicate = edge_tts.Communicate
    rate_str = '+0%' if abs(speed-1.0)<0.01 else (f'+{int((speed-1)*100)}%' if speed>1.0 else f'{int((speed-1)*100)}%')
    
    async def gen_audio_chunk(text):
        """生成单个文本片段的音频，返回字节数据"""
        c = Communicate(text, voice, rate=rate_str)
        audio_data = b''
        async for msg in c.stream():
            if msg['type'] == 'audio':
                audio_data += msg['data']
        return audio_data
    
    async def gen_all():
        """生成所有片段并合并"""
        all_data = b''
        for i, chunk in enumerate(chunks):
            data = await gen_audio_chunk(chunk)
            all_data += data
            
            progress = int((i + 1) / total_chunks * 100)
            with tasks_lock:
                if task_id in tasks:
                    tasks[task_id]['progress'] = progress
            logger.info(f"进度: {i+1}/{total_chunks} ({progress}%)")
        
        return all_data
    
    audio_data = await gen_all()
    
    # 保存文件
    with open(audio_path, 'wb') as f:
        f.write(audio_data)
    
    logger.info(f"音频生成完成: {audio_path}, 大小: {len(audio_data)} bytes")
    
    return {
        'path': str(audio_path),
        'title': book_info['title'],
        'size': len(audio_data),
        'chars': len(full_text),
        'range_desc': _get_range_desc(mode, data, total_chapters)
    }


def _get_range_desc(mode, data, num_chapters):
    """生成范围描述"""
    if mode == 'full':
        return f'全书 ({num_chapters}章)'
    elif mode == 'chapters':
        from_ch = data.get("from_chapter", 1)
        to_ch = data.get("to_chapter", num_chapters)
        count = to_ch - from_ch + 1
        return f'第{from_ch}章 - 第{to_ch}章 ({count}章)'
    elif mode == 'pages':
        return f'第{data.get("from_page", 1)}页 - 第{data.get("to_page", "?")}页'
    return ''


@app.route('/api/task/<task_id>', methods=['GET'])
def get_task_status(task_id):
    """查询任务状态"""
    with tasks_lock:
        task = tasks.get(task_id)
    
    if not task:
        return jsonify({'error': '任务不存在'}), 404
    
    return jsonify({
        'status': task['status'],
        'progress': task['progress'],
        'result': task.get('result'),
        'error': task.get('error')
    })


@app.route('/api/download/<task_id>', methods=['GET'])
def download_audio(task_id):
    """下载生成的音频"""
    with tasks_lock:
        task = tasks.get(task_id)
    
    if not task:
        return jsonify({'error': '任务不存在'}), 404
    
    if task['status'] != 'done':
        return jsonify({'error': '任务尚未完成'}), 400
    
    result = task['result']
    audio_path = Path(result['path'])
    
    if not audio_path.exists():
        return jsonify({'error': '音频文件不存在'}), 404
    
    return send_file(
        audio_path,
        mimetype='audio/mpeg',
        as_attachment=True,
        download_name=f"{result['title']}.mp3"
    )


@app.route('/api/voices', methods=['GET'])
def get_voices():
    """返回可用的语音列表"""
    return jsonify(VOICE_OPTIONS)


@app.route('/api/voices/test', methods=['POST'])
def test_voice():
    """测试语音"""
    data = request.json
    voice = data.get('voice', 'zh-CN-XiaoxiaoNeural')
    text = data.get('text')
    speed = float(data.get('speed', 1.0))
    
    # 自动根据语音选择匹配的测试文本
    if not text:
        if voice.startswith('en-'):
            text = 'Hello, this is a test of the English voice. You can listen to see if this sound suits you.'
        else:
            text = '你好，这是一段测试语音。你可以听听这个声音是否适合你。'
    
    try:
        audio_path = TEMP_FOLDER / f"test_{uuid.uuid4().hex}.mp3"
        
        async def _test():
            communicate = edge_tts.Communicate(text, voice, rate='+0%' if abs(speed-1.0)<0.01 else (f'+{int((speed-1)*100)}%' if speed>1.0 else f'{int((speed-1)*100)}%'))
            await communicate.save(str(audio_path))
        
        # 使用 asyncio.run() 每次创建新 event loop，避免 aiohttp session 复用问题
        asyncio.run(_test())
        
        return send_file(audio_path, mimetype='audio/mpeg')
    except Exception as e:
        import traceback
        logger.error(f"测试语音失败: {e}\n{traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


# 清理临时文件（定期）
def cleanup_temp_files():
    """清理超过 1 小时的临时文件和已完成任务"""
    current_time = time.time()
    max_age = 3600  # 1小时
    
    for folder in [TEMP_FOLDER, UPLOAD_FOLDER, AUDIO_FOLDER]:
        for file in folder.glob('*'):
            try:
                if file.is_file() and current_time - file.stat().st_mtime > max_age:
                    file.unlink()
            except Exception:
                pass
    
    # 清理旧任务
    with tasks_lock:
        for tid in list(tasks.keys()):
            if current_time - tasks[tid].get('_created_at', 0) > max_age:
                del tasks[tid]

# 启动时清理
cleanup_temp_files()


if __name__ == '__main__':
    import threading
    # 定期清理（每 30 分钟）
    def cleanup_loop():
        while True:
            time.sleep(1800)
            cleanup_temp_files()
    
    threading.Thread(target=cleanup_loop, daemon=True).start()
    
    print("=" * 50)
    print("Speakabook 服务已启动")
    print("访问地址: http://localhost:5000")
    print("支持格式: EPUB / PDF / DOCX / TXT / RTF / ODT / MOBI / DOC")
    print("=" * 50)
    app.run(host='0.0.0.0', port=5000, debug=False)

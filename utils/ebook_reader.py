"""
电子书文本提取工具
支持 EPUB / PDF / DOCX / TXT / RTF / ODT / MOBI / DOC 格式
"""

import logging
import re
from pathlib import Path
from typing import Optional, List, Dict, Any

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


# ─── 通用工具 ────────────────────────────────────────────────

def _clean_text(text: str) -> str:
    """统一清理：去多余空行、空白字符"""
    lines = [line.strip() for line in text.splitlines()]
    return '\n'.join(line for line in lines if line)


def _to_dict(title: str, author: str, chapters: List[dict], total_chars: int) -> dict:
    """统一返回格式"""
    return {
        'title': title,
        'author': author,
        'chapters': chapters,
        'total_chars': total_chars,
        'total_pages': max(1, total_chars // 500)
    }


# ─── EPUB ───────────────────────────────────────────────────

def _extract_epub(path: Path) -> dict:
    from ebooklib import epub

    book = epub.read_epub(str(path))

    # 元数据
    title = None
    author = '未知作者'
    try:
        t = book.get_metadata('DC', 'title')
        if t:
            title = t[0][0] if isinstance(t[0], tuple) else str(t[0])
    except Exception:
        pass
    try:
        a = book.get_metadata('DC', 'creator')
        if a:
            author = a[0][0] if isinstance(a[0], tuple) else str(a[0])
    except Exception:
        pass

    title = title or path.stem

    # 章节
    chapters: List[Dict[str, Any]] = []
    total_chars = 0
    chapter_count = 0

    try:
        spine = list(book.get_spine())
        item_map = {item.id: item for item in book.get_items()}
    except Exception:
        spine = []
        item_map = {}

    for item_id, _ in spine:
        item = item_map.get(item_id)
        if not item or item.get_type() != 9:
            continue
        content = item.get_content()
        if not content:
            continue

        soup = BeautifulSoup(content, 'html.parser')
        for tag in soup(['script', 'style', 'nav', 'footer', 'header']):
            tag.decompose()

        h = soup.find(['h1', 'h2', 'h3'])
        chapter_title = h.get_text(strip=True) if h and len(h.get_text()) < 200 else None

        text = _clean_text(soup.get_text(separator='\n'))
        if len(text) < 100:
            continue

        chapter_count += 1
        total_chars += len(text)
        chapters.append({
            'title': chapter_title or f'第{chapter_count}章',
            'content': text,
            'content_html': str(soup),
            'order': chapter_count
        })

    if not chapters:
        for item in book.get_items():
            if item.get_type() != 9:
                continue
            content = item.get_content()
            if not content:
                continue
            soup = BeautifulSoup(content, 'html.parser')
            for tag in soup(['script', 'style', 'nav']):
                tag.decompose()
            text = _clean_text(soup.get_text(separator='\n'))
            if len(text) < 100:
                continue
            chapter_count += 1
            total_chars += len(text)
            chapters.append({
                'title': f'第{chapter_count}节',
                'content': text,
                'content_html': str(soup),
                'order': chapter_count
            })

    return _to_dict(title, author, chapters, total_chars)


# ─── PDF ────────────────────────────────────────────────────

def _extract_pdf(path: Path) -> dict:
    import PyPDF2

    title = path.stem
    author = '未知作者'
    chapters: List[Dict[str, Any]] = []
    total_chars = 0
    chapter_count = 0

    with open(path, 'rb') as f:
        reader = PyPDF2.PdfReader(f)
        text = ''
        for page in reader.pages:
            text += (page.extract_text() or '') + '\n'

    text = _clean_text(text)
    if not text:
        raise ValueError('PDF 无法提取文本（可能是扫描版或加密）')

    # 按双换行分段（大致章节）
    blocks = re.split(r'\n{3,}', text)
    for block in blocks:
        block = block.strip()
        if len(block) < 200:
            continue
        chapter_count += 1
        total_chars += len(block)
        chapters.append({
            'title': f'第{chapter_count}节',
            'content': block,
            'content_html': f'<p>' + block.replace('\n', '<br>') + '</p>',
            'order': chapter_count
        })

    if not chapters:
        # 没找到明显分段，整篇一章
        chapters.append({
            'title': title,
            'content': text,
            'content_html': '<p>' + text.replace('\n', '<br>') + '</p>',
            'order': 1
        })
        total_chars = len(text)

    return _to_dict(title, author, chapters, total_chars)


# ─── DOCX ───────────────────────────────────────────────────

def _extract_docx(path: Path) -> dict:
    import docx

    doc = docx.Document(str(path))

    # 元数据
    core = doc.core_properties
    title = core.title or path.stem
    author = core.author or '未知作者'

    chapters: List[Dict[str, Any]] = []
    total_chars = 0
    chapter_count = 0

    current_title = title
    current_lines: List[str] = []

    def flush():
        nonlocal current_title, current_lines, chapter_count, total_chars
        if not current_lines:
            return
        text = _clean_text('\n'.join(current_lines))
        if len(text) < 100:
            current_lines = []
            return
        chapter_count += 1
        total_chars += len(text)
        chapters.append({
            'title': current_title,
            'content': text,
            'content_html': '<p>' + text.replace('\n', '<br>') + '</p>',
            'order': chapter_count
        })
        current_lines = []

    for para in doc.paragraphs:
        style = para.style.name if para.style else ''
        text = para.text.strip()

        if not text:
            current_lines.append('')
            continue

        if 'Heading' in style or style == 'Title' or (text and len(text) < 80 and not current_lines):
            flush()
            current_title = text
            continue

        current_lines.append(text)

    flush()

    if not chapters:
        all_text = _clean_text('\n'.join(
            p.text for p in doc.paragraphs if p.text.strip()
        ))
        chapters.append({'title': title, 'content': all_text, 'content_html': '', 'order': 1})
        total_chars = len(all_text)

    return _to_dict(title, author, chapters, total_chars)


# ─── MOBI ───────────────────────────────────────────────────

def _extract_mobi(path: Path) -> dict:
    import mobi

    title = path.stem
    author = '未知作者'
    chapters: List[Dict[str, Any]] = []
    total_chars = 0
    chapter_count = 0

    # mobi.extract() 会解析并返回 (html路径, metadata)
    result = mobi.extract(str(path))
    if isinstance(result, tuple):
        html_path = result[0]
        meta = result[1] if len(result) > 1 else {}
        if isinstance(meta, dict):
            title = meta.get('title', title)
            author = meta.get('creator', author)
    elif isinstance(result, str):
        html_path = result
    else:
        raise ValueError('MOBI 解析失败')

    if not html_path or not Path(html_path).exists():
        raise ValueError('MOBI 解析后未找到 HTML 内容')

    soup = BeautifulSoup(Path(html_path).read_text(encoding='utf-8'), 'html.parser')

    # 删除不需要的标签
    for tag in soup(['script', 'style', 'nav', 'footer', 'header', 'mbp:pagebreak']):
        tag.decompose()

    current_title = title
    current_lines: List[str] = []

    def flush():
        nonlocal current_title, current_lines, chapter_count, total_chars
        if not current_lines:
            return
        text = _clean_text('\n'.join(current_lines))
        if len(text) < 100:
            current_lines = []
            return
        chapter_count += 1
        total_chars += len(text)
        chapters.append({
            'title': current_title,
            'content': text,
            'content_html': '<p>' + text.replace('\n', '<br>') + '</p>',
            'order': chapter_count
        })
        current_lines = []

    for tag in soup.find_all(['h1', 'h2', 'h3', 'h4', 'p', 'div']):
        text = tag.get_text(strip=True)
        if not text:
            continue

        if tag.name in ['h1', 'h2', 'h3', 'h4']:
            flush()
            if len(text) < 100:
                current_title = text
                continue
        elif len(current_lines) == 0 and len(text) < 80:
            current_title = text
            continue

        current_lines.append(text)

    flush()

    if not chapters:
        text = _clean_text(soup.get_text(separator='\n'))
        chapters.append({'title': title, 'content': text, 'content_html': '', 'order': 1})
        total_chars = len(text)

    # 清理临时解压目录
    try:
        import shutil
        html_dir = Path(html_path).parent
        if html_dir.exists():
            shutil.rmtree(html_dir)
    except Exception:
        pass

    return _to_dict(title, author, chapters, total_chars)


# ─── TXT / RTF / ODT ────────────────────────────────────────

def _extract_txt(path: Path) -> dict:
    for enc in ('utf-8', 'gbk', 'gb18030', 'latin-1'):
        try:
            text = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = path.read_bytes().decode('utf-8', errors='replace')

    text = _clean_text(text)
    title = path.stem
    return _to_dict(title, '未知作者', [
        {'title': title, 'content': text, 'content_html': '<p>' + text.replace('\n', '<br>') + '</p>', 'order': 1}
    ], len(text))


def _extract_rtf(path: Path) -> dict:
    try:
        from striprtf.striprtf import rtf_to_text
    except ImportError:
        raise ImportError('请安装 striprtf: pip install striprtf')

    for enc in ('utf-8', 'gbk', 'gb18030'):
        try:
            rtf_text = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        rtf_text = path.read_bytes().decode('utf-8', errors='replace')

    text = _clean_text(rtf_to_text(rtf_text))
    title = path.stem
    return _to_dict(title, '未知作者', [
        {'title': title, 'content': text, 'content_html': '<p>' + text.replace('\n', '<br>') + '</p>', 'order': 1}
    ], len(text))


def _extract_odt(path: Path) -> dict:
    from odf import text as odftext
    from odf.opendocument import load

    doc = load(str(path))
    title = path.stem
    try:
        title = str(doc.title or title)
    except Exception:
        pass

    paragraphs = doc.getElementsByType(odftext.P)
    lines = [p.firstChild.data if p.firstChild else '' for p in paragraphs]
    text = _clean_text('\n'.join(lines))

    return _to_dict(title, '未知作者', [
        {'title': title, 'content': text, 'content_html': '<p>' + text.replace('\n', '<br>') + '</p>', 'order': 1}
    ], len(text))


# ─── 旧版 DOC（微软 Word 97-2003）────────────────────────────

def _extract_doc(path: Path) -> dict:
    """用 antiword 提取 .doc 文本"""
    import subprocess

    try:
        result = subprocess.run(
            ['antiword', str(path)],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode != 0:
            raise ValueError('antiword 提取失败')
        text = _clean_text(result.stdout)
    except FileNotFoundError:
        raise ImportError('请安装 antiword: sudo apt install antiword（Linux），或使用 .docx 格式')
    except subprocess.TimeoutExpired:
        raise ValueError('DOC 文件太大，提取超时')

    if not text.strip():
        raise ValueError('DOC 无法提取文本内容')

    return _to_dict(path.stem, '未知作者', [
        {'title': path.stem, 'content': text, 'content_html': '<p>' + text.replace('\n', '<br>') + '</p>', 'order': 1}
    ], len(text))


# ─── 主入口 ─────────────────────────────────────────────────

EXTRACTORS = {
    '.epub': _extract_epub,
    '.pdf':  _extract_pdf,
    '.docx': _extract_docx,
    '.txt':  _extract_txt,
    '.rtf':  _extract_rtf,
    '.odt':  _extract_odt,
    '.mobi': _extract_mobi,
    '.doc':  _extract_doc,
}


def extract_text(filepath: str | Path) -> dict:
    """
    统一入口，自动根据扩展名分派到对应提取器。
    Returns:
        dict: {title, author, chapters, total_chars, total_pages}
    """
    path = Path(filepath)
    ext = path.suffix.lower()

    extractor = EXTRACTORS.get(ext)
    if not extractor:
        supported = ', '.join(k for k in EXTRACTORS if k != '.doc')
        raise ValueError(
            f'不支持的格式 "{ext}"。\n'
            f'支持的格式：{supported}，以及 .doc（需安装 antiword）'
        )

    logger.info(f'提取文本: {path.name} ({ext})')
    return extractor(path)

"""
EPUB 文本提取工具 v2
支持从 EPUB 文件中提取纯文本内容和结构化章节信息
"""

import logging
from pathlib import Path
from typing import Optional, List, Dict, Any

from bs4 import BeautifulSoup
from ebooklib import epub

logger = logging.getLogger(__name__)


def extract_text_from_epub(epub_path: str | Path, max_chars: Optional[int] = None) -> dict:
    """
    从 EPUB 文件提取文本内容
    
    Returns:
        dict: {
            'title': str,
            'author': str,
            'chapters': [
                {
                    'title': str,
                    'content': str,        # 纯文本
                    'content_html': str,    # 保留简单格式的HTML
                    'order': int
                }
            ],
            'total_chars': int,
            'total_pages': int  # 估算页数（按500字/页）
        }
    """
    epub_path = Path(epub_path)
    
    if not epub_path.exists():
        raise FileNotFoundError(f"EPUB 文件不存在: {epub_path}")
    
    try:
        book = epub.read_epub(str(epub_path))
    except Exception as e:
        raise ValueError(f"无法读取 EPUB 文件: {e}")
    
    # 提取元数据
    title = None
    author = None
    
    try:
        title_metadata = book.get_metadata('DC', 'title')
        if title_metadata and isinstance(title_metadata, list) and len(title_metadata) > 0:
            title = title_metadata[0][0] if isinstance(title_metadata[0], tuple) else str(title_metadata[0])
    except Exception:
        pass
    
    if not title:
        title = epub_path.stem.replace('.epub', '')
    
    try:
        author_metadata = book.get_metadata('DC', 'creator')
        if author_metadata and isinstance(author_metadata, list) and len(author_metadata) > 0:
            author = author_metadata[0][0] if isinstance(author_metadata[0], tuple) else str(author_metadata[0])
    except Exception:
        pass
    
    if not author:
        author = '未知作者'
    
    # 提取章节
    chapters: List[Dict[str, Any]] = []
    total_chars = 0
    
    # 尝试从 spine 顺序获取，保留顺序信息
    try:
        spine_items = list(book.get_spine())
        item_map = {item.id: item for item in book.get_items()}
    except Exception:
        spine_items = []
        item_map = {}
    
    chapter_count = 0
    for idx, (item_id, _) in enumerate(spine_items):
        try:
            item = item_map.get(item_id)
            if not item or item.get_type() != 9:  # type 9 = EpubHtml
                continue
            
            content = item.get_content()
            if not content:
                continue
            
            soup = BeautifulSoup(content, 'html.parser')
            
            # 移除脚本和样式
            for tag in soup.find_all(['script', 'style', 'nav', 'footer', 'header']):
                tag.decompose()
            
            # 获取章节标题
            chapter_title = None
            for tag_name in ['h1', 'h2', 'h3']:
                h_tag = soup.find(tag_name)
                if h_tag:
                    text = h_tag.get_text(strip=True)
                    if text and len(text) > 0 and len(text) < 200:
                        chapter_title = text
                        break
            
            # 提取纯文本
            text = soup.get_text(separator='\n', strip=True)
            text = '\n'.join(line.strip() for line in text.split('\n') if line.strip())
            
            if len(text) < 100:
                continue
            
            chapter_count += 1
            
            # 清理后的 HTML（保留段落结构）
            html_soup = BeautifulSoup(content, 'html.parser')
            for tag in html_soup.find_all(['script', 'style', 'nav']):
                tag.decompose()
            # 简化标签
            for tag in html_soup.find_all(['h1', 'h2', 'h3', 'h4']):
                tag.name = 'strong'
            for tag in html_soup.find_all(['em', 'i']):
                tag.name = 'em'
            content_html = str(html_soup)
            
            total_chars += len(text)
            
            chapters.append({
                'title': chapter_title or f'第{chapter_count}章',
                'content': text,
                'content_html': content_html,
                'order': chapter_count
            })
            
        except Exception as e:
            logger.debug(f"处理章节时出错: {e}")
            continue
    
    # 如果 spine 顺序获取不到，用备用方式
    if not chapters:
        for item in book.get_items():
            try:
                if item.get_type() != 9:
                    continue
                
                content = item.get_content()
                if not content:
                    continue
                
                soup = BeautifulSoup(content, 'html.parser')
                for tag in soup.find_all(['script', 'style']):
                    tag.decompose()
                
                chapter_title = None
                for tag_name in ['h1', 'h2', 'h3']:
                    h_tag = soup.find(tag_name)
                    if h_tag:
                        text = h_tag.get_text(strip=True)
                        if text and len(text) > 0:
                            chapter_title = text
                            break
                
                text = soup.get_text(separator='\n', strip=True)
                text = '\n'.join(line.strip() for line in text.split('\n') if line.strip())
                
                if len(text) < 100:
                    continue
                
                chapter_count += 1
                
                html_soup = BeautifulSoup(content, 'html.parser')
                for tag in html_soup.find_all(['script', 'style', 'nav']):
                    tag.decompose()
                for tag in html_soup.find_all(['h1', 'h2', 'h3', 'h4']):
                    tag.name = 'strong'
                content_html = str(html_soup)
                
                total_chars += len(text)
                
                chapters.append({
                    'title': chapter_title or f'第{chapter_count}节',
                    'content': text,
                    'content_html': content_html,
                    'order': chapter_count
                })
            except Exception:
                continue
    
    # 估算页数（按500字/页）
    total_pages = max(1, total_chars // 500)
    
    return {
        'title': str(title),
        'author': str(author),
        'chapters': chapters,
        'total_chars': total_chars,
        'total_pages': total_pages
    }

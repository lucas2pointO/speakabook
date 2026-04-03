#!/usr/bin/env python3
"""
独立音频生成脚本 - 由 app.py 后台调用
接收 JSON 参数，避免 asyncio 线程冲突问题
"""

import sys
import json
import asyncio
import edge_tts
from pathlib import Path


async def generate_audio(task_id: str, chunks: list, voice: str, speed: float, output_path: str, state_file: str):
    """生成音频并写入文件"""
    rate_str = '+0%' if abs(speed - 1.0) < 0.01 else (
        f'+{int((speed - 1) * 100)}%' if speed > 1.0 else f'{int((speed - 1) * 100)}%'
    )
    
    Communicate = edge_tts.Communicate
    total = len(chunks)
    all_data = b''
    
    for i, chunk in enumerate(chunks):
        c = Communicate(chunk, voice, rate=rate_str)
        data = b''
        async for msg in c.stream():
            if msg['type'] == 'audio':
                data += msg['data']
        all_data += data
        
        # 更新进度
        progress = int((i + 1) / total * 100)
        try:
            with open(state_file, 'w') as f:
                json.dump({'status': 'processing', 'progress': progress}, f)
        except Exception:
            pass
    
    # 写入最终文件
    with open(output_path, 'wb') as f:
        f.write(all_data)
    
    # 更新状态为完成
    try:
        with open(state_file, 'w') as f:
            json.dump({'status': 'done', 'progress': 100, 'size': len(all_data)}, f)
    except Exception:
        pass
    
    return len(all_data)


def main():
    if len(sys.argv) < 2:
        print("Usage: generate_worker.py <params_json>")
        sys.exit(1)
    
    try:
        params = json.loads(sys.argv[1])
    except Exception as e:
        print(f"JSON parse error: {e}")
        sys.exit(1)
    
    task_id = params['task_id']
    chunks = params['chunks']
    voice = params['voice']
    speed = params['speed']
    output_path = params['output_path']
    state_file = params['state_file']
    
    try:
        # 运行异步生成
        result = asyncio.run(generate_audio(task_id, chunks, voice, speed, output_path, state_file))
        print(f"SUCCESS: Generated {result} bytes")
        sys.exit(0)
    except Exception as e:
        try:
            with open(state_file, 'w') as f:
                json.dump({'status': 'error', 'error': str(e)}, f)
        except Exception:
            pass
        print(f"ERROR: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()

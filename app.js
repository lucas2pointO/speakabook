/* EPUB 转语音 - 前端逻辑 v3 */
/* 回到稳定版本：保留 cleanContent(content过滤) 和书籍信息2列 */

let bookData = null, currentChapterIdx = 0, currentParaIdx = 0, currentMode = 'full';
let pollInterval = null, audioSpeed = 1, fontSize = 15;
let taskHistory = [], chaptersForExport = [];

/* ---- 流式播放状态 ---- */
let isStreaming = false;       // 是否在连续播放模式
let isPaused = false;          // 是否已暂停
let streamParas = [];          // 当前章节所有段落文本
let streamQueue = [];          // 播放队列 [{text, paraIdx, isTitle}]
let currentQueueIdx = 0;       // 当前播放到队列第几项（从0开始）
let playingParaIdx = -1;      // 当前正在朗读的段落索引（用于 ◀▶ 导航）
let currentAudio = null;       // 当前 Audio 对象
let testAudioEl = null;        // 全局追踪试听音频，防止朗读抢占后 onended 卡死
let prefetchCache = {};        // text -> {blob, url}
let prefetchingText = null;    // 正在预取哪一段
let abortController = null;     // 用于取消预取

async function init() {
    await loadVoices();
    bindEvents();
}

async function loadVoices() {
    try {
        const r = await fetch('/api/voices');
        const v = await r.json();
        document.getElementById('voiceSelect').innerHTML = v.map(x => `<option value="${x.value}">${x.label}</option>`).join('');
    } catch (e) { console.error(e); }
}

function detectLanguage(chapters) {
    const s = chapters.slice(0, 3).map(c => c.content).join('');
    const cc = (s.match(/[\u4e00-\u9fff]/g) || []).length;
    const ratio = cc / Math.max(s.length, 1);
    if (ratio > 0.3) return 'zh';
    if (ratio > 0.05) return 'mixed';
    return 'en';
}

function getDefaultVoice(lang) {
    if (lang === 'zh') return 'zh-CN-XiaoxiaoNeural';
    if (lang === 'en') return 'en-US-AriaNeural';
    return 'zh-CN-XiaoxiaoNeural';
}

function getLangBadge(lang) {
    if (lang === 'zh') return { cls: 'zh', icon: '🇨🇳', text: '中文书' };
    if (lang === 'en') return { cls: 'en', icon: '🇬🇧', text: '英文书' };
    return { cls: 'mixed', icon: '🌐', text: '双语' };
}

async function uploadFile(file) {
    showAlert('uploadAlert', '', '');
    const fd = new FormData();
    fd.append('file', file);
    try {
        const r = await fetch('/api/upload', { method: 'POST', body: fd });
        const d = await r.json();
        if (!r.ok) { showAlert('uploadAlert', d.error || '上传失败', 'error'); return; }
        bookData = d;
        showBookUI();
    } catch (e) { showAlert('uploadAlert', '上传失败: ' + e.message, 'error'); }
}

function showBookUI() {
    document.getElementById('uploadPage').style.display = 'none';
    document.getElementById('mainLayout').style.display = 'flex';

    const d = bookData;
    document.getElementById('infoTitle').textContent = d.title;
    document.getElementById('infoAuthor').textContent = d.author;
    document.getElementById('infoChapters').textContent = d.chapters.length;
    document.getElementById('infoPages').textContent = formatNum(d.total_chars);

    const lang = detectLanguage(d.chapters);
    const b = getLangBadge(lang);
    const lb = document.getElementById('langBadge');
    lb.style.display = 'inline-flex';
    lb.className = 'lang-badge ' + b.cls;
    document.getElementById('langIcon').textContent = b.icon;
    document.getElementById('langText').textContent = b.text;
    document.getElementById('voiceSelect').value = getDefaultVoice(lang);

    chaptersForExport = d.chapters;
    const visible = d.chapters.filter(c => c.content.length >= 100);
    const hasFilter = visible.length < d.chapters.length;

    const list = document.getElementById('chapterList');
    list.innerHTML = visible.map((ch, i) => {
        const oi = d.chapters.indexOf(ch);
        const tt = ch.title.length > 34 ? ch.title.slice(0, 34) + '...' : ch.title;
        return `<div class="toc-item${i === 0 ? ' active' : ''}" data-idx="${oi}" onclick="showChapter(${oi})">
            <div class="toc-num">${ch.order}</div>
            <div class="toc-title" title="${escHtml(ch.title)}">${escHtml(tt)}</div>
            <div class="toc-chars">${Math.round(ch.content.length / 100) / 10}k</div>
        </div>`;
    }).join('');

    document.getElementById('tocCount').textContent = `${visible.length}${hasFilter ? '/' + d.chapters.length : ''}章`;

    const fromCh = document.getElementById('fromChapter');
    const toCh = document.getElementById('toChapter');
    fromCh.innerHTML = d.chapters.map((ch, i) => `<option value="${i + 1}">${i + 1}. ${escHtml(ch.title.slice(0, 30))}</option>`).join('');
    toCh.innerHTML = d.chapters.map((ch, i) => `<option value="${i + 1}"${i === d.chapters.length - 1 ? ' selected' : ''}>${i + 1}. ${escHtml(ch.title.slice(0, 30))}</option>`).join('');
    document.getElementById('fromPage').max = d.total_pages;
    document.getElementById('toPage').max = d.total_pages;

    updateRangeInfo();
    showChapter(0);
}

function showChapter(idx) {
    if (!bookData) return;
    stopStream();
    currentChapterIdx = idx;
    currentParaIdx = 0;
    playingParaIdx = -1;
    const ch = bookData.chapters[idx];

    document.querySelectorAll('.toc-item').forEach(el => el.classList.toggle('active', parseInt(el.dataset.idx) === idx));
    document.getElementById('readerTitle').textContent = ch.title;
    document.getElementById('playerChapter').textContent = ch.title;

    // 解析内容
    streamParas = ch.content.split(/\n+/).filter(p => p.trim().length > 10);

    const reader = document.getElementById('readerContent');
    reader.innerHTML = streamParas.map((p, i) => {
        return `<div class="para" data-idx="${i}" onclick="playPara(${i})">${formatText(p)}</div>`;
    }).join('');

    reader.style.fontSize = fontSize + 'px';
    updatePlayerSentence(streamParas[0] ? streamParas[0].slice(0, 80) + (streamParas[0].length > 80 ? '...' : '') : '—');
    updateNavButtons(streamParas.length);
    document.getElementById('playerProgressFill').style.width = '0%';
    resetPlayBtn();
}

function formatText(text) {
    return escHtml(text)
        .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.+?)\*/g, '<em>$1</em>');
}

function escHtml(str) {
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/* ============================================================
   播放引擎 — 核心设计
   - streamQueue: 完整播放队列，包含标题+所有段落
   - currentQueueIdx: 当前播放到第几项（索引，不是shift）
   - isStreaming: 是否连续播放模式
   - isPaused: 是否已暂停
   ============================================================ */

function resetPlayBtn() {
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '▶';
// onclick 由 addEventListener 统一处理
}

function setPauseBtn() {
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '⏸';
// onclick 由 addEventListener 统一处理
}

/* 试听按钮：播放中时禁用，并重置文字 */
function setTestVoiceButton() {
    const btn = document.getElementById('testVoiceBtn');
    if (!btn) return;
    // 只管禁用状态，不管文字（文字由 testVoice / resetBtn 自行管理）
    btn.disabled = isStreaming && !isPaused;
    btn.innerHTML = '🔊 试听当前声音';
}

function highlightPara(idx) {
    document.querySelectorAll('.para').forEach(el => el.classList.remove('playing'));
    const el = document.querySelector(`.para[data-idx="${idx}"]`);
    if (el) {
        el.classList.add('playing');
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
}

function highlightCurrentQueueItem() {
    if (currentQueueIdx < 0 || currentQueueIdx >= streamQueue.length) return;
    const item = streamQueue[currentQueueIdx];
    if (item.isTitle) {
        document.querySelectorAll('.para').forEach(el => el.classList.remove('playing'));
    } else {
        highlightPara(item.paraIdx);
    }
}

/* 构建队列：从指定段落索引开始，包括标题 */
function buildQueue(fromParaIdx) {
    const ch = bookData.chapters[currentChapterIdx];
    streamQueue = [{ text: ch.title, paraIdx: -1, isTitle: true }];
    for (let i = fromParaIdx; i < streamParas.length; i++) {
        streamQueue.push({ text: streamParas[i], paraIdx: i, isTitle: false });
    }
    currentQueueIdx = 0;
}

/* 点击主播放按钮 — 直接看音频真实状态，不管任何标志 */
function onMainPlayClick() {
    if (!bookData) return;

    if (!currentAudio) {
        // 没有任何音频对象 → 全新开始
        startStream();
        return;
    }

    if (!currentAudio.paused) {
        // 音频正在播放 → 暂停
        doPause();
    } else {
        // 音频已暂停 → 继续
        doResume();
    }
}

/* 直接暂停，不管任何状态 */
function doPause() {
    if (currentAudio) {
        currentAudio.pause();
    }
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '▶';
// onclick 由 addEventListener 统一处理
    isPaused = true;
    updateNavButtons(streamParas.length); // 暂停时也刷新导航按钮状态
    setTestVoiceButton();
}

/* 直接继续，不管任何状态 */
function doResume() {
    if (currentAudio) {
        currentAudio.play();
    }
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '⏸';
// onclick 由 addEventListener 统一处理
    isPaused = false;
    updateNavButtons(streamParas.length); // 继续时也刷新导航按钮状态
    setTestVoiceButton();
}

/* 开始连续播放 */
function startStream() {
    if (!bookData || !streamParas.length) return;
    isStreaming = true;
    isPaused = false;
    setTestVoiceButton();

    if (streamQueue.length === 0 || currentQueueIdx >= streamQueue.length) {
        buildQueue(currentParaIdx);
    }

    playCurrentQueueItem();
}

/* 暂停 */
function pauseStream() {
    if (!isStreaming || isPaused) return;
    isPaused = true;
    if (currentAudio) currentAudio.pause();
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '▶';
// onclick 由 addEventListener 统一处理
}

/* 继续 */
function resumeStream() {
    if (!isStreaming || !isPaused) return;
    isPaused = false;
    if (currentAudio) currentAudio.play();
    const playBtn = document.getElementById('playBtn');
    playBtn.textContent = '⏸';
// onclick 由 addEventListener 统一处理
}

/* 停止 */
function stopStream() {
    if (!isStreaming) return;
    isStreaming = false;
    isPaused = false;
    streamQueue = [];
    currentQueueIdx = 0;
    playingParaIdx = -1;
    setTestVoiceButton();
    if (currentAudio) {
        // 标记为已停止，防止旧的 onended 触发后推进队列
        currentAudio._ended = true;
        currentAudio.onended = null;
        currentAudio.pause();
        currentAudio = null;
    }
    // 强制停止试听音频，防止残留 onended 触发
    if (testAudioEl) {
        testAudioEl.pause();
        testAudioEl.src = '';
        testAudioEl.onended = null;
        testAudioEl = null;
    }
    if (abortController) { abortController.abort(); abortController = null; }
    prefetchingText = null;
    resetPlayBtn();
    document.getElementById('playerLoading').classList.remove('active');
    document.getElementById('playerProgressFill').style.width = '0%';
    // 重置 test voice 按钮，防止被朗读中断后卡住
    const testBtn = document.getElementById('testVoiceBtn');
    if (testBtn) {
        testBtn.disabled = false;
    }
}

/* 播放队列中当前项 */
function playCurrentQueueItem() {
    if (!isStreaming || isPaused) return;
    if (currentQueueIdx >= streamQueue.length) {
        isStreaming = false;
        resetPlayBtn();
        setLoading(false);
        document.getElementById('playerProgressFill').style.width = '100%';
        return;
    }

    const item = streamQueue[currentQueueIdx];
    highlightCurrentQueueItem();
    // 更新 playingParaIdx（用于 ◀▶ 导航）
    if (!item.isTitle) playingParaIdx = item.paraIdx;
    updateNavButtons(streamParas.length); // 刷新 ◀▶ 按钮
    updatePlayerSentence(item.text.slice(0, 80) + (item.text.length > 80 ? '...' : ''));

    const voice = document.getElementById('voiceSelect').value;
    const speed = audioSpeed;

    const cached = prefetchCache[item.text];
    const promise = cached
        ? Promise.resolve(cached.url)
        : fetchAudio(item.text, voice, speed);

    // 缓存命中时直接播放，不触发 loading 状态
    if (cached) {
        if (!isStreaming) return;
        playAudioBlob(cached.url, item);
        return;
    }

    // 未缓存时才显示 loading
    setLoading(true);
    promise.then(url => {
        if (!isStreaming) return;
        playAudioBlob(url, item);
    }).catch(err => {
        if (err.name === 'AbortError') return;
        setLoading(false);
        isStreaming = false;
        resetPlayBtn();
    });
}

function playAudioBlob(url, item) {
    // 播放主音频前，强制停止试听音频，防止残留 onended 永不触发
    if (testAudioEl) {
        testAudioEl.pause();
        testAudioEl.src = '';
        testAudioEl.onended = null;
        testAudioEl = null;
        // 立即恢复试听按钮
        const testBtn = document.getElementById('testVoiceBtn');
        if (testBtn) {
            testBtn.disabled = isStreaming && !isPaused ? true : false;
        testBtn.innerHTML = '🔊 试听当前声音';
        }
    }

    if (currentAudio) {
        currentAudio._ended = true;
        currentAudio.onended = null;
        currentAudio.pause();
        currentAudio = null;
    }

    const audio = new Audio(url);
    audio._ended = false;
    currentAudio = audio;
    audio.playbackRate = audioSpeed;

    const progressFill = document.getElementById('playerProgressFill');
    let animFrame = null;

    const updateProgress = () => {
        if (!currentAudio || currentAudio !== audio) return;
        const pct = Math.min((currentAudio.currentTime / audio.duration) * 100, 100);
        progressFill.style.width = (pct || 0) + '%';
        if (!currentAudio.paused) animFrame = requestAnimationFrame(updateProgress);
    };

    // onplay 在首次播放和暂停后恢复时都会触发
    audio.onplay = () => {
        if (animFrame) cancelAnimationFrame(animFrame);
        animFrame = requestAnimationFrame(updateProgress);
    };

    audio.onloadedmetadata = () => {
        // 如果用户已经暂停，不自动播放，但仍然要更新 UI 状态
        if (isPaused) {
            setLoading(false);
            const playBtn = document.getElementById('playBtn');
            playBtn.textContent = '▶';
            return;
        }
        // audio.play() 可能被浏览器自动播放策略拦截，加上 catch 兜底
        audio.play().catch(() => {
            setLoading(false);
            const playBtn = document.getElementById('playBtn');
            playBtn.textContent = '▶';
        });
        // 音频开始播放，清除播放器加载状态
        setLoading(false);
        // 更新 playingParaIdx（用于 ◀▶ 导航基准）
        if (!item.isTitle) playingParaIdx = item.paraIdx;
        updateNavButtons(streamParas.length);
        setPauseBtn();
        prefetchNext();
    };

    audio.onended = () => {
        if (animFrame) cancelAnimationFrame(animFrame);
        progressFill.style.width = '100%';
        // 如果 audio 已被停止，不推进
        if (audio._ended) { setLoading(false); return; }
        // 暂停状态不推进
        if (isPaused) { setLoading(false); return; }
        // 正常播完，推进队列
        currentQueueIdx++;
        setLoading(false);
        playCurrentQueueItem();
    };

    audio.onerror = () => {
        if (animFrame) cancelAnimationFrame(animFrame);
        setLoading(false);
        isStreaming = false;
        resetPlayBtn();
    };
}

async function fetchAudio(text, voice, speed, signal) {
    const resp = await fetch('/api/voices/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice, text, speed }),
        signal
    });
    if (!resp.ok) throw new Error('加载失败');
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    prefetchCache[text] = { blob, url };
    return url;
}

/* 预取队列中下一个未缓存的段落 */
function prefetchNext() {
    if (!isStreaming || isPaused) return;
    const nextItem = streamQueue.find(q => !q.isTitle && !prefetchCache[q.text]);
    if (!nextItem || prefetchingText === nextItem.text) return;
    prefetchingText = nextItem.text;

    const voice = document.getElementById('voiceSelect').value;
    const speed = audioSpeed;
    const controller = new AbortController();
    abortController = controller;

    fetchAudio(nextItem.text, voice, speed, controller.signal).then(() => {
        prefetchingText = null;
        prefetchNext();
    }).catch(() => { prefetchingText = null; });
}

/* 点击正文段落：从该段落开始连续播放 */
async function playPara(paraIdx) {
    if (!bookData) return;
    if (paraIdx < -1 || paraIdx >= streamParas.length) return; // 允许 paraIdx = -1 代表播放标题

    stopStream();

    isStreaming = true;
    isPaused = false;
    currentParaIdx = Math.max(0, paraIdx); // 保持基础索引为0（避免其他逻辑报错）
    playingParaIdx = paraIdx;

    buildQueue(currentParaIdx);
    
    if (paraIdx === -1) {
        currentQueueIdx = 0; // 播放标题
        highlightCurrentQueueItem();
        updatePlayerSentence(streamQueue[0].text.slice(0, 80) + (streamQueue[0].text.length > 80 ? '...' : ''));
    } else {
        currentQueueIdx = 1; // 跳过标题，直接从段落开始
        highlightPara(paraIdx);
        updatePlayerSentence(streamParas[paraIdx].slice(0, 80) + (streamParas[paraIdx].length > 80 ? '...' : ''));
    }
    
    setLoading(true);

    const voice = document.getElementById('voiceSelect').value;
    const speed = audioSpeed;

    try {
        const textToPlay = paraIdx === -1 ? streamQueue[0].text : streamParas[paraIdx];
        const url = await fetchAudio(textToPlay, voice, speed);
        playAudioBlob(url, streamQueue[currentQueueIdx]);
    } catch (err) {
        if (err.name !== 'AbortError') {
            setLoading(false);
            resetPlayBtn();
        }
    }

    updateNavButtons(streamParas.length);
}

function setLoading(on) {
    const loading = document.getElementById('playerLoading');
    const playBtn = document.getElementById('playBtn');
    if (on) {
        // 流式播放时不显示播放器加载提示（只用于试听等一次性操作）
        if (!isStreaming) loading.classList.add('active');
        playBtn.textContent = '⏳';
    } else {
        loading.classList.remove('active');
        if (!isStreaming) resetPlayBtn();
        setTestVoiceButton();
    }
}
function updatePlayerSentence(text) {
    document.getElementById('playerSentence').textContent = text || '—';
}

function updateNavButtons(totalParas) {
    let isAtStart = false;
    if (isStreaming) {
        isAtStart = (currentQueueIdx <= 0); // 正在播放时，只要不处于0号位(标题)，就允许往前
    } else {
        isAtStart = (playingParaIdx <= -1); // 暂停/停止状态时，看是否已经处于最顶端
    }
    document.getElementById('prevParaBtn').disabled = isAtStart;
    
    const currentPara = playingParaIdx >= 0 ? playingParaIdx : currentParaIdx;
    document.getElementById('nextParaBtn').disabled = currentPara >= totalParas - 1;
}

function prevPara() {
    const base = playingParaIdx >= 0 ? playingParaIdx : currentParaIdx;
    if (base >= 0) playPara(base - 1); // paraIdx 为 0 时减 1 等于 -1（跳转到标题）
}

function nextPara() {
    const base = playingParaIdx >= 0 ? playingParaIdx : currentParaIdx;
    if (base < streamParas.length - 1) playPara(base + 1);
}

function setMode(mode) {
    currentMode = mode;
    document.querySelectorAll('.mode-tab').forEach(el => el.classList.toggle('active', el.dataset.mode === mode));
    document.querySelectorAll('.range-section').forEach(el => el.classList.toggle('active', el.id === 'section-' + mode));
    updateRangeInfo();
}

function calcDuration(chars, speed) {
    const minutes = chars / 450 / speed;
    if (minutes < 60) return Math.round(minutes) + '分钟';
    const h = Math.floor(minutes / 60);
    const m = Math.round(minutes % 60);
    return m > 0 ? `${h}小时${m}分钟` : `${h}小时`;
}

function updateRangeInfo() {
    if (!bookData) return;
    const chapters = chaptersForExport;
    const speed = parseFloat(document.getElementById('speedRange')?.value || 1);
    if (currentMode === 'full') {
        const totalChars = chapters.reduce((s, c) => s + c.content.length, 0);
        document.getElementById('rangeFullDesc').textContent = `全书 (${chapters.length}章)`;
        document.getElementById('rangeChapterCount').textContent = chapters.length;
        document.getElementById('rangeCharCount').textContent = formatNum(totalChars);
        document.getElementById('rangeDuration').textContent = calcDuration(totalChars, speed);
    } else if (currentMode === 'chapters') {
        const from = parseInt(document.getElementById('fromChapter').value);
        const to = parseInt(document.getElementById('toChapter').value);
        const sel = chapters.slice(from - 1, to);
        const chars = sel.reduce((s, c) => s + c.content.length, 0);
        document.getElementById('chRangeDesc').textContent = `第${from}章 - 第${to}章 (${sel.length}章)`;
        document.getElementById('chDuration').textContent = calcDuration(chars, speed);
    } else if (currentMode === 'pages') {
        const from = parseInt(document.getElementById('fromPage').value) || 1;
        const to = parseInt(document.getElementById('toPage').value) || Math.min(from + 9, bookData.total_pages);
        const pages = Math.max(0, to - from + 1);
        const chars = pages * 500;
        document.getElementById('pageRangeDesc').textContent = `第${from}页 - 第${to}页 (${pages}页)`;
        document.getElementById('pageDuration').textContent = calcDuration(chars, speed);
    }
}

async function generateAudio() {
    if (!bookData) { showAlert('alertArea', '请先上传文件', 'error'); return; }
    const voice = document.getElementById('voiceSelect').value;
    const speed = parseFloat(document.getElementById('speedRange').value);
    const btn = document.getElementById('generateBtn');
    const btnText = document.getElementById('generateBtnText');
    const progressArea = document.getElementById('progressArea');

    btn.disabled = true;
    btnText.textContent = '生成中...';
    progressArea.classList.add('active');
    document.getElementById('progressFill').style.width = '0%';
    document.getElementById('progressText').textContent = '正在启动...';
    document.getElementById('progressPct').textContent = '0%';

    const payload = { filename: bookData.filename, voice, speed, mode: currentMode };
    if (currentMode === 'chapters') {
        payload.from_chapter = parseInt(document.getElementById('fromChapter').value);
        payload.to_chapter = parseInt(document.getElementById('toChapter').value);
    } else if (currentMode === 'pages') {
        payload.from_page = parseInt(document.getElementById('fromPage').value) || 1;
        payload.to_page = parseInt(document.getElementById('toPage').value) || 10;
    }

    try {
        const resp = await fetch('/api/generate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || '启动失败');
        if (pollInterval) clearInterval(pollInterval);
        pollInterval = setInterval(() => pollTask(data.task_id), 1500);
    } catch (e) {
        showAlert('alertArea', '生成失败: ' + e.message, 'error');
        finishGenerate();
    }
}

async function pollTask(taskId) {
    try {
        const resp = await fetch(`/api/task/${taskId}`);
        const data = await resp.json();
        document.getElementById('progressFill').style.width = data.progress + '%';
        document.getElementById('progressPct').textContent = data.progress + '%';
        document.getElementById('progressText').textContent = data.progress < 100 ? `生成中... ${data.progress}%` : '完成！';

        if (data.status === 'done') {
            clearInterval(pollInterval);
            pollInterval = null;
            const dlResp = await fetch(`/api/download/${taskId}`);
            if (dlResp.ok) {
                const blob = await dlResp.blob();
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = (bookData.title || 'audio') + '.mp3';
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                URL.revokeObjectURL(url);
                addToHistory(taskId, data.result.range_desc || '全书', data.result.size || 0);
                showAlert('alertArea', '音频生成成功！', 'success');
            }
            finishGenerate();
        } else if (data.status === 'error') {
            clearInterval(pollInterval);
            pollInterval = null;
            showAlert('alertArea', '生成失败: ' + data.error, 'error');
            finishGenerate();
        }
    } catch (e) {
        console.error('轮询失败:', e);
        // 网络错误/服务器重启时停止无限轮询
        clearInterval(pollInterval);
        pollInterval = null;
        showAlert('alertArea', '连接中断，请刷新页面重试', 'error');
        finishGenerate();
    }
}

function finishGenerate() {
    const btn = document.getElementById('generateBtn');
    const btnText = document.getElementById('generateBtnText');
    btn.disabled = false;
    btnText.textContent = '生成音频';
    setTimeout(() => { document.getElementById('progressArea').classList.remove('active'); }, 4000);
}

function addToHistory(taskId, rangeDesc, size) {
    taskHistory.unshift({ taskId, rangeDesc, size, time: new Date(), title: bookData.title });
    if (taskHistory.length > 10) taskHistory.pop();
    renderHistory();
}

function renderHistory() {
    const card = document.getElementById('historyCard');
    const list = document.getElementById('historyList');
    if (!taskHistory.length) { card.style.display = 'none'; return; }
    card.style.display = 'block';
    list.innerHTML = taskHistory.map(h => `
        <div class="history-item">
            <div class="history-info">
                <div class="history-range">${h.rangeDesc}</div>
                <div class="history-meta">${h.title} · ${formatSize(h.size)} · ${formatTime(h.time)}</div>
            </div>
            <button class="history-download" onclick="redownload('${h.taskId}')">下载</button>
        </div>
    `).join('');
}

async function redownload(taskId) {
    const resp = await fetch(`/api/download/${taskId}`);
    if (!resp.ok) return;
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = (bookData ? bookData.title : 'audio') + '.mp3';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

async function testVoice() {
    const btn = document.getElementById('testVoiceBtn');
    const voice = document.getElementById('voiceSelect').value;
    const speed = parseFloat(document.getElementById('speedRange').value);
    const text = voice.startsWith('en-')
        ? 'Hello, this is a test of the English voice.'
        : '你好，这是一段测试语音，你可以听听这个声音是否适合你。';

    // 停止上一次试听（如果还在播放）
    if (testAudioEl) {
        testAudioEl.pause();
        testAudioEl.src = '';
        testAudioEl.onended = null;
        testAudioEl = null;
    }
    // 停止主音频，避免竞争
    if (currentAudio) {
        currentAudio.pause();
        currentAudio = null;
    }

    btn.disabled = true;
    btn.innerHTML = '🔊 试听当前声音';

    function resetBtn() {
        if (testAudioEl) {
            testAudioEl.pause();
            testAudioEl.src = '';
            testAudioEl.onended = null;
            testAudioEl = null;
        }
        // 只有在朗读进行中（且未暂停）时才禁用试听按钮
        btn.disabled = !!(isStreaming && !isPaused);
        btn.innerHTML = '🔊 试听当前声音';
    }

    try {
        // 8秒强制超时，防止 fetch 永远挂起
        const controller = new AbortController();
        const timeoutHandle = setTimeout(() => controller.abort(), 8000);
        const resp = await fetch('/api/voices/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ voice, speed, text }),
            signal: controller.signal
        });
        clearTimeout(timeoutHandle);
        if (!resp.ok) throw new Error('测试失败');
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        testAudioEl = audio;          // 全局追踪
        audio.playbackRate = speed;
        audio.onended = () => { resetBtn(); };
        audio.onerror = () => { resetBtn(); };
        // 捕获自动播放策略拦截（浏览器限制）
        audio.play().catch(() => {
            resetBtn();
            showAlert('alertArea', '播放失败，请检查浏览器音频设置', 'error');
        });
    } catch (e) {
        if (e.name === 'AbortError') {
            showAlert('alertArea', '请求超时，请稍后重试', 'error');
        } else {
            showAlert('alertArea', '测试失败: ' + e.message, 'error');
        }
        resetBtn();
    }
}

function showAlert(areaId, msg, type) {
    const el = document.getElementById(areaId);
    if (!msg) { el.innerHTML = ''; return; }
    el.innerHTML = `<div class="alert alert-${type}">${msg}</div>`;
    if (type === 'success') setTimeout(() => { el.innerHTML = ''; }, 4000);
}

function formatNum(n) {
    if (n >= 10000) return (n / 10000).toFixed(1) + '万';
    return n.toLocaleString();
}

function formatSize(bytes) {
    if (!bytes) return '-';
    if (bytes > 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + 'MB';
    return Math.round(bytes / 1024) + 'KB';
}

function formatTime(date) {
    const diff = (new Date() - date) / 1000;
    if (diff < 60) return '刚刚';
    if (diff < 3600) return Math.round(diff / 60) + '分钟前';
    if (diff < 86400) return Math.round(diff / 3600) + '小时前';
    return date.toLocaleDateString('zh-CN');
}

function bindEvents() {
    // 上传
    document.getElementById('uploadZone').addEventListener('click', () => document.getElementById('fileInput').click());
    document.getElementById('fileInput').addEventListener('change', e => { if (e.target.files[0]) uploadFile(e.target.files[0]); });
    document.getElementById('uploadZone').addEventListener('dragover', e => { e.preventDefault(); e.currentTarget.classList.add('dragover'); });
    document.getElementById('uploadZone').addEventListener('dragleave', e => { e.currentTarget.classList.remove('dragover'); });
    document.getElementById('uploadZone').addEventListener('drop', e => { e.preventDefault(); e.currentTarget.classList.remove('dragover'); if (e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]); });

    // 重新上传
    document.querySelector('.reupload-btn').addEventListener('click', () => document.getElementById('reuploadInput').click());
    document.getElementById('reuploadInput').addEventListener('change', e => { if (e.target.files[0]) uploadFile(e.target.files[0]); });

    // 播放控制
    document.getElementById('playBtn').addEventListener('click', onMainPlayClick);
    document.getElementById('prevParaBtn').addEventListener('click', prevPara);
    document.getElementById('nextParaBtn').addEventListener('click', nextPara);

    // 字体大小
    document.getElementById('fontSizeBtn').addEventListener('click', () => {
        fontSize = fontSize >= 20 ? 13 : fontSize + 1;
        document.getElementById('readerContent').style.fontSize = fontSize + 'px';
    });

    // 语速变化时同步更新时长，并实时应用到正在播放的音频
    document.getElementById('speedRange').addEventListener('input', e => {
        const newSpeed = parseFloat(e.target.value);
        document.getElementById('speedDisplay').textContent = newSpeed.toFixed(1) + 'x';
        audioSpeed = newSpeed;
        // 实时应用到当前播放的音频
        if (currentAudio) currentAudio.playbackRate = newSpeed;
        updateRangeInfo();
    });

    // 试听按钮
    document.getElementById('testVoiceBtn').addEventListener('click', testVoice);

    // 语音切换时：如果正在播放，立即用新语音重新获取并播放当前段落
    document.getElementById('voiceSelect').addEventListener('change', e => {
        // 清空后续段落的预加载缓存，并中断当前的预加载请求
        prefetchCache = {};
        if (abortController) {
            abortController.abort();
            abortController = null;
            prefetchingText = null;
        }
        
        if (!isStreaming || isPaused) return;
        const newVoice = e.target.value;
        const item = streamQueue[currentQueueIdx];
        if (!item) return;
        
        // 停止当前音频，重新获取新语音
        if (currentAudio) {
            currentAudio._ended = true;
            currentAudio.onended = null;
            currentAudio.pause();
            currentAudio = null;
        }
        setLoading(true);
        fetchAudio(item.text, newVoice, audioSpeed).then(url => {
            playAudioBlob(url, item);
        }).catch(() => { setLoading(false); resetPlayBtn(); });
    });

    // 范围变化
    ['fromChapter', 'toChapter', 'fromPage', 'toPage'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('change', updateRangeInfo);
    });
}

init();

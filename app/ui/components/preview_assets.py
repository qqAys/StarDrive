import json

TEXT_LINE_LAYOUT_JS = r"""function syncTextLines(root) {
    const code = root?.querySelector('code');
    const lines = [...(root?.querySelectorAll('.stardrive-text-line') || [])];
    if (!code || !lines.length) return;
    // Highlight spans can wrap differently from the plain mirror. Derive each
    // logical line's height from the intact source instead of wrapping it twice.
    const text = code.textContent, walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
    const nodes = []; let node;
    while ((node = walker.nextNode())) nodes.push(node);
    const style = getComputedStyle(code), box = code.getBoundingClientRect();
    const bottom = box.bottom - parseFloat(style.paddingBottom);
    let offset = 0, nodeIndex = 0, consumed = 0, glyphInset = 0;
    const tops = text.split('\n').map((line, i) => {
        while (nodeIndex < nodes.length - 1 && offset >= consumed + nodes[nodeIndex].length) {
            consumed += nodes[nodeIndex++].length;
        }
        const range = document.createRange(), current = nodes[nodeIndex];
        let top = box.top + parseFloat(style.paddingTop);
        if (current && offset < text.length) {
            range.setStart(current, offset - consumed);
            range.setEnd(current, offset - consumed + 1);
            top = range.getClientRects()[0]?.top ?? top;
        } else if (i > 0) {
            top = bottom - parseFloat(style.lineHeight) + glyphInset;
        }
        if (i === 0) glyphInset = top - box.top - parseFloat(style.paddingTop);
        offset += line.length + 1;
        return top;
    });
    lines.forEach((line, i) => {
        const next = tops[i + 1] ?? bottom + glyphInset;
        line.style.height = `${next - tops[i]}px`;
    });
}"""

# Observe source geometry, not the absolute mirror/markers we write ourselves.
# Each preview owns its observers; removal also handles page/client disposal.
TEXT_LAYOUT_WATCH_JS = r"""function watchTextLayout(root) {
    const code = root?.querySelector('code');
    if (!code) return;
    root._disposeTextLayout?.();
    let frame = 0, disposed = false;
    const refresh = () => {
        if (disposed || frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            if (!root.isConnected) { dispose(); return; }
            root._drawNumbers?.();
            if (root._refreshTextFind) root._refreshTextFind();
            else (__TEXT_LINE_LAYOUT__)(root);
        });
    };
    // Above the mirror budget, index logical starts once. Read only visible
    // positions, even when a megabyte of newlines is loaded.
    const virtual = root.hasAttribute('data-virtual-lines');
    let scrollFrame = 0;
    if (virtual) {
        const text = code.textContent;
        const starts = new Uint32Array(Number(root.dataset.virtualLines));
        for (let i = 0, n = 1; i < text.length; i++) {
            if (text[i] === '\n') starts[n++] = i + 1;
        }
        // Highlighting can replace the source with nested spans after opening.
        let nodes;
        const indexNodes = () => {
            const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
            nodes = [];
            let offset = 0, node;
            while ((node = walker.nextNode())) {
                if (node.length) nodes.push({node, offset});
                offset += node.length;
            }
        };
        const gutter = root.querySelector('.stardrive-text-lines');
        const draw = () => {
            scrollFrame = 0;
            const box = code.getBoundingClientRect(), view = root.getBoundingClientRect();
            const style = getComputedStyle(code), lineHeight = parseFloat(style.lineHeight);
            const padding = parseFloat(style.paddingTop);
            const range = document.createRange();
            const top = i => {
                if (!root.classList.contains('stardrive-code-preview-wrap')) {
                    return box.top + padding + i * lineHeight;
                }
                if (starts[i] === text.length) return box.bottom - padding - lineHeight;
                if (!nodes || !nodes[0].node.isConnected) indexNodes();
                let a = 0, b = nodes.length;
                while (a + 1 < b) {
                    const mid = (a + b) >>> 1;
                    if (nodes[mid].offset <= starts[i]) a = mid;
                    else b = mid;
                }
                const {node, offset} = nodes[a];
                range.setStart(node, starts[i] - offset);
                range.setEnd(node, starts[i] - offset + 1);
                const rect = range.getBoundingClientRect();
                return rect.top - (rect.height ? (lineHeight - rect.height) / 2 : 0);
            };
            let low = 0, high = starts.length;
            while (low < high) {
                const mid = (low + high) >>> 1;
                if (top(mid) < view.top - lineHeight) low = mid + 1;
                else high = mid;
            }
            const fragment = document.createDocumentFragment();
            for (let i = low; i < starts.length && i < low + Math.ceil(view.height / lineHeight) + 3; i++) {
                const y = top(i);
                if (y > view.bottom) break;
                const number = document.createElement('span');
                number.className = 'stardrive-visible-number';
                number.style.top = (y - box.top) + 'px';
                number.textContent = i + 1;
                fragment.appendChild(number);
            }
            gutter.replaceChildren(fragment);
        };
        root._drawNumbers = () => {
            if (!scrollFrame) scrollFrame = requestAnimationFrame(draw);
        };
        root.addEventListener('scroll', root._drawNumbers, {passive:true});
    }
    const resize = new ResizeObserver(refresh);
    resize.observe(root);
    resize.observe(code);
    const source = new MutationObserver(refresh);
    source.observe(code, {childList: true, subtree: true, characterData: true, attributes: true});
    const removal = new MutationObserver(() => {
        if (!root.isConnected) dispose();
    });
    const dispose = () => {
        disposed = true;
        cancelAnimationFrame(frame);
        if (virtual) {
            cancelAnimationFrame(scrollFrame);
            root.removeEventListener('scroll', root._drawNumbers);
            delete root._drawNumbers;
        }
        resize.disconnect();
        source.disconnect();
        removal.disconnect();
        delete root._refreshTextFind;
        delete root._textFind;
        delete root._disposeTextLayout;
    };
    root._disposeTextLayout = dispose;
    removal.observe(document.body, {childList: true, subtree: true});
    refresh();
}""".replace(
    "__TEXT_LINE_LAYOUT__", TEXT_LINE_LAYOUT_JS
)

TEXT_FIND_JS = r"""function findText(root, status, action, query, messages) {
    if (!root || !status) return;
    (__TEXT_LINE_LAYOUT__)(root);
    const code = root.querySelector('code');
    if (!code) return;
    const state = root._textFind || {query: '', index: 0};
    if (query !== null) { state.query = query; state.index = 0; }
    else state.index += action;
    root._textFind = state;
    root._refreshTextFind = () => findText(root, status, 0, null, messages);
    root.querySelectorAll('.stardrive-find-marker').forEach(e => e.remove());
    const text = code.textContent, needle = state.query;
    let count = 0, offset = 0;
    if (needle) while ((offset = text.indexOf(needle, offset)) !== -1) {
        count++; offset += needle.length;
    }
    state.index = count ? ((state.index % count) + count) % count : 0;
    status.textContent = !needle ? messages.empty : !count ? messages.none :
        messages.count.replace('{current}', state.index + 1).replace('{total}', count);
    if (!count) return;
    offset = 0;
    for (let i = 0; i <= state.index; i++) {
        offset = text.indexOf(needle, offset);
        if (i < state.index) offset += needle.length;
    }
    const walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let node, consumed = 0, started = false;
    while ((node = walker.nextNode())) {
        if (!started && offset < consumed + node.length) {
            range.setStart(node, offset - consumed); started = true;
        }
        if (started && offset + needle.length <= consumed + node.length) {
            range.setEnd(node, offset + needle.length - consumed); break;
        }
        consumed += node.length;
    }
    if (!started) return;
    const pre = code.parentElement, origin = pre.getBoundingClientRect();
    const rects = [...range.getClientRects()];
    for (const rect of rects) {
        const marker = document.createElement('span');
        marker.className = 'stardrive-find-marker';
        marker.setAttribute('aria-hidden', 'true');
        Object.assign(marker.style, {position: 'absolute', pointerEvents: 'none',
            background: 'rgba(245, 158, 11, .35)', outline: '1px solid #b45309',
            left: `${rect.left-origin.left}px`, top: `${rect.top-origin.top}px`,
            width: `${rect.width}px`, height: `${rect.height}px`});
        pre.appendChild(marker);
    }
    if (rects.length) {
        const bounds = root.getBoundingClientRect(), rect = rects[0];
        root.scrollTop += rect.top - bounds.top - root.clientHeight / 2;
        root.scrollLeft += rect.left - bounds.left - root.clientWidth / 2;
    }
}""".replace(
    "__TEXT_LINE_LAYOUT__", TEXT_LINE_LAYOUT_JS
)

# Use an integral 21px line box at the existing 14px font size. Fractional
# line boxes round differently across one code block and separate mirror blocks,
# accumulating visible drift in long previews. Keep their metrics identical.
# break-spaces gives trailing spaces the same wrapping behavior before a
# source newline and at the end of a mirror block. pre-wrap hangs those spaces
# differently and can add a whole mirror line after a long whitespace suffix.
CODE_PREVIEW_CSS = """
  .stardrive-code-preview pre { position: relative; min-width: max-content; }
  .stardrive-code-preview-wrap pre { min-width: 0; }
  .stardrive-code-preview code::after { content: "\\200b"; }
  .stardrive-text-lines {
    position: absolute;
    inset: 0;
    padding: 1rem;
    font-size: 0.875rem;
    line-height: 1.5;
    visibility: hidden;
    pointer-events: none;
    user-select: none;
    counter-reset: preview-line;
  }
  .stardrive-visible-number {
    position: absolute;
    left: 1rem;
    width: var(--line-number-width);
    text-align: right;
    color: #6b7280;
    visibility: visible;
  }
  .stardrive-text-line {
    display: block;
    position: relative;
    min-height: 1.5em;
    white-space: pre;
  }
  .stardrive-code-preview-wrap .stardrive-text-line {
    white-space: break-spaces;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .stardrive-code-preview.stardrive-code-preview-numbered code,
  .stardrive-code-preview-numbered .stardrive-text-lines {
    padding-left: calc(var(--line-number-width) + 2rem);
  }
  .stardrive-code-preview-numbered .stardrive-text-line::before {
    counter-increment: preview-line;
    content: counter(preview-line);
    visibility: visible;
    position: absolute;
    right: calc(100% + 1rem);
    color: #6b7280;
    white-space: pre;
  }
  .stardrive-code-preview pre,
  .stardrive-markdown-preview pre {
    margin: 0;
    border: 1px solid rgba(17, 24, 39, 0.12);
    border-radius: 8px;
    background: #f6f8fa;
    color: #24292f;
  }
  .stardrive-code-preview code,
  .stardrive-markdown-preview pre code {
    display: block;
    min-width: max-content;
    padding: 1rem;
    font-size: 0.875rem;
    line-height: 1.5;
    white-space: pre;
  }
  .stardrive-code-preview code.hljs,
  .stardrive-markdown-preview pre code.hljs {
    background: transparent;
  }
  .stardrive-code-preview-wrap code {
    min-width: 0;
    white-space: break-spaces;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .stardrive-markdown-preview pre {
    overflow-x: auto;
  }
  .body--dark .stardrive-code-preview pre,
  .body--dark .stardrive-markdown-preview pre {
    border-color: rgba(255, 255, 255, 0.14);
    background: #111827;
    color: #e5e7eb;
  }
  .body--dark .stardrive-code-preview code.hljs,
  .body--dark .stardrive-markdown-preview pre code.hljs {
    color: #e5e7eb;
  }
"""
CODE_PREVIEW_STYLE_JS = """
(() => {
  if (!document.getElementById('stardrive-highlight-style')) {
    const style = document.createElement('style');
    style.id = 'stardrive-highlight-style';
    style.textContent = __CODE_PREVIEW_CSS__;
    document.head.appendChild(style);
  }
  return true;
})();
""".replace(
    "__CODE_PREVIEW_CSS__", json.dumps(CODE_PREVIEW_CSS)
)
HIGHLIGHT_RUNTIME_JS = """
(() => {
  const styleHref = 'https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/styles/github.min.css';
  const scriptSrc = 'https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/highlight.min.js';
  const maxHighlightChars = 200000;
  const maxLineChars = 20000;
  if (!document.getElementById('stardrive-highlight-theme')) {
    const link = document.createElement('link');
    link.id = 'stardrive-highlight-theme';
    link.rel = 'stylesheet';
    link.href = styleHref;
    document.head.appendChild(link);
  }
  if (!document.getElementById('stardrive-highlight-style')) {
    const style = document.createElement('style');
    style.id = 'stardrive-highlight-style';
    style.textContent = __CODE_PREVIEW_CSS__;
    document.head.appendChild(style);
  }
  const shouldSkipBlock = (block) => {
    const text = block.textContent || '';
    return text.length > maxHighlightChars || text.split('\\n').some((line) => line.length > maxLineChars);
  };
  const collectBlocks = (root = document) => Array.from(
    root.querySelectorAll(
      '.stardrive-code-preview code[data-stardrive-highlight="1"], ' +
      '.stardrive-markdown-preview pre code:not([data-stardrive-highlighted])'
    )
  ).filter((block) => block.dataset.stardriveHighlighted !== '1');
  const highlight = (root = document) => {
    if (!window.hljs) return;
    const blocks = collectBlocks(root);
    const processBatch = () => {
      const deadline = performance.now() + 24;
      while (blocks.length && performance.now() < deadline) {
        const block = blocks.shift();
        if (block.dataset.stardriveHighlighted === '1') continue;
        if (!shouldSkipBlock(block)) window.hljs.highlightElement(block);
        block.dataset.stardriveHighlighted = '1';
      }
      if (blocks.length) setTimeout(processBatch, 16);
    };
    setTimeout(processBatch, 0);
  };
  highlight();
  if (window.stardriveHighlightObserver) return true;
  window.stardriveHighlightObserver = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      for (const node of mutation.addedNodes) {
        if (node.nodeType === Node.ELEMENT_NODE) highlight(node);
      }
    }
  });
  window.stardriveHighlightObserver.observe(document.body, { childList: true, subtree: true });
  if (window.hljs) {
    highlight();
    return true;
  }
  let script = document.querySelector(`script[src="${scriptSrc}"]`);
  if (!script) {
    script = document.createElement('script');
    script.src = scriptSrc;
    script.onload = () => highlight();
    document.head.appendChild(script);
    return true;
  }
  script.addEventListener('load', () => highlight(), { once: true });
  return true;
})();
""".replace(
    "__CODE_PREVIEW_CSS__", json.dumps(CODE_PREVIEW_CSS)
)

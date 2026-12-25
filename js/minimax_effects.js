import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// ============================================================
// JZL_MiniMaxH3EffectInjector — MiniMax-H3 特效 / 运镜触发器（前端面板）
//
// 交互：
//   点「🎆 添加特效 (embedding)」→ 弹出面板，列出自动识别到的特效：
//     · 自动扫描 ComfyUI/models/embeddings（含子目录）里的 safetensors；
//     · 头部含 qwen3vl_32b 键的判定为 MiniMax-H3 特效；官方 10 个带 ⭐；
//     · 每个特效的「中文备注名」可改（失焦/回车即保存到后端 user 目录）；
//   点击特效 = 在提示词光标处插入 embedding:文件名。
//
// 插入防坑（对照 ComfyUI comfy/sd1_clip.py 的真实解析规则）：
//   1) embedding: 前必须是空白（或位于句首）→ 若前一个字符不是空白则自动补空格；
//   2) 名字后必须是空白或逗号（逗号会被自动剥离）→ 若后一个字符既不是空白也不是
//      逗号则自动补空格，绝不会让名字后紧跟句号（句号不会被剥离，会导致静默失效）。
// ============================================================

const NODE_TYPE = "JZL_MiniMaxH3EffectInjector";
const TEXT_WIDGET = "prompt_text";
const PICKER_ID = "jzl-minimax-effects-picker";
const API_LIST = "/jzl/minimax_effects";
const API_NOTE = "/jzl/minimax_effects/note";

// 节点 id → 最近一次聚焦的 textarea / 光标位置
// （点面板按钮时输入框会失焦；用 document 级事件代理，兼容 Nodes 2.0 重建 DOM）
const lastByNode = new Map();
const caretByNode = new Map();

function recordCaret(el) {
    if (!el || el.tagName !== "TEXTAREA") return;
    if (document.activeElement !== el) return;          // 只采信用户真在输入框里的光标
    const holder = el.closest?.("[data-node-id]");
    const id = holder?.getAttribute?.("data-node-id");
    if (!id) return;
    lastByNode.set(String(id), el);
    caretByNode.set(String(id), { start: el.selectionStart, end: el.selectionEnd });
}
for (const type of ["pointerup", "mouseup", "keyup", "select"]) {
    document.addEventListener(type, (e) => recordCaret(e.target), true);
}
document.addEventListener("selectionchange", () => recordCaret(document.activeElement));
document.addEventListener("focusin", (e) => {
    if (e.target?.tagName !== "TEXTAREA") return;
    const holder = e.target.closest?.("[data-node-id]");
    const id = holder?.getAttribute?.("data-node-id");
    if (id) lastByNode.set(String(id), e.target);
}, true);

function getPromptWidget(node) {
    return (node?.widgets || []).find((w) => w.name === TEXT_WIDGET) || null;
}

function widgetText(w) {
    const value = w?._state?.value ?? w?.value;
    return value == null ? "" : String(value);
}

function nodeRoot(node) {
    try {
        if (node?.id != null) {
            const dom = document.querySelector(`[data-node-id="${node.id}"]`);
            if (dom) return dom;
        }
    } catch (_) { /* ignore */ }
    return node?.htmlElements?.root ?? node?.element ?? null;
}

// 找本节点里「活着的」提示词输入框（按值匹配，兜底取可见的那个）
function findTextarea(w, node) {
    const root = nodeRoot(node);
    if (root?.querySelectorAll) {
        const list = Array.from(root.querySelectorAll("textarea"));
        if (list.length === 1) return list[0];
        if (list.length > 1) {
            const text = widgetText(w);
            const match = list.find((t) => String(t.value ?? "") === text);
            if (match) return match;
            const visible = list.find((t) => t.offsetParent !== null || t.clientHeight > 0);
            return visible || list[0];
        }
    }
    for (const el of [w?.element, w?.inputEl]) {
        if (el?.tagName === "TEXTAREA" && el.isConnected) return el;
    }
    const cached = lastByNode.get(String(node?.id));
    return cached?.isConnected ? cached : null;
}

// 当前文本 + 选区：用户点的光标优先（按节点 id 记录），其次当前输入框，最后退到末尾
function currentState(w, node, ta) {
    const fromWidget = widgetText(w);
    const text = (ta && ta.isConnected && typeof ta.value === "string") ? ta.value : fromWidget;
    const caret = caretByNode.get(String(node?.id ?? ""));
    let start = caret && typeof caret.start === "number" ? caret.start : null;
    let end = caret && typeof caret.end === "number" ? caret.end : null;
    if (start === null) {
        if (ta && document.activeElement === ta && typeof ta.selectionStart === "number") {
            start = ta.selectionStart;
            end = typeof ta.selectionEnd === "number" ? ta.selectionEnd : start;
        } else {
            start = end = text.length;
        }
    }
    start = Math.max(0, Math.min(start, text.length));
    end = Math.max(start, Math.min(end ?? start, text.length));
    return { text, start, end };
}

// 生成安全片段：保证 embedding: 前有空白、名字后有空白或逗号
function makeSnippet(text, start, end, name) {
    const token = "embedding:" + name;
    const before = text.slice(0, start);
    const after = text.slice(end);
    const lead = before.length > 0 && !/\s$/.test(before) ? " " : "";
    const trail = after.length > 0 && !/^[\s,]/.test(after) ? " " : "";
    const snippet = lead + token + trail;
    return { snippet, caretOffset: lead.length + token.length + trail.length };
}

// 纯插入：和在输入框里粘贴一样，落在光标处，不聚焦、不派发 input（避免重渲染/跳动）
function insertPlain(node, w, snippet, caretOffset) {
    const ta = findTextarea(w, node);
    const { text, start, end } = currentState(w, node, ta);
    const next = text.slice(0, start) + snippet + text.slice(end);
    const caret = start + caretOffset;

    if (ta && ta.isConnected && typeof ta.setRangeText === "function" && ta.value === text) {
        ta.setRangeText(snippet, start, end, "preserve");
        try {
            ta.setSelectionRange(caret, caret);
        } catch (_) { /* ignore */ }
    } else if (ta && ta.isConnected) {
        ta.value = next;
    }

    try {
        if (w) w.value = next;
        if (w && w._state) w._state.value = next;
    } catch (_) { /* ignore */ }

    caretByNode.set(String(node?.id ?? ""), { start: caret, end: caret });
    node.graph?.setDirtyCanvas?.(true, true);
}

function insertEffect(node, w, name) {
    const ta = findTextarea(w, node);
    const { text, start, end } = currentState(w, node, ta);
    const { snippet, caretOffset } = makeSnippet(text, start, end, name);
    insertPlain(node, w, snippet, caretOffset);
    return snippet;
}

let escHandler = null;
function closePicker() {
    document.getElementById(PICKER_ID)?.remove();
    if (escHandler) {
        window.removeEventListener("keydown", escHandler);
        escHandler = null;
    }
}

function el(tag, css, text) {
    const n = document.createElement(tag);
    if (css) n.style.cssText = css;
    if (text != null) n.textContent = text;
    return n;
}

const CSS_BTN = "padding:6px 8px;border:1px solid #4a4a6a;border-radius:6px;background:#242428;"
    + "color:#e6e6e6;cursor:pointer;font-size:12px;line-height:1.25;text-align:left;";

async function fetchEffects() {
    try {
        const r = await api.fetchApi(API_LIST, { cache: "no-store" });
        return await r.json();
    } catch (e) {
        return { ok: false, effects: [], error: String(e) };
    }
}

async function saveNote(name, note) {
    try {
        await api.fetchApi(API_NOTE, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, note }),
        });
    } catch (_) { /* 保存失败不阻塞插入 */ }
}

async function showPicker(node, w) {
    closePicker();
    const overlay = el("div", "position:fixed;left:0;top:0;right:0;bottom:0;background:rgba(0,0,0,.45);"
        + "z-index:99999;display:flex;align-items:center;justify-content:center;");
    overlay.id = PICKER_ID;
    overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) closePicker(); });

    const panel = el("div", "background:#1b1b1f;border:1px solid #3a3a44;border-radius:10px;padding:14px;"
        + "max-width:720px;width:92%;max-height:88vh;overflow:auto;box-shadow:0 10px 40px rgba(0,0,0,.6);"
        + "color:#ddd;font-size:13px;");
    panel.appendChild(el("div", "font-size:15px;font-weight:600;margin-bottom:4px;",
        "🎆 添加 MiniMax-H3 特效 / 运镜"));
    panel.appendChild(el("div", "color:#d98f8f;font-size:12px;margin-bottom:8px;",
        "点击特效 = 在提示词光标处插入 embedding:文件名（自动补空格，名字后不会紧跟句号）。"
        + "中文备注名可改，自动保存。"));
    overlay.appendChild(panel);
    document.body.appendChild(overlay);
    escHandler = (e) => { if (e.key === "Escape") closePicker(); };
    window.addEventListener("keydown", escHandler);

    let inserted = 0;
    const insertInfo = el("div", "color:#8fd18f;font-size:12px;margin-bottom:8px;", "已插入 0 个");
    const doInsert = (name) => {
        const snip = insertEffect(node, w, name);
        inserted += 1;
        insertInfo.textContent = `已插入 ${inserted} 个（最近：${snip.trim()}）`;
    };

    const search = el("input", "width:100%;box-sizing:border-box;padding:6px 8px;margin-bottom:10px;"
        + "border:1px solid #3a3a44;border-radius:6px;background:#242428;color:#e6e6e6;font-size:13px;");
    search.placeholder = "搜索特效（中文备注或调用名）";
    panel.appendChild(search);
    panel.appendChild(insertInfo);

    const listBox = el("div", "");
    panel.appendChild(listBox);

    // 手动插入：给未扫描到（如 extra_model_paths 之外）或临时引用用
    const manualBox = el("div", "margin-top:12px;padding-top:10px;border-top:1px solid #333;");
    manualBox.appendChild(el("div", "color:#9ad;font-weight:600;margin-bottom:6px;", "手动插入其它调用名"));
    const manualRow = el("div", "display:flex;gap:6px;");
    const manualInput = el("input", "flex:1;padding:6px 8px;border:1px solid #3a3a44;border-radius:6px;"
        + "background:#242428;color:#e6e6e6;font-size:13px;");
    manualInput.placeholder = "embedding 调用名（不带 .safetensors）";
    const manualBtn = el("button", CSS_BTN + "flex:0 0 auto;", "插入");
    manualBtn.addEventListener("click", () => {
        const name = manualInput.value.trim().replace(/^embedding:/, "").replace(/\.safetensors$/i, "");
        if (!name) return;
        doInsert(name);
        manualInput.value = "";
    });
    manualRow.append(manualInput, manualBtn);
    manualBox.appendChild(manualRow);
    panel.appendChild(manualBox);

    const footer = el("div", "margin-top:12px;display:flex;gap:8px;justify-content:flex-end;");
    const refreshBtn = el("button", CSS_BTN, "🔄 重新扫描");
    const closeBtn = el("button", CSS_BTN, "关闭 (Esc)");
    closeBtn.addEventListener("click", closePicker);
    footer.append(refreshBtn, closeBtn);
    panel.appendChild(footer);

    let data = { effects: [] };

    const renderList = () => {
        listBox.textContent = "";
        const q = search.value.trim().toLowerCase();
        const effects = (data.effects || []).filter((e) =>
            !q
            || e.name.toLowerCase().includes(q)
            || (e.note || "").toLowerCase().includes(q)
            || (e.default_note || "").toLowerCase().includes(q));

        if (!effects.length) {
            listBox.appendChild(el("div", "color:#888;padding:8px;",
                "没找到特效文件。请把 .safetensors 放到 ComfyUI/models/embeddings/ 下（子目录也行）。"));
            return;
        }
        for (const eff of effects) {
            const row = el("div", "display:flex;gap:6px;align-items:flex-start;margin-bottom:6px;");
            const labelOf = () => {
                const note = eff.note || eff.default_note || "";
                return (note ? `[${note}] ${eff.name}` : eff.name);
            };
            const btn = el("button", CSS_BTN + "flex:1 1 auto;",
                (eff.official ? "⭐ " : "🧩 ") + labelOf());
            btn.title = `插入 embedding:${eff.name}`;
            btn.addEventListener("click", () => doInsert(eff.name));

            const noteInput = el("input", "flex:0 0 200px;padding:6px 8px;border:1px solid #3a3a44;"
                + "border-radius:6px;background:#242428;color:#e6e6e6;font-size:12px;");
            noteInput.placeholder = "自定义名称（中文备注，可改）";
            noteInput.value = eff.note || "";
            noteInput.addEventListener("change", async () => {
                eff.note = noteInput.value.trim();
                await saveNote(eff.name, eff.note);
                btn.textContent = (eff.official ? "⭐ " : "🧩 ") + labelOf();
            });

            row.append(btn, noteInput);
            // 官方 10 个特效都有一段完整示例；按钮紧跟自定义名称输入框，点击后在光标处插入。
            if (eff.example) {
                const exampleBtn = el("button", CSS_BTN + "flex:0 0 auto;", "示例");
                exampleBtn.title = "在提示词光标处插入这条特效的完整示例";
                exampleBtn.addEventListener("click", () => {
                    const ta = findTextarea(w, node);
                    const { text, start, end } = currentState(w, node, ta);
                    const before = text.slice(0, start);
                    const after = text.slice(end);
                    const lead = before.length > 0 && !/\s$/.test(before) ? " " : "";
                    const trail = after.length > 0 && !/^\s/.test(after) ? " " : "";
                    const snippet = lead + eff.example + trail;
                    insertPlain(node, w, snippet, lead.length + eff.example.length + trail.length);
                    inserted += 1;
                    insertInfo.textContent = `已插入 ${inserted} 个（示例：${eff.name}）`;
                });
                row.appendChild(exampleBtn);
            }
            if (eff.duplicate) {
                row.appendChild(el("span", "color:#e0a96d;font-size:11px;align-self:center;", "⚠同名"));
            }
            listBox.appendChild(row);
        }
    };

    const reload = async () => {
        data = await fetchEffects();
        if (!data || data.ok === false) {
            listBox.textContent = "";
            listBox.appendChild(el("div", "color:#e08f8f;padding:8px;",
                "读取特效列表失败：" + (data?.error || "未知错误")));
            return;
        }
        renderList();
    };

    search.addEventListener("input", renderList);
    refreshBtn.addEventListener("click", reload);

    listBox.appendChild(el("div", "color:#888;padding:8px;", "加载中…"));
    await reload();
}

app.registerExtension({
    name: "JZL.MiniMaxH3Effects",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData?.name !== NODE_TYPE) return;
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            const self = this;
            const w = getPromptWidget(self);
            if (!w) return result;

            const btn = self.addWidget(
                "button",
                "🎆 添加特效 (embedding)",
                "点击打开特效面板：自动识别 embeddings 目录里的 MiniMax-H3 特效",
                () => showPicker(self, getPromptWidget(self) || w),
                { serialize: false },
            );
            if (btn?.options) btn.options.serialize = false;

            // 把按钮移到提示词文本框正上方
            const arr = self.widgets;
            const i = arr.indexOf(btn);
            if (i > -1) arr.splice(i, 1);
            const ti = arr.findIndex((x) => x.name === TEXT_WIDGET);
            arr.splice(ti < 0 ? 0 : ti, 0, btn);
            self.setDirtyCanvas?.(true, true);

            return result;
        };
    },
});

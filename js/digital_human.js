import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import {
    checkboxControl, el, ensureManagerStyle, field, jzlCalcResolution,
    jzlSplitOutPrefix, makeSectionTitle, openModal, readWidgetValue,
    registerPanelLabels, registerPanelOverride, registerSettingsHook, registerSwapLikeType,
    registerVideoManagerExtra,
    renderAutoSave, selectControl, setWidgetValue, stepperControl,
} from "./asset_manager.js";

// ============================================================
// JZL_MiniMaxDigitalHuman — 与「人物替换 / 视频编辑」同一套面板框架
//   · 3 个设置按钮：🎨 生成参数设置（含身份锚定 / 口型）/ 🎭 采样解码设置 / 💾 生成视频管理
//   · 分段卡片网格（每张 2:1），单击卡片编辑该段时长 / 帧数 / 锚定图 / 提示词
//   · 采样解码设置、生成视频管理直接复用共用面板（与视频编辑完全一致）
// ============================================================

const NODE_TYPE = "JZL_MiniMaxDigitalHuman";
const SEG_WIDGET = "segment_settings";
const PANEL_WIDGET = "jzl_dh_panel";
const FPS = 24;
const GROUP = 17;
const REF_MAX = 9;
const SEG_MIN_FRAMES = 39;
const SEG_MAX_FRAMES = 362;
const OVERLAP = 22;
const BTN_H = 32;
const ZOOM_KEY = "jzl_text_zoom";
const ZOOM_MIN = 10;
const ZOOM_MAX = 22;

const MODE_LONG = "一镜到底";
const MODE_CUT = "分镜生成";
// 锚定档位：参考图只钉整片（或该批）第 0 帧；「每窗口锚定」已废弃
// （那样等于每 N 帧把姿势拽回参考图，长片会看到手/姿势回弹）。
const ANCHOR_FIRST = "仅首帧锚定";
const ANCHOR_NONE = "不锚定";
const ANCHOR_LEGACY = "每窗口锚定参考图";   // 老工作流里的值 → 载入时迁移到 ANCHOR_FIRST

// 段间采样方式（一镜到底，与后端 CROSS_MIX / CROSS_SEQ 一致）
const CROSS_MIX = "整片一次混合";
const CROSS_SEQ = "逐段因果衔接";
const CROSS_MODES = [
    {
        value: CROSS_MIX,
        title: "整片一次混合：全片共享一条去噪轨迹，窗口重叠区斜坡混合 → 曝光/色调/纹理最一致（推荐）",
    },
    {
        value: CROSS_SEQ,
        title: "逐段因果衔接：每段独立采样，段首钉上一段真实尾部 latent → 动作最连续，但段间一致性靠条件引导",
    },
];

/** 锚定档位归一化（老配置「每窗口锚定参考图」→ 仅首帧锚定）。 */
function normAnchor(v) {
    const s = String(v || "");
    if (s === ANCHOR_LEGACY) return ANCHOR_FIRST;
    return s === ANCHOR_NONE ? ANCHOR_NONE : ANCHOR_FIRST;
}
const OVERLAP_CHOICES = [5, 22, 39, 56];
const OVERLAP_LABELS = {
    5: "5 帧（≈0.21s，最少）",
    22: "22 帧（≈0.92s，推荐）",
    39: "39 帧（≈1.63s）",
    56: "56 帧（≈2.33s，最多）",
};
const SEG_SECONDS_MIN = SEG_MIN_FRAMES / FPS;
const SEG_SECONDS_MAX = SEG_MAX_FRAMES / FPS;

// 「每段时长」下拉（与视频编辑节点 SWAP_SEGMENT_OPTIONS 完全一致：固定 4~20 秒）
const SEG_SECONDS_OPTIONS = Array.from({ length: 17 }, (_, i) => `固定${i + 4}秒`);

/** gen_params.segment_seconds ⇄ 「固定N秒」下拉值。 */
function segLabelOf(gp) {
    const v = Number(gp?.segment_seconds ?? 124 / FPS);
    const n = Math.min(20, Math.max(4, Math.round(Number.isFinite(v) ? v : 5)));
    return `固定${n}秒`;
}

function segSecondsOf(label) {
    const m = String(label || "").match(/(\d+(?:\.\d+)?)/);
    return m ? Number(m[1]) : 124 / FPS;
}

// 节点表面不显示的 widget（全部由面板/音频区/面板里的 textarea 写入 manager_settings）
const HIDDEN_WIDGETS = ["story_name", "manager_settings", SEG_WIDGET, "prompt",
    "audio_file", "start_time", "duration", "duration_display"];

// 默认共用提示词（与后端 nodes_digital_human.DEFAULT_PROMPT 逐字一致）：
// 通用六段式口播，让模型用 <Picture 1> 里的人对着镜头自然讲话。
// 老工作流里 prompt 存的是空串，加载时用它补上。
const DH_DEFAULT_PROMPT = [
    "[SHOT_START]",
    "",
    "===H3_PROMPT===",
    "subject_definitions:",
    "<Subject 1> 是 <Picture 1> 中的人物。身份、五官、脸型、发型、发色、肤色、体型、服装与配饰"
        + "全部以 <Picture 1> 为准；<Picture 1> 是画面内容初始画面。",
    "本片只有 <Subject 1> 一个出镜人。",
    "",
    "summary:",
    "[reference generation + audio driven] 参考图里的人担任主讲人，对着镜头自然讲话；"
        + "口型、换气、停顿、神态与简单手势严格跟随输入的音频，外观与身高体型以 <Picture 1> 为准。",
    "",
    "retention_analysis:",
    "<Picture 1>: fully_preserved —— 身份与外观（长相、发型、服装、配饰、配色）。",
    "输入音频: fully_preserved —— 人声、语气、节奏、字句与总时长一字不改，口型严格跟着它走。",
    "镜头与场景: fully_preserved —— 机位完全固定，景别、景深、构图、背景与灯光全程静止稳定，"
        + "无任何镜头运动或切换。",
    "",
    "detailed_description:",
    "<Subject 1> 正面对着镜头自然讲话，状态松弛真实，如同日常面对面交流。"
        + "张嘴咬字、换气、口型开合与音频逐字精准对齐，嘴型幅度与语速、音节长度匹配，"
        + "不做与音频无关的说话或念白；眼神专注看向镜头，面部微表情与语气起伏自然同步，句间呼吸停顿自然。"
        + "允许配合说话节奏做出克制、简单的日常手部动作（如单手轻抬示意、指尖微动或自然手势强调），"
        + "但禁止大幅度肢体动作、剧烈晃动、大幅转身或夸张挥臂，上半身保持稳重克制。"
        + "发型、服装与配饰造型全程锁定，不因动作而变款式、变色或变长度。"
        + "机位完全固定不动（static camera），无推拉摇移，不切换镜头、不加转场；"
        + "背景完全静止稳定，不与人物抢视线。"
        + "灯光均匀、主体清晰，人脸不过曝、无光斑。"
        + "画面里只有 <Subject 1> 一个人，不出现第二个出镜人，不出现弹幕、字幕、文字与角标。",
    "",
    "[Shot 1] 机位完全固定，<Subject 1> 对着镜头自然讲话并辅以简单的手部动作，口型与音频同步。",
    "",
    "overall_soundscape: 人声与环境声一律沿用输入音频，不重新生成、不改速度、不改音调，不加额外音效。",
    "",
    "non_diegetic_music: N/A",
    "[SHOT_END]",
].join("\n");

// ── 默认配置（与后端 nodes_digital_human._DH_DEFAULTS 同构）──
function dhDefaults() {
    return {
        gen_params: {
            mode: MODE_LONG,
            megapixels: 0.4,
            segment_seconds: 5.17,
            default_blocks: 30,
            overlap_frames: OVERLAP,
            cross_seg: CROSS_MIX,
            anchor: ANCHOR_FIRST,
            anchor_ref: 1,
            audio_guide: true,
            upscale_scale: 2.0,
            second_mode: "放大倍数",
            second_width: 1280,
            second_height: 704,
        },
        // 💾 生成视频管理里的落盘选项（与后端 _DH_DEFAULTS.save 同构）
        save: {
            // 勾上 = 除了成片，额外把每段采样结果单独存一份到 <保存目录>/<数字人>_分段/
            segments: false,
        },
        sample_decode: {
            sample_mode: "常规采样",
            sampler: "euler",
            scheduler: "simple",
            sigmas_mode: "custom",
            custom_sigmas: "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0",
            steps: 6,
            cfg: 1.0,
            denoise: 1.0,
            seed: 0,
            seed_mode: "randomize",
            decode_cleanup: "卸载显存模型",
            second: {
                enabled: false,
                sampler: "euler",
                scheduler: "simple",
                sigmas_mode: "custom",
                custom_sigmas: "0.909375, 0.725, 0.421875, 0.0000",
                steps: 3,
                denoise: 0.30,
                precision: "fp32",
                upscaler_model: "",
                device: "cuda",
                enable_chunking: true,
                tiling: "关闭",
                tiling_tiles: 2,
                tiling_overlap: 128,
            },
        },
    };
}

/** 保存前裁剪：只留我们认识的键（避免面板把共用框架的键也写进本节点配置）。*/
function pruneDhSettings(s) {
    if (!s || typeof s !== "object") return s;
    const d = dhDefaults();
    const out = { gen_params: {}, save: {}, sample_decode: {} };
    for (const k of Object.keys(d.gen_params)) {
        out.gen_params[k] = s.gen_params?.[k] ?? d.gen_params[k];
    }
    out.gen_params.anchor = normAnchor(out.gen_params.anchor);   // 老配置「每窗口锚定」→ 仅首帧
    for (const k of Object.keys(d.save)) {
        out.save[k] = !!s.save?.[k];
    }
    for (const k of Object.keys(d.sample_decode)) {
        if (k === "second") {
            out.sample_decode.second = {};
            for (const kk of Object.keys(d.sample_decode.second)) {
                out.sample_decode.second[kk] = s.sample_decode?.second?.[kk]
                    ?? d.sample_decode.second[kk];
            }
        } else {
            out.sample_decode[k] = s.sample_decode?.[k] ?? d.sample_decode[k];
        }
    }
    return out;
}

// ── 基础 ──

function wOf(node, name) {
    return (node.widgets || []).find((w) => w.name === name) || null;
}

// ── 分段数据 ──

function snapOut(frames, index, overlap) {
    let f = Math.max(0, Math.round(Number(frames) || 0));
    if (index === 0) {
        f = Math.min(SEG_MAX_FRAMES, Math.max(SEG_MIN_FRAMES, f));
        let f2 = f;
        while (f2 % GROUP !== 5) f2 += 1;
        if (f2 > SEG_MAX_FRAMES) f2 = 5 + GROUP * Math.floor((SEG_MAX_FRAMES - 5) / GROUP);
        return f2;
    }
    const ov = Number.isFinite(Number(overlap)) ? Number(overlap) : OVERLAP;
    const hi = Math.max(GROUP, Math.floor((SEG_MAX_FRAMES - ov) / GROUP) * GROUP);
    f = Math.min(hi, Math.max(GROUP, f));
    return Math.max(GROUP, Math.round(f / GROUP) * GROUP);
}

/** 当前节点的重叠帧数（卡片帧数上限据此计算）。*/
function overlapOf(node) {
    try {
        return Number(settingsOf(node).gen_params.overlap_frames) || OVERLAP;
    } catch (_) {
        return OVERLAP;
    }
}

function readSegments(node) {
    const w = wOf(node, SEG_WIDGET);
    if (!w || !w.value) return null;
    try {
        const data = typeof w.value === "string" ? JSON.parse(w.value) : w.value;
        if (!data || !Array.isArray(data.segments) || !data.segments.length) return null;
        return data.segments.map((s) => ({
            frames: Math.max(0, Math.round(Number(s?.frames) || 0)),
            prompt: String(s?.prompt ?? ""),
            ref: Math.min(REF_MAX, Math.max(1, Number(s?.ref) || 1)),
        }));
    } catch (_) {
        return null;
    }
}

function writeSegments(node, segs, noRender) {
    const w = wOf(node, SEG_WIDGET);
    if (!w) return;
    setWidgetValue(w, segs && segs.length ? JSON.stringify({ version: 1, segments: segs }) : "");
    if (!noRender) renderAll(node);
}

function secText(frames) {
    return `${(Number(frames || 0) / FPS).toFixed(2)}s`;
}

// ── 只读方案行 ──

function settingsOf(node) {
    const w = wOf(node, "manager_settings");
    let raw = w ? readWidgetValue(w) : "";
    let got = null;
    try { got = raw ? JSON.parse(raw) : null; } catch (_) { got = null; }
    const d = dhDefaults();
    const gp = Object.assign({}, d.gen_params, got?.gen_params || {});
    const sd = Object.assign({}, d.sample_decode, got?.sample_decode || {});
    sd.second = Object.assign({}, d.sample_decode.second, got?.sample_decode?.second || {});
    return { gp, sd };
}

/** 运行时改 widget 可见性（Nodes 2.0 只看 widget.hidden 是藏不住的，得同步 options.hidden）。 */
function setWidgetHidden(widget, hidden) {
    if (!widget) return;
    if (!Object.prototype.hasOwnProperty.call(widget, "__origComputeSize")) {
        widget.__origComputeSize = widget.computeSize;
    }
    widget.hidden = hidden;
    if (!widget.options) widget.options = {};
    widget.options.hidden = hidden;
    if (hidden) {
        widget.computeSize = () => [0, -4];
        if (widget.inputEl) widget.inputEl.style.display = "none";
        if (widget.element) widget.element.style.display = "none";
    } else {
        widget.computeSize = widget.__origComputeSize;
        if (widget.inputEl) widget.inputEl.style.display = "";
        if (widget.element) widget.element.style.display = "";
    }
    if (widget._state) {
        widget._state.hidden = hidden;
        if (widget._state.options) widget._state.options.hidden = hidden;
    }
}

function rerenderNode(node) {
    try { if (Array.isArray(node.widgets)) node.widgets = node.widgets.slice(); } catch (_) {}
    try { node.graph?.trigger?.("node:slot-label:changed", { nodeId: node.id, slotType: 2 }); } catch (_) {}
    node.setDirtyCanvas?.(true, true);
}

/** 当前音频选区长度（秒）：由节点的「开始时间 / 音频时长」决定。 */
function audioSecondsOf(node) {
    const a = node.__jzlDh?.audio;
    if (!a || typeof a.effDur !== "function") return 0;
    return Math.max(0, Number(a.effDur()) || 0);
}

/** 用户手动增减的「排数」（一排 = 5 段），可为负。 */
function segRowsOf(node) {
    const v = Number(node.__jzlDhRows ?? node.__jzlDhCutExtra ?? 0);
    return Number.isFinite(v) ? Math.trunc(v) : 0;
}

/** 分镜生成：段数 = max(音频算出来的段数, 默认分块数)，再向上补成整排（一排 5 个）+ 手动排数 ×5。
 *  1~5 段 → 一排；6~10 段 → 两排；以此类推。多出来的是「红点未使用」卡片。
 *  只有输入条件（音频帧数 / 每段帧数 / 默认分块数 / 手动排数）变了才重建，单段删除/改提示词不会被覆盖。 */
function ensureAutoSegments(node) {
    const secs = audioSecondsOf(node);
    if (!(secs > 0)) return false;
    const total = Math.max(1, Math.round(secs * FPS));
    const gp = settingsOf(node).gp;
    const segF = Math.max(GROUP, _snapSegFrames(gp.segment_seconds));
    const blocks = Math.max(10, Math.round(Number(gp.default_blocks ?? 30) / 10) * 10);
    const rows = segRowsOf(node);
    const sig = `${total}|${segF}|${blocks}|${rows}`;
    if (node.__jzlDhSegSig === sig) return false;
    node.__jzlDhSegSig = sig;

    const need = Math.ceil(total / segF);                  // 音频真正需要的段数
    const base = Math.max(need, blocks);                   // 音频更长就以音频为准
    const rowsAuto = Math.max(1, Math.ceil(base / 5));     // 向上补成整排
    const totalRows = Math.max(1, rowsAuto + rows);
    const n = Math.min(600, totalRows * 5);
    const cur = readSegments(node) || [];
    if (cur.length === n) return false;
    const segs = [];
    for (let i = 0; i < n; i++) {
        segs.push({
            frames: segF,
            prompt: cur[i]?.prompt ?? "",
            ref: cur[i]?.ref ?? 1,
        });
    }
    writeSegments(node, segs, true);
    return true;
}

function infoText(node) {
    const { gp, sd } = settingsOf(node);
    const cut = (gp.mode || MODE_LONG) === MODE_CUT;
    const segs = cut ? readSegments(node) : null;
    const segTxt = segs ? `${segs.length} 段（面板）`
        : `${_snapSegFrames(gp.segment_seconds)} 帧/段 · ${gp.cross_seg === CROSS_SEQ ? "逐段衔接" : "整片混合"}`;
    const anchorShort = gp.anchor === ANCHOR_NONE ? "不锚定" : "首帧";
    const sw = wOf(node, "story_name");
    const out = String((sw ? readWidgetValue(sw) : "") || "视频/数字人");
    const { dir, name } = jzlSplitOutPrefix(out);
    return [
        `模式 ${gp.mode || MODE_LONG}`,
        `画布 ${Number(gp.megapixels || 0.4).toFixed(2)}MP`,
        `分段 ${segTxt}`,
        `时长 ${(Number(gp.segment_seconds) || 5.17).toFixed(2)}s · 重叠 ${gp.overlap_frames} 帧`,
        `锚定 图${gp.anchor_ref} · ${anchorShort}`,
        `${sd.sampler} ${sd.steps} 步 CFG ${sd.cfg}${sd.second?.enabled ? " · 二采开" : ""}`,
        `保存 ${dir ? dir + "/" : ""}${name}`,
    ].join("｜");
}

// ── manager_settings 读改写（节点表面开关直接写配置）──

function patchSettings(node, fn) {
    const w = wOf(node, "manager_settings");
    if (!w) return;
    let cur = {};
    try { cur = JSON.parse(readWidgetValue(w) || "{}") || {}; } catch (_) { cur = {}; }
    const d = dhDefaults();
    cur.gen_params = Object.assign({}, d.gen_params, cur.gen_params || {});
    cur.sample_decode = Object.assign({}, d.sample_decode, cur.sample_decode || {});
    cur.sample_decode.second = Object.assign({}, d.sample_decode.second,
        cur.sample_decode?.second || {});
    fn(cur, d);
    setWidgetValue(w, JSON.stringify(cur));
}

/** 分段时长（秒）→ 模型帧网格帧数（与后端_snap_seg_frames 一致）。*/
function _snapSegFrames(seconds) {
    let want = Math.round((Number(seconds) || 5.17) * FPS);
    want = Math.min(SEG_MAX_FRAMES, Math.max(SEG_MIN_FRAMES, want));
    let f = want;
    while (f % GROUP !== 5) f += 1;
    if (f > SEG_MAX_FRAMES) f = 5 + GROUP * Math.floor((SEG_MAX_FRAMES - 5) / GROUP);
    return f;
}

// ── 卡片 ──

function buildCard(node, seg, index, total, shared, used) {
    const card = el("div", [
        "position:relative", "display:flex", "flex-direction:column", "justify-content:space-between",
        "gap:2px", "min-width:0", "min-height:56px", "box-sizing:border-box",
        "padding:6px 8px", "border-radius:8px", "cursor:pointer", "overflow:hidden",
        "border:2px solid var(--jz-border-accent, #4a6fa5)",
        "background:var(--jz-bg-raise, #2a2a30)",
        "color:var(--jz-text, #d8d8de)", "transition:border-color .12s",
        used === false ? "opacity:.5" : "",
    ].filter(Boolean).join(";"));
    card.dataset.segIndex = String(index);
    card.title = used === false
        ? "超出音频时长，本段不会被采样（可继续加提示词，或调长音频时长/每段时长）"
        : "单击编辑这一段";

    const top = el("div", "display:flex;align-items:center;gap:5px;min-width:0;");
    const dotColor = used === false ? "#F44336" : "#4CAF50";
    const dot = el("div", [
        "flex:0 0 auto", "width:8px", "height:8px", "border-radius:50%",
        `background:${dotColor}`, `box-shadow:0 0 5px ${used === false ? "rgba(244,67,54,.85)" : "rgba(76,175,80,.85)"}`,
    ].join(";"));
    dot.title = used === false ? "未使用（超出音频时长）" : "使用中";
    top.appendChild(dot);
    top.appendChild(el("div", [
        "flex:0 0 auto", "font-size:10px", "font-weight:700", "padding:1px 6px",
        "border-radius:4px", "background:#35507d", "color:#cfe0ff",
    ].join(";"), `段${index + 1}`));
    top.appendChild(el("div", [
        "flex:1 1 auto", "text-align:right", "font-size:13px", "font-weight:700",
        "font-variant-numeric:tabular-nums", "color:var(--jz-text-strong, #f0f0f5)",
    ].join(";"), secText(seg.frames)));
    card.appendChild(top);

    card.appendChild(el("div", [
        "font-size:9px", "color:#8f8f9a", "white-space:nowrap", "overflow:hidden",
        "text-overflow:ellipsis",
    ].join(";"), `${seg.frames} 帧 · 图 ${seg.ref}`));

    const summary = String(seg.prompt || "").trim();
    card.appendChild(el("div", [
        "font-size:9px", "line-height:1.3", "color:#a9a9b6", "overflow:hidden",
        "display:-webkit-box", "-webkit-line-clamp:1", "-webkit-box-orient:vertical",
        "word-break:break-word",
    ].join(";"), summary
        ? summary.replace(/\s+/g, " ")
        : (shared ? "（用共用提示词）" : "（空）")));

    const del = el("button", [
        "position:absolute", "top:4px", "right:4px", "opacity:0", "transition:opacity .12s",
        "background:#7a2b2b", "color:#ffdada", "border:none", "border-radius:4px",
        "font-size:10px", "line-height:1", "padding:3px 5px", "cursor:pointer",
    ].join(";"), "✕");
    del.title = "删除这一段";
    del.addEventListener("click", (e) => {
        e.stopPropagation();
        if (total <= 1) return;
        const segs = readSegments(node) || [];
        segs.splice(index, 1);
        writeSegments(node, segs);
    });
    card.appendChild(del);
    card.addEventListener("mouseenter", () => {
        del.style.opacity = "1";
        card.style.borderColor = "#7aa7ff";
    });
    card.addEventListener("mouseleave", () => {
        del.style.opacity = "0";
        card.style.borderColor = "var(--jz-border-accent, #4a6fa5)";
    });
    card.addEventListener("click", () => openSegmentEditor(node, index));
    return card;
}

function buildPlaceholder(node) {
    const card = el("div", [
        "aspect-ratio:2 / 1", "min-width:0", "box-sizing:border-box", "cursor:pointer",
        "display:flex", "flex-direction:column", "align-items:center", "justify-content:center",
        "gap:4px", "padding:8px", "border-radius:8px",
        "border:2px dashed #4a4a55", "background:transparent", "color:#8f8f9a", "text-align:center",
    ].join(";"));
    card.appendChild(el("div", "font-size:16px;", "➕"));
    card.appendChild(el("div", "font-size:10px;line-height:1.35;", "未设置分段"));
    card.appendChild(el("div", "font-size:9px;color:#767680;line-height:1.3;",
        "按「每段时长」自动分段"));
    card.addEventListener("click", () => {
        writeSegments(node, [{ frames: snapOut(5 * FPS, 0, overlapOf(node)), prompt: "", ref: 1 }]);
    });
    return card;
}

// ── 节点内面板 ──

// 每块独立的「框」（模式切换 / 四按钮 / 分段卡片各一块；音频块自带框）
const DH_BOX_CSS = [
    "flex:0 0 auto", "box-sizing:border-box", "padding:6px", "border-radius:8px",
    "background:var(--jz-bg-raise, #26262c)", "border:1px solid var(--jz-border, #3a3a42)",
].join(";");

function buildNodePanel(node) {
    const wrap = el("div", [
        "display:flex", "flex-direction:column", "gap:8px", "padding:2px 0",
        "box-sizing:border-box", "width:100%", "height:100%", "min-height:0", "overflow:hidden",
        "background:transparent",
    ].join(";"));
    wrap.addEventListener("pointerdown", (e) => e.stopPropagation());
    wrap.addEventListener("mousedown", (e) => e.stopPropagation());

    const grid = el("div", [
        "flex:0 0 auto", "display:grid", "grid-template-columns:repeat(3, minmax(0, 1fr))",
        `grid-auto-rows:${BTN_H}px`, "gap:6px",
    ].join(";"));
    const buttons = [
        { label: "🎨 生成参数设置", panel: "video_params" },
        { label: "🎭 采样解码设置", panel: "preference" },
        { label: "💾 生成视频管理", panel: "video_manager" },
    ];
    for (const b of buttons) {
        const btn = el("button", [
            "width:100%", `height:${BTN_H}px`, "box-sizing:border-box",
            "display:flex", "align-items:center", "justify-content:center",
            "border-radius:6px", "border:2px solid #5b9bd5", "background:var(--jz-border, #3a3a42)",
            "color:var(--jz-text-strong, #f0f0f5)", "font-size:14px", "cursor:pointer",
            "white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis",
        ].join(";"), b.label);
        btn.addEventListener("mouseenter", () => { btn.style.background = "#4a4a4a"; });
        btn.addEventListener("mouseleave", () => { btn.style.background = "var(--jz-border, #3a3a42)"; });
        btn.addEventListener("click", () => openModal(node, b.panel));
        grid.appendChild(btn);
    }

    // ① 音频区（本节点自带：文件 + 开始时间 + 时长 + 试听 + 波形）
    const audioSt = buildAudioBlock(node);
    wrap.appendChild(audioSt);

    // ② 五个按钮同一块框：第一排是模式切换（一镜到底 / 分镜生成），第二排是三个设置按钮
    const modeRow = el("div", [
        "flex:0 0 auto", "display:grid", "grid-template-columns:repeat(2, minmax(0, 1fr))",
        `grid-auto-rows:${BTN_H}px`, "gap:6px",
    ].join(";"));
    const modeBtns = {};
    for (const m of [MODE_LONG, MODE_CUT]) {
        const b = el("button", [
            "width:100%", `height:${BTN_H}px`, "box-sizing:border-box",
            "display:flex", "align-items:center", "justify-content:center",
            "border-radius:6px", "border:2px solid #5b9bd5", "cursor:pointer",
            "font-size:14px", "white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis",
        ].join(";"), m);
        b.title = m === MODE_LONG
            ? "一镜到底：按段采样 + 重叠窗口混合，段内无剪辑点，段间用尾部 latent 衔接"
            : "分镜生成：每段独立采样，段与段之间是硬切（适合 MV 换镜头）";
        b.addEventListener("click", () => {
            patchSettings(node, (cur) => { cur.gen_params.mode = m; });
            renderAll(node);
        });
        modeRow.appendChild(b);
        modeBtns[m] = b;
    }

    const btnBox = el("div", DH_BOX_CSS);
    btnBox.style.cssText += ";display:flex;flex-direction:column;gap:6px;";
    btnBox.addEventListener("pointerdown", (e) => e.stopPropagation());
    btnBox.appendChild(modeRow);
    btnBox.appendChild(grid);
    wrap.appendChild(btnBox);

    // ③ 只读方案行：直接贴在节点表面，不放进任何框
    const info = el("div", [
        "flex:0 0 auto", "font-size:10px", "line-height:1.5", "color:var(--jz-warn, #d0a44c)",
        "white-space:pre-line", "word-break:break-all", "overflow:hidden", "min-height:26px",
    ].join(";"), "");
    info.title = "当前方案（只读）：模式 / 画布 / 分段 / 锚定 / 采样 / 保存目录";
    wrap.appendChild(info);

    // ⑤ 提示词框（一镜到底）：自己画 textarea，才能紧贴上面的按钮框、并撑满到节点下边栏
    const promptBox = el("div", DH_BOX_CSS);
    promptBox.style.cssText += ";display:flex;flex-direction:column;gap:4px;"
        + "flex:1 1 auto;min-height:88px;overflow:hidden;";
    promptBox.addEventListener("pointerdown", (e) => e.stopPropagation());
    // 标签行：左边「📝 提示词」，右端两个小按钮（默认文本 / 复制文本），与短剧创作节点同款
    const promptHead = el("div", "flex:0 0 auto;display:flex;align-items:center;gap:6px;");
    promptHead.appendChild(el("div", "font-size:12px;font-weight:600;"
        + "color:var(--jz-text-strong, #f0f0f5);", "📝 提示词"));
    promptHead.appendChild(el("div", "flex:1 1 auto;"));
    const mkPromptBtn = (text, title) => {
        // 细橙色描边 + 白色文字：贴在深色框里一眼能看见，但不厚重
        const b = el("button", "height:20px;padding:0 8px;border-radius:4px;"
            + "border:1px solid #f59e0b;"
            + "background:var(--jz-float, var(--jz-bg-raise, #2b2b31));"
            + "color:var(--jz-text-strong, #f0f0f5);font-size:11px;cursor:pointer;"
            + "line-height:1;white-space:nowrap;", text);
        b.type = "button";
        if (title) b.title = title;
        b.addEventListener("pointerdown", (e) => e.stopPropagation());
        b.addEventListener("mousedown", (e) => e.stopPropagation());
        b.addEventListener("mouseenter", () => {
            b.style.background = "rgba(245,158,11,.16)";
            b.style.borderColor = "#ffc247";
        });
        b.addEventListener("mouseleave", () => {
            b.style.background = "var(--jz-float, var(--jz-bg-raise, #2b2b31))";
            b.style.borderColor = "#f59e0b";
        });
        return b;
        return b;
    };
    const btnDefault = mkPromptBtn("默认文本", "把提示词恢复成默认的六段式口播模板（会覆盖当前内容）");
    const btnCopy = mkPromptBtn("复制文本", "复制全部提示词文本到剪贴板");
    promptHead.append(btnDefault, btnCopy);
    promptBox.appendChild(promptHead);
    const promptTa = document.createElement("textarea");
    promptTa.className = "jzl-input";
    promptTa.spellcheck = false;
    promptTa.style.cssText = "flex:1 1 auto;min-height:0;width:100%;box-sizing:border-box;resize:none;"
        + "background:var(--jz-bg, #202024);color:var(--jz-text, #d8d8de);"
        + "border:1px solid var(--jz-border, #3a3a42);border-radius:5px;padding:6px 8px;"
        + "line-height:1.55;font-family:inherit;white-space:pre-wrap;outline:none;";
    promptBox.appendChild(promptTa);

    // 「默认文本」：先确认（内容非空且不等于默认时），再写回 widget + textarea
    btnDefault.addEventListener("click", (e) => {
        e.stopPropagation();
        const pw = wOf(node, "prompt");
        const cur = String((pw ? readWidgetValue(pw) : "") || "");
        if (cur.trim() && cur.trim() !== DH_DEFAULT_PROMPT.trim()
            && !window.confirm("用默认六段式口播模板覆盖当前提示词？")) return;
        if (pw) setWidgetValue(pw, DH_DEFAULT_PROMPT);
        promptTa.value = DH_DEFAULT_PROMPT;
        try { node.__jzlUpdateDisplay?.(); } catch (_) {}
    });
    // 「复制文本」：优先 navigator.clipboard；被拒（未聚焦/无权限）或不存在时回退 execCommand
    btnCopy.addEventListener("click", async (e) => {
        e.stopPropagation();
        const text = String(promptTa.value || "");
        const legacyCopy = () => {
            const t = document.createElement("textarea");
            t.value = text;
            t.style.cssText = "position:fixed;left:-9999px;top:0;";
            document.body.appendChild(t);
            t.select();
            const ok = document.execCommand("copy");
            t.remove();
            return ok;
        };
        const done = () => { btnCopy.textContent = "已复制"; setTimeout(() => { btnCopy.textContent = "复制文本"; }, 1200); };
        const fail = () => { btnCopy.textContent = "复制失败"; setTimeout(() => { btnCopy.textContent = "复制文本"; }, 1200); };
        let ok = false;
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(text);
                ok = true;
            }
        } catch (_) {
            ok = false;
        }
        if (!ok) { try { ok = legacyCopy(); } catch (_) { ok = false; } }
        if (ok) done(); else fail();
    });

    let pTimer = null;
    promptTa.addEventListener("keydown", (e) => e.stopPropagation());
    promptTa.addEventListener("input", () => {
        const pw = wOf(node, "prompt");
        if (pw) setWidgetValue(pw, promptTa.value);
        clearTimeout(pTimer);
        pTimer = setTimeout(() => { try { node.__jzlUpdateDisplay?.(); } catch (_) {} }, 250);
    });
    wrap.appendChild(promptBox);

    // ⑥ 分段区：单独一块框（标题 + 卡片网格），撑满剩余高度 → 吸附节点下边栏
    const segBox = el("div", DH_BOX_CSS);
    segBox.style.cssText += ";display:flex;flex-direction:column;gap:6px;"
        + "flex:1 1 auto;min-height:80px;overflow:hidden;";
    segBox.addEventListener("pointerdown", (e) => e.stopPropagation());

    const segHead = el("div", "flex:0 0 auto;display:flex;align-items:center;gap:6px;");
    segHead.appendChild(el("div", "font-size:12px;font-weight:600;color:var(--jz-text-strong, #f0f0f5);",
        "🎬 分段"));
    const count = el("div", [
        "flex:1 1 auto", "font-size:10px", "color:#8f8f9a", "text-align:right",
        "white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis",
    ].join(";"), "");
    segHead.appendChild(count);

    const mkBtn = (label, title, fn) => {
        const b = el("button", [
            "flex:0 0 auto", "font-size:10px", "line-height:1", "padding:4px 7px",
            "border-radius:5px", "cursor:pointer", "border:1px solid #4a4a55",
            "background:#2f2f36", "color:#d8d8de",
        ].join(";"), label);
        b.title = title;
        b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
        return b;
    };
    // ➕ / ➖ 都是「一排」（5 段）
    const btnAdd = mkBtn("➕", "加一排（5 段）", () => {
        node.__jzlDhRows = segRowsOf(node) + 1;
        renderAll(node);
    });
    segHead.appendChild(btnAdd);
    const btnSub = mkBtn("➖", "减一排（5 段）", () => {
        const cur = readSegments(node) || [];
        if (cur.length <= 5) return;   // 最少留一排
        node.__jzlDhRows = segRowsOf(node) - 1;
        renderAll(node);
    });
    segHead.appendChild(btnSub);
    segBox.appendChild(segHead);

    const cards = el("div", [
        "flex:1 1 auto", "min-height:0", "overflow-y:auto", "overflow-x:hidden",
        "display:grid", "grid-template-columns:repeat(5, minmax(0, 1fr))",
        "grid-auto-rows:minmax(0, auto)", "gap:6px", "align-content:start", "padding-right:2px",
    ].join(";"));
    segBox.appendChild(cards);
    wrap.appendChild(segBox);

    node.__jzlDh = {
        wrap, modeBtns, audio: audioSt.__jzlAudioState, info, cards, count,
        btnAdd, btnSub, segHead, segBox, promptBox, promptTa,
    };
    return wrap;
}

function renderAll(node) {
    const st = node.__jzlDh;
    if (!st) return;
    const { gp } = settingsOf(node);
    const cut = (gp.mode || MODE_LONG) === MODE_CUT;

    // 模式按钮：选中项白字高亮，未选中灰字
    for (const m of [MODE_LONG, MODE_CUT]) {
        const b = st.modeBtns?.[m];
        if (!b) continue;
        const on = m === (gp.mode || MODE_LONG);
        b.style.background = on ? "#2d6aa8" : "var(--jz-border, #3a3a42)";
        b.style.borderColor = on ? "#8fd0ff" : "#5b9bd5";
        b.style.color = on ? "#ffffff" : "#9a9aa4";
        b.style.fontWeight = on ? "700" : "400";
    }

    // 一镜到底：提示词框撑满到节点下边栏；分镜生成：换成撑满的分段卡片框
    setWidgetHidden(wOf(node, "prompt"), true);   // 原生提示词 widget 常驻隐藏，改由面板里的 textarea 承载
    // ⚠️ 恢复显示时不能写 ""：那会把行内 display 一起清掉（卡片区变 block → 一张卡占一整行）
    if (st.segBox) st.segBox.style.display = cut ? "flex" : "none";
    if (st.promptBox) st.promptBox.style.display = cut ? "none" : "flex";
    st.cards.style.display = cut ? "grid" : "none";
    rerenderNode(node);

    // 提示词 textarea ↔ prompt widget 双向同步（正在打字时不要回灌，会打断输入）
    if (st.promptTa) {
        const pw0 = wOf(node, "prompt");
        const v = String((pw0 ? readWidgetValue(pw0) : "") || "");
        if (document.activeElement !== st.promptTa && st.promptTa.value !== v) st.promptTa.value = v;
    }

    if (cut) ensureAutoSegments(node);

    const segs = readSegments(node);
    const pw = wOf(node, "prompt");
    const shared = !!String((pw ? readWidgetValue(pw) : "") || "").trim();

    st.info.textContent = infoText(node);
    // 用「累计帧数是否已盖住音频时长」判定哪几段真的会被采样（绿点=用，红点=不用）
    const totalF = Math.max(0, Math.round(audioSecondsOf(node) * FPS));
    let usedCount = 0;
    if (segs && totalF > 0) {
        let acc = 0;
        for (const s of segs) {
            if (acc >= totalF) break;
            acc += Math.max(1, Number(s.frames) || 0);
            usedCount += 1;
        }
    }
    st.count.textContent = segs
        ? `${segs.length} 段 · 用 ${usedCount} 段 · 共 ${secText(segs.reduce((a, s) => a + s.frames, 0))}`
        : "自动分段";
    if (st.btnAdd) st.btnAdd.style.display = cut ? "" : "none";
    if (st.btnSub) {
        const canSub = cut && segs && segs.length > 5;   // 最少留一排（5 段）
        st.btnSub.style.display = cut ? "" : "none";
        st.btnSub.disabled = !canSub;
        st.btnSub.style.opacity = canSub ? "" : "0.4";
        st.btnSub.style.cursor = canSub ? "pointer" : "not-allowed";
    }
    if (st.audio?.syncFromWidgets) st.audio.syncFromWidgets();

    st.cards.innerHTML = "";
    if (!cut) return;
    if (!segs) {
        st.cards.appendChild(buildPlaceholder(node));
        return;
    }
    segs.forEach((seg, i) => st.cards.appendChild(
        buildCard(node, seg, i, segs.length, shared, i < usedCount)));
}

// ══════════════════════════════════════════════════════════════
//  节点音频区：文件 + 上传 + 开始时间 + 音频时长 + 试听 + 波形
// ══════════════════════════════════════════════════════════════

const AUDIO_PAD = 10;
const AUDIO_HANDLE_HIT = 12;
const AUDIO_STEP = 0.05;

function buildAudioBlock(node) {
    const box = el("div", [
        "flex:0 0 auto", "display:flex", "flex-direction:column", "gap:5px",
        "padding:6px", "box-sizing:border-box", "border-radius:6px",
        "background:var(--jz-bg-raise, #26262c)", "border:1px solid var(--jz-border, #3a3a42)",
    ].join(";"));
    box.addEventListener("pointerdown", (e) => e.stopPropagation());
    box.addEventListener("mousedown", (e) => e.stopPropagation());

    // 第 1 行：文件下拉 + 加载音频文件
    const row1 = el("div", "display:flex;align-items:center;gap:5px;min-width:0;");
    row1.appendChild(el("div", "flex:0 0 auto;font-size:11px;color:#9a9aa4;", "🎵"));
    const sel = document.createElement("select");
    sel.className = "jzl-input";
    sel.style.cssText = "flex:1 1 auto;min-width:0;font-size:11px;padding:3px 5px;"
        + "background:var(--jz-bg, #202024);color:var(--jz-text,#d8d8de);"
        + "border:1px solid var(--jz-border,#3a3a42);border-radius:4px;";
    row1.appendChild(sel);
    const upBtn = el("button", [
        "flex:0 0 auto", "font-size:11px", "line-height:1", "padding:4px 7px", "cursor:pointer",
        "border-radius:4px", "border:1px solid #5b9bd5", "background:#2f2f36", "color:#d8d8de",
        "white-space:nowrap",
    ].join(";"), "加载音频文件");
    upBtn.title = "加载音频文件到 ComfyUI/input";
    row1.appendChild(upBtn);
    box.appendChild(row1);

    // 第 2 行：开始时间 / 音频时长（与「面积倍数」同款 ◀ 数值 ▶，原生上下箭头已隐藏）
    const row2 = el("div", "display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap;");
    const durTag = el("div", "flex:1 1 100%;font-size:10px;color:#7fb0ff;text-align:right;"
        + "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;", "");
    durTag.title = "按开始时间 / 音频时长切出来的实际长度";
    const mkStep = (label, name, onChange) => {
        const grp = el("div", "flex:1 1 0;display:flex;align-items:center;gap:4px;min-width:0;");
        grp.appendChild(el("div", "flex:0 0 auto;font-size:11px;color:#9a9aa4;white-space:nowrap;", label));
        const ctl = stepperControl(0, { min: 0, max: 36000, step: AUDIO_STEP }, onChange);
        ctl.style.flex = "1 1 0";
        ctl.style.minWidth = "0";
        for (const b of ctl.querySelectorAll("button")) {
            b.style.width = "18px";
            b.style.height = "22px";
            b.style.fontSize = "10px";
            b.title = `${label} ${b.textContent === "◀" ? "−" : "+"} ${AUDIO_STEP} 秒`;
        }
        const input = ctl.querySelector("input");
        input.dataset.jzlField = name;
        input.style.height = "22px";
        grp.appendChild(ctl);
        row2.appendChild(grp);
        return { grp, input, ctl };
    };
    const stStart = mkStep("开始时间", "start_time", (v) => setStart(v));
    const stDur = mkStep("音频时长", "duration", (v) => setDur(v));
    box.appendChild(row2);
    box.appendChild(durTag);

    // 第 3 行：试听（原生播放按钮 + 进度条，播放范围锁定在选区）
    const audioEl = document.createElement("audio");
    audioEl.controls = true;
    audioEl.preload = "metadata";
    // 不给固定高度：Chrome 原生控件有 ~54px 的最小高度，压死会只剩一截变形
    audioEl.style.cssText = "width:100%;display:block;flex:0 0 auto;min-height:32px;"
        + "box-sizing:border-box;outline:none;";
    box.appendChild(audioEl);

    // 第 4 行：波形（拖拽绿/红线调开始时间与音频时长）
    const cv = document.createElement("canvas");
    cv.style.cssText = "width:100%;height:52px;display:block;border-radius:4px;"
        + "background:#111;cursor:pointer;touch-action:none;";
    cv.title = "拖绿线改「开始时间」，拖红线改「音频时长」，点空白处跳转试听位置";
    box.appendChild(cv);

    const st = {
        box, sel, upBtn,
        inStart: stStart.input, inDur: stDur.input,
        stStart, stDur, durTag, audioEl, cv,
        peaks: null, totalDur: 0, loadedName: "",
    };
    const inStart = st.inStart;
    const inDur = st.inDur;

    // ── 隐藏 widget 读写 ──
    const wFile = () => wOf(node, "audio_file");
    const wStart = () => wOf(node, "start_time");
    const wDur = () => wOf(node, "duration");

    const getStart = () => {
        const w = wStart();
        return Math.max(0, Number(w ? readWidgetValue(w) : 0) || 0);
    };
    const getDur = () => {
        const w = wDur();
        return Math.max(0, Number(w ? readWidgetValue(w) : 0) || 0);
    };
    const setW = (name, val) => {
        const w = wOf(node, name);
        if (!w) return;
        setWidgetValue(w, val);
    };

    const effDur = () => {
        const s = getStart(), d = getDur();
        const total = st.totalDur || 0;
        if (!total) return d || 0;
        return d > 0 ? Math.min(d, Math.max(0, total - s)) : Math.max(0, total - s);
    };

    const syncDurTag = () => {
        const s = effDur();
        const frames = Math.max(0, Math.round(s * FPS));
        durTag.textContent = s > 0 ? `${s.toFixed(2)}s · ${frames} 帧` : "—";
        setW("duration_display", s > 0 ? `${s.toFixed(2)}s（${frames} 帧）` : "");
    };

    st.syncDurTag = syncDurTag;

    // ── 文件列表 ──
    const fillSelect = (files) => {
        const cur = String((wFile() ? readWidgetValue(wFile()) : "") || "none");
        sel.innerHTML = "";
        const opts = ["none"].concat((files || []).filter((f) => f && f !== "none"));
        if (cur && cur !== "none" && !opts.includes(cur)) opts.push(cur);
        for (const f of opts) {
            const o = document.createElement("option");
            o.value = f;
            o.textContent = f === "none" ? "（未选择音频）" : f;
            if (f === cur) o.selected = true;
            sel.appendChild(o);
        }
    };

    const audioUrl = (name) => {
        const q = new URLSearchParams({ filename: name, type: "input", t: String(Date.now()) });
        return api.apiURL("/view?" + q.toString());
    };

    const fetchPeaks = async (name) => {
        st.peaks = null;
        if (!name || name === "none") { st.totalDur = 0; drawWave(); syncDurTag(); return; }
        try {
            const resp = await fetch(api.apiURL("/jzl/audio_waveform"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ filename: name, num_peaks: 4000 }),
            });
            const j = await resp.json();
            st.peaks = j?.peaks || null;
            st.totalDur = Number(j?.duration) || 0;
        } catch (_) {
            st.peaks = null;
        }
        // 时长还没设过（0 = 到文件末尾）→ 落成具体秒数，红/绿线才有东西可拖
        if (st.totalDur > 0 && getDur() <= 0) {
            setW("duration", Number(Math.max(1 / FPS, st.totalDur - getStart()).toFixed(3)));
        }
        syncInputs();
        drawWave();
        syncDurTag();
    };

    const loadSource = (name) => {
        if (!name || name === "none") { st.audioEl.removeAttribute("src"); st.loadedName = ""; st.totalDur = 0; }
        else if (name !== st.loadedName) { st.loadedName = name; st.audioEl.src = audioUrl(name); }
    };

    // ── 波形：和「音频切片V1」完全一致 —— 绿/红线固定在窗口的 10% / 90% 处，
    //   拖完之后线回到原位，变的是中间那段波形（视野跟着选区缩放，两侧各留 12.5% 余量）。
    const clampT = (t) => Math.max(0, Math.min(st.totalDur || 0, t));
    const frameSec = 1 / FPS;
    let drag = null;

    const selRange = () => {
        const total = st.totalDur || 0;
        const s = getStart();
        const e = Math.min(total || (s + effDur()), s + Math.max(frameSec, effDur()));
        return { total, s, e };
    };

    const visMap = () => {
        const { s, e } = selRange();
        const cssW = Math.max(40, Math.round(cv.clientWidth || 200));
        const ww = Math.max(1, cssW - AUDIO_PAD * 2);
        const selW = Math.max(0.02, e - s);
        // ⚠️ 这里**不能**把 sVis 夹到 0 / eVis 夹到 total：夹了绿红线就会跑位。
        //    视野允许越出文件两端，两端画空即可 —— 这样两条线恒定在 10% / 90%。
        const sVis = s - 0.125 * selW;
        const eVis = e + 0.125 * selW;
        const visW = Math.max(0.01, eVis - sVis);
        return {
            cssW, ww, sVis, eVis, visW, selW,
            toCSS: (t) => AUDIO_PAD + ((t - sVis) / visW) * ww,
            toTime: (x) => sVis + ((x - AUDIO_PAD) / ww) * visW,
        };
    };

    const drawWave = () => {
        const dpr = window.devicePixelRatio || 1;
        const vm = visMap();
        const cssW = vm.cssW;
        const cssH = Math.max(30, Math.round(cv.clientHeight || 52));
        if (cv.width !== Math.round(cssW * dpr) || cv.height !== Math.round(cssH * dpr)) {
            cv.width = Math.round(cssW * dpr);
            cv.height = Math.round(cssH * dpr);
        }
        const ctx = cv.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cssW, cssH);
        ctx.fillStyle = "#111";
        ctx.fillRect(0, 0, cssW, cssH);

        const { total, s, e } = selRange();
        const mid = cssH / 2;

        if (!st.peaks || st.peaks.length < 2 || total <= 0) {
            ctx.fillStyle = "#2a2a30";
            ctx.fillRect(AUDIO_PAD, mid - 4, vm.ww, 8);
            ctx.fillStyle = "#666";
            ctx.font = "10px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(st.loadedName ? "波形加载中…" : "未选择音频", cssW / 2, mid + 3);
            ctx.textAlign = "start";
            return;
        }

        const n = st.peaks.length;
        let absMax = 0.001;
        for (let i = 0; i < n; i++) {
            absMax = Math.max(absMax, Math.abs(st.peaks[i][0] || 0), Math.abs(st.peaks[i][1] || 0));
        }

        // 只画视野内的波形；视野可能越出文件两端（那两段留空，正好让绿/红线恒定在图内）
        const cols = Math.max(1, Math.floor(vm.ww));
        for (let c = 0; c < cols; c++) {
            const tAt = vm.sVis + (c / Math.max(1, cols - 1)) * vm.visW;
            if (tAt < 0 || tAt > total) continue;
            const idx = Math.max(0, Math.min(n - 1, Math.round((tAt / total) * (n - 1))));
            const p = st.peaks[idx];
            const y1 = mid - (Math.abs(p[0] || 0) / absMax) * (cssH * 0.44);
            const y2 = mid + (Math.abs(p[1] || 0) / absMax) * (cssH * 0.44);
            ctx.fillStyle = (tAt >= s && tAt <= e) ? "#4FC3F7" : "#4a4a55";
            ctx.fillRect(AUDIO_PAD + c, y1, 1, Math.max(1, y2 - y1));
        }

        // 绿线 = 开始时间，红线 = 开始时间 + 音频时长（拖拽时跟手）
        let gx = vm.toCSS(s);
        let rx = vm.toCSS(e);
        if (drag && drag.type === "start" && typeof drag.tempX === "number") gx = drag.tempX;
        if (drag && drag.type === "end" && typeof drag.tempX === "number") rx = drag.tempX;
        if (gx > rx) { const tmp = gx; gx = rx; rx = tmp; }

        ctx.fillStyle = "rgba(0,0,0,0.55)";
        ctx.fillRect(0, 0, Math.max(0, gx), cssH);
        ctx.fillRect(Math.min(cssW, rx), 0, Math.max(0, cssW - rx), cssH);
        ctx.fillStyle = "#4CAF50"; ctx.fillRect(gx - 1.5, 0, 3, cssH);
        ctx.fillStyle = "#F44336"; ctx.fillRect(rx - 1.5, 0, 3, cssH);

        // 播放指针
        if (st.audioEl.readyState >= 1 && st.audioEl.currentTime > 0) {
            const px = vm.toCSS(st.audioEl.currentTime);
            if (px >= AUDIO_PAD && px <= cssW - AUDIO_PAD) {
                ctx.fillStyle = "#fff";
                ctx.fillRect(px - 1, 0, 2, cssH);
            }
        }

        ctx.fillStyle = "#fff";
        ctx.font = "bold 10px sans-serif";
        ctx.fillText(`${s.toFixed(2)}s`, Math.max(AUDIO_PAD + 3, gx + 4), 12);
        const et = `${e.toFixed(2)}s`;
        const ew = ctx.measureText(et).width;
        ctx.fillText(et, Math.min(cssW - AUDIO_PAD - ew - 3, rx - ew - 5), 12);
    };
    st.drawWave = drawWave;

    const syncInputs = () => {
        if (document.activeElement !== inStart) inStart.value = String(Number(getStart().toFixed(2)));
        if (document.activeElement !== inDur) inDur.value = String(Number(getDur().toFixed(2)));
    };

    const commitDrag = () => {
        if (!drag || typeof drag.tempX !== "number") { drag = null; return; }
        const vm = visMap();
        const t = clampT(vm.toTime(drag.tempX));
        const s0 = getStart();
        const total = st.totalDur || 0;
        // 拖绿线只改开始时间、拖红线只改音频时长 —— 两者互不牵连
        if (drag.type === "start") {
            const hi = total ? Math.max(0, total - frameSec) : Infinity;
            setW("start_time", Number(Math.max(0, Math.min(t, hi)).toFixed(3)));
        } else {
            const hi = total ? Math.max(frameSec, total - s0) : Infinity;
            setW("duration", Number(Math.max(frameSec, Math.min(t - s0, hi)).toFixed(3)));
        }
        drag = null;
        syncInputs();
        syncDurTag();
        drawWave();
        try { node.__jzlUpdateDisplay?.(); } catch (_) {}
    };

    // ── 交互：沿用 XB「音频切片V1」那套 mousedown + window mousemove/mouseup ──
    //   坐标必须换算回「画布内部坐标系」：ComfyUI 会给节点套缩放 transform，
    //   getBoundingClientRect() 拿到的是屏幕尺寸，直接当画布坐标用就会和画面错位。
    const toCanvasX = (clientX) => {
        const r = cv.getBoundingClientRect();
        const cssW = Math.max(1, Math.round(cv.clientWidth || 200));
        return (clientX - r.left) * (cssW / Math.max(1, r.width));
    };
    const localX = (ev) => toCanvasX(ev.clientX);
    const handleAt = (mx) => {
        if (!(st.totalDur > 0)) return null;
        const vm = visMap();
        const { s, e } = selRange();
        if (Math.abs(mx - vm.toCSS(s)) <= AUDIO_HANDLE_HIT) return "start";
        if (Math.abs(mx - vm.toCSS(e)) <= AUDIO_HANDLE_HIT) return "end";
        return null;
    };

    cv.addEventListener("mousedown", (ev) => {
        if (!(st.totalDur > 0)) return;
        ev.stopPropagation();
        ev.preventDefault();
        const mx = localX(ev);
        const hit = handleAt(mx);
        if (hit) {
            drag = { type: hit, tempX: mx };
            cv.style.cursor = "ew-resize";
            drawWave();
            return;
        }
        // 点波形空白处 → 在选区内跳转试听位置
        const vm = visMap();
        const { s, e } = selRange();
        const t = clampT(vm.toTime(mx));
        if (t >= s && t <= e && st.audioEl.readyState >= 1) st.audioEl.currentTime = t;
        drawWave();
    });

    window.addEventListener("mousemove", (ev) => {
        if (!cv.isConnected) return;
        const r = cv.getBoundingClientRect();
        const inside = ev.clientX >= r.left && ev.clientX <= r.right
            && ev.clientY >= r.top && ev.clientY <= r.bottom;
        if (drag) {
            const mx = toCanvasX(ev.clientX);
            const maxX = Math.max(AUDIO_PAD, Math.round(cv.clientWidth || 200) - AUDIO_PAD);
            drag.tempX = Math.max(AUDIO_PAD, Math.min(maxX, mx));
            drawWave();
            return;
        }
        if (!inside) return;
        cv.style.cursor = handleAt(localX(ev)) ? "ew-resize" : "pointer";
    });

    window.addEventListener("mouseup", () => {
        if (!drag) return;
        if (!cv.isConnected) { drag = null; return; }
        commitDrag();
        cv.style.cursor = "pointer";
    });

    // ── 试听锁定在选区：播放时越过红线就停下并回到绿线 ──
    const playBounds = () => {
        const s0 = getStart();
        return { s0, e0: s0 + Math.max(frameSec, effDur()) };
    };
    st.audioEl.addEventListener("play", () => {
        const { s0, e0 } = playBounds();
        const t = st.audioEl.currentTime;
        if (t < s0 || t >= e0) st.audioEl.currentTime = s0;
    });
    st.audioEl.addEventListener("timeupdate", () => {
        const { s0, e0 } = playBounds();
        const t = st.audioEl.currentTime;
        if (e0 > s0 && t >= e0 - 0.02) {
            st.audioEl.pause();
            st.audioEl.currentTime = s0;
        } else if (t < s0 - 0.05) {
            st.audioEl.currentTime = s0;
        }
        drawWave();
    });
    st.audioEl.addEventListener("seeked", () => drawWave());
    st.audioEl.addEventListener("loadedmetadata", () => {
        if (!st.totalDur && Number.isFinite(st.audioEl.duration)) st.totalDur = st.audioEl.duration;
        syncDurTag();
        drawWave();
    });

    // ── 交互 ──
    sel.addEventListener("change", () => {
        const name = sel.value;
        setW("audio_file", name);
        loadSource(name);
        fetchPeaks(name);
    });

    const fi = document.createElement("input");
    fi.type = "file";
    fi.accept = "audio/*";
    fi.style.display = "none";
    document.body.appendChild(fi);
    fi.addEventListener("change", async () => {
        if (!fi.files || !fi.files.length) return;
        const body = new FormData();
        body.append("image", fi.files[0]);
        body.append("type", "input");
        try {
            const resp = await fetch(api.apiURL("/upload/image"), { method: "POST", body });
            const j = await resp.json();
            const name = j?.name || fi.files[0].name;
            await refreshList();
            sel.value = name;
            setW("audio_file", name);
            loadSource(name);
            fetchPeaks(name);
        } catch (e) {
            console.error("[JZL 数字人] 加载音频文件失败", e);
        } finally {
            fi.value = "";
        }
    });
    upBtn.addEventListener("click", () => fi.click());

    // ── 开始时间 / 音频时长：各自独立，互不牵连 ──
    //   改开始时间 → 只动 start_time（保证 start+duration ≤ 全长时不切 start）
    //   改音频时长 → 只动 duration（保证 duration ≥ 1 帧且不越过全长）
    let syncTimer = null;
    const afterTimeChange = () => {
        syncInputs();
        syncDurTag();
        drawWave();
        clearTimeout(syncTimer);
        syncTimer = setTimeout(() => {
            try { node.__jzlUpdateDisplay?.(); } catch (_) {}
        }, 120);
    };
    const setStart = (v) => {
        const total = st.totalDur || 0;
        // 只动开始时间，绝不改音频时长：超出片尾就由 effDur()/红线自动截短
        const hi = total ? Math.max(0, total - frameSec) : Infinity;
        const ns = Math.max(0, Math.min(Number(v) || 0, hi));
        setW("start_time", Number(ns.toFixed(3)));
        afterTimeChange();
    };
    const setDur = (v) => {
        const total = st.totalDur || 0;
        const hi = total ? Math.max(frameSec, total - getStart()) : Infinity;
        const nd = Math.max(frameSec, Math.min(Number(v) || 0, hi));
        setW("duration", Number(nd.toFixed(3)));
        afterTimeChange();
    };
    st.setStart = setStart;
    st.setDur = setDur;

    const refreshList = async () => {
        try {
            const resp = await fetch(api.apiURL("/jzl/audio_list"));
            const j = await resp.json();
            fillSelect(j?.files || []);
        } catch (_) {
            fillSelect([]);
        }
    };
    st.refreshList = refreshList;
    st.getStart = getStart;
    st.effDur = effDur;

    st.syncFromWidgets = () => {
        const name = String((wFile() ? readWidgetValue(wFile()) : "") || "none");
        if (sel.value !== name) sel.value = name;
        syncInputs();
        loadSource(name);
        syncDurTag();
        drawWave();
    };

    // 初次填充 + 载入
    fillSelect([]);
    refreshList().then(() => {
        st.syncFromWidgets();
        const name = String((wFile() ? readWidgetValue(wFile()) : "") || "none");
        if (name && name !== "none") fetchPeaks(name);
    });

    box.__jzlAudioState = st;
    return box;
}

// ══════════════════════════════════════════════════════════════
//  面板：🎨 生成参数设置（画面 / 分段 / 二采放大）
// ══════════════════════════════════════════════════════════════

function renderDhGenPanel(c, s, d, node) {
    const gp = s.gen_params;
    renderAutoSave(c, s);
    const touch = () => { try { node?.__jzlUpdateDisplay?.(); } catch (_) {} };
    // 面板内的「说明」行（整段函数通用，必须在使用前定义）
    const hint = (text) => el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", text);
    let syncSecRef = null;

    c.append(makeSectionTitle("画面"));
    const resLine = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", "");
    const syncRes = () => {
        const [rw, rh] = jzlCalcResolution("16:9 (Widescreen)", Number(gp.megapixels) || 0.4);
        resLine.textContent = `生成分辨率 = 锚定图宽高比 × ${Number(gp.megapixels).toFixed(2)}MP`
            + `（32 对齐）。参考 16:9 时约 ${rw}×${rh}；小显存建议 0.2~0.4`;
        if (syncSecRef) syncSecRef();
    };
    c.append(field("百万像素", stepperControl(gp.megapixels, { min: 0.1, max: 4.0, step: 0.05 },
        (v) => { gp.megapixels = v; syncRes(); touch(); })));
    syncRes();
    c.append(resLine);

    c.append(makeSectionTitle("分段（模型训练区间 124~362 帧 ≈ 5.2~15 秒）"));
    const segSel = selectControl(SEG_SECONDS_OPTIONS, segLabelOf(gp),
        (v) => { gp.segment_seconds = segSecondsOf(v); syncSegHint(); touch(); });
    c.append(field("每段时长", segSel));
    const segHint = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", "");
    c.append(segHint);
    const syncSegHint = () => {
        const f = _snapSegFrames(gp.segment_seconds);
        segHint.textContent = `单段一次生成上限 ${f} 帧 = ${(f / FPS).toFixed(2)} 秒（自动对齐到模型支持的帧数）。`
            + "\n整片按这个长度切窗：整片混合＝全片一次采样混合；逐段衔接＝逐段独立采样、段首钉上一段尾部 latent。"
            + "显存小就调小（4 秒），显存大可以调大（10~15 秒）。";
    };
    syncSegHint();

    // 分镜生成：段数由「音频时长 / 每段时长」自动决定，这里只读
    const syncSegEnable = () => {
        const cut = (gp.mode || MODE_LONG) === MODE_CUT;
        segSel.disabled = cut;
        segSel.style.opacity = cut ? "0.5" : "";
        segSel.style.cursor = cut ? "not-allowed" : "";
        segSel.title = cut
            ? "分镜生成模式下每段时长只读：段数 = 音频时长 ÷ 每段时长，自动计算。要改请切回「一镜到底」或直接在卡片里改单段时长。"
            : "";
    };
    syncSegEnable();

    c.append(field("重叠帧数", selectControl(
        OVERLAP_CHOICES.map((n) => ({ value: String(n), label: OVERLAP_LABELS[n] })),
        String(gp.overlap_frames ?? OVERLAP),
        (v) => { gp.overlap_frames = Number(v); syncOverlapHint(); touch(); })));
    const ovHint = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", "");
    c.append(ovHint);
    const syncOverlapHint = () => {
        const ov = Number(gp.overlap_frames ?? OVERLAP);
        ovHint.textContent = `每段开头钉上一段最后 ${ov} 帧（≈${(ov / FPS).toFixed(2)}s）的 latent，`
            + "生成后这段重叠帧会被裁掉 → 段与段之间动作/姿势连续。"
            + "\n动作越快/越大，建议重叠越多；口播 22 帧足够。";
    };
    syncOverlapHint();

    c.append(makeSectionTitle("段间采样方式"));
    const crossRow = el("div", "display:flex;align-items:center;gap:16px;min-width:0;flex-wrap:wrap;");
    const crossCbs = [];
    for (const opt of CROSS_MODES) {
        const lab = el("label", "display:flex;align-items:center;gap:6px;font-size:13px;"
            + "color:var(--descrip-text,var(--jz-text-dim));cursor:pointer;");
        lab.title = opt.title;
        const cb = el("input", "width:18px;height:18px;accent-color:#f59e0b;cursor:pointer;");
        cb.type = "checkbox";
        cb.checked = (gp.cross_seg || CROSS_MIX) === opt.value;
        cb.addEventListener("change", () => {
            if (cb.checked) {
                gp.cross_seg = opt.value;
                crossCbs.forEach((x) => { if (x !== cb) x.checked = false; });
                touch();
            } else if (crossCbs.every((x) => !x.checked)) {
                cb.checked = true;
            }
        });
        lab.append(cb, el("span", "", opt.value));
        crossRow.append(lab);
        crossCbs.push(cb);
    }
    c.append(field("采样衔接", crossRow));
    c.append(hint("整片一次混合＝全片一条去噪轨迹、窗口重叠区斜坡混合：曝光/色调/纹理最一致（推荐）。\n"
        + "逐段因果衔接＝每段独立采样、段首钉上一段真实尾部 latent：动作最连续，但段间一致性全靠条件引导，\n"
        + "且误差会逐段累积、每段多算一段重叠帧。手/姿势仍有回弹时再切这个。"));

    c.append(makeSectionTitle("二采放大"));
    c.append(field("二采放大方式", selectControl(
        [{ value: "放大倍数", label: "面积倍数（推荐，宽高比自动跟随一采）" },
         { value: "目标分辨率", label: "目标分辨率（固定宽×高，竖屏慎用）" }],
        String(gp.second_mode || "放大倍数"), v => { gp.second_mode = v; syncSecMode(); touch(); })));
    // 三个旋钮都必须顺手刷新「二采画布」预览：只 touch() 的话，◀/▶ 改完预览还停在旧数字
    const fSecW = field("二采目标宽度", stepperControl(Number(gp.second_width ?? 1280),
        { min: 32, max: 4096, step: 32 }, v => { gp.second_width = Math.round(v); syncSecMode(); touch(); }));
    const fSecH = field("二采目标高度", stepperControl(Number(gp.second_height ?? 704),
        { min: 32, max: 4096, step: 32 }, v => { gp.second_height = Math.round(v); syncSecMode(); touch(); }));
    const fSecScale = field("面积倍数", stepperControl(Number(gp.upscale_scale ?? 2.0),
        { min: 1.0, max: 4.0, step: 0.1 }, v => { gp.upscale_scale = v; syncSecMode(); touch(); }));
    c.append(fSecScale, fSecW, fSecH);
    const secBox = el("div", "font-size:11px;color:var(--jz-warn);padding:5px 10px;"
        + "background:var(--comfy-input-bg,var(--jz-bg-raise));border:1px solid var(--border-color,var(--jz-border));"
        + "border-radius:4px;font-variant-numeric:tabular-nums;");
    c.append(field("二采画布", secBox));
    const syncSecMode = () => {
        const isTgt = String(gp.second_mode || "放大倍数") === "目标分辨率";
        fSecW.style.display = isTgt ? "flex" : "none";
        fSecH.style.display = isTgt ? "flex" : "none";
        fSecScale.style.display = isTgt ? "none" : "flex";
        // 预览二采画布：面积倍数模式按一采画布 × sqrt(倍数)，比例永远不变
        try {
            const mp = Number(gp.megapixels ?? 0.4) || 0.4;
            if (isTgt) {
                const tw = Math.round(Number(gp.second_width ?? 1280) / 32) * 32;
                const th = Math.round(Number(gp.second_height ?? 704) / 32) * 32;
                secBox.textContent = `${tw} × ${th}（固定尺寸，比例可能被改）`;
            } else {
                const [W, H] = jzlCalcResolution("16:9 (Widescreen)", mp);
                const s = Math.sqrt(Math.max(1, Number(gp.upscale_scale ?? 2.0)));
                const tw = Math.round(W * s / 32) * 32;
                const th = Math.round(H * s / 32) * 32;
                const a = (tw * th) / Math.max(1, W * H);
                secBox.textContent = `一采面积 × ${Number(gp.upscale_scale ?? 2.0).toFixed(2)}`
                    + `（16:9 时约 ${tw} × ${th}，面积 ${a.toFixed(2)}x）`
                    + (a < 1 ? "　⚠️ 比一采小，只会更糊" : "");
            }
        } catch (_) {
            secBox.textContent = "执行时计算";
        }
    };
    syncSecMode();
    syncSecRef = syncSecMode;
    c.append(el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;",
        "面积倍数 = 二采像素面积 ÷ 一采像素面积。2.0 就是「面积翻倍」（0.4MP → 0.8MP）。\n"
        + "必须 > 1.0 才有提清晰度的意义；< 1.0 等于降级，会更糊。\n"
        + "开关在「🎭 采样解码设置 → 二次采样」里；二采画布按参考图宽高比在执行时算，这里按 16:9 估算。"));

    // ── 身份锚定（原「🧿 人物锚定设置」全部并入本面板）──
    c.append(makeSectionTitle("身份锚定"));
    c.append(field("锚定参考图编号", stepperControl(gp.anchor_ref, { min: 1, max: REF_MAX, step: 1 },
        (v) => { gp.anchor_ref = Math.round(v); touch(); })));
    c.append(hint("对应 Autogrow 的 ref_image_0..8 → 提示词里是 <Picture N>。\n"
        + "「分镜生成」模式下每段可在卡片里单独指定锚定图；没指定就用这里的值。"));

    // 参考图锚定：二选一（方形勾选单选，与「空间分块」完全一致）
    // 「每窗口锚定」已废弃：它会把参考图钉在每个窗口起点 → 每 N 帧姿势被拽回参考姿态。
    const ANCHOR_MODES = [ANCHOR_FIRST, ANCHOR_NONE];
    const anchorRow = el("div", "display:flex;align-items:center;gap:16px;min-width:0;flex-wrap:wrap;");
    const anchorCbs = [];
    for (const val of ANCHOR_MODES) {
        const lab = el("label", "display:flex;align-items:center;gap:6px;font-size:13px;"
            + "color:var(--descrip-text,var(--jz-text-dim));cursor:pointer;");
        const cb = el("input", "width:18px;height:18px;accent-color:#f59e0b;cursor:pointer;");
        cb.type = "checkbox";
        cb.checked = normAnchor(gp.anchor) === val;
        cb.addEventListener("change", () => {
            if (cb.checked) {
                gp.anchor = val;
                anchorCbs.forEach((x) => { if (x !== cb) x.checked = false; });
                touch();
            } else if (anchorCbs.every((x) => !x.checked)) {
                cb.checked = true;   // 保持至少一个选中
            }
        });
        lab.append(cb, el("span", "", val));
        anchorRow.append(lab);
        anchorCbs.push(cb);
    }
    c.append(field("参考图锚定", anchorRow));
    c.append(hint("仅首帧＝整片第 0 帧钉参考图（推荐，锁身份/构图起点）；"
        + "不锚定＝参考图只进文本编码器（A/B 用）。\n"
        + "后续每一段都靠「上一段真实尾部 latent」续接，不再钉参考图 → 手/姿势不会被拽回去。"));

    c.append(makeSectionTitle("口型"));
    c.append(field("音频引导", checkboxControl(!!gp.audio_guide,
        "把该窗口的音频片作为口型条件", (v) => { gp.audio_guide = !!v; touch(); })));
    c.append(hint("实测开销约为参考图锚定的 3%，建议保持开启。"));

    c.append(makeSectionTitle("分镜默认卡片数"));
    c.append(field("默认分块数", stepperControl(Number(gp.default_blocks ?? 30),
        { min: 10, max: 300, step: 10 }, (v) => {
            gp.default_blocks = Math.max(10, Math.round(Number(v) / 10) * 10);
            syncBlocksHint();
            touch();
        })));
    const blocksHint = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", "");
    c.append(blocksHint);
    const syncBlocksHint = () => {
        const n = Math.max(10, Math.round(Number(gp.default_blocks ?? 30) / 10) * 10);
        blocksHint.textContent = `「分镜生成」模式下最少切 ${n} 段（四舍五入对齐 10 的倍数，一排 5 个 → ${Math.ceil(n / 5)} 排）。`
            + "\n音频更长时以音频时长算出的段数为准（谁大用谁）。";
    };
    syncBlocksHint();

    c.append(makeSectionTitle("说明"));
    c.append(el("div", "font-size:12px;color:var(--descrip-text,var(--jz-text-dim));line-height:1.9;",
        "· 跨批（超显存才分批）一律把上一批真实尾部 latent 钉进下一批首帧 → 批与批之间动作连续。\n"
        + "· 参考图只钉整片第 0 帧（避免每隔一段被拽回参考姿态）；身份恒由 <Picture N> 参考块提供。\n"
        + "· 音频始终用 noise_mask=0 锁死，成片直接使用源音频，口型逐字对齐。"));
}

function renderDhPromptPanel(c, s, d, node) {
    const pw = (node.widgets || []).find((w) => w.name === "prompt");
    const cur = String((pw ? readWidgetValue(pw) : "") || "");

    const head = el("div", "display:flex;align-items:center;gap:8px;margin-bottom:8px;");
    head.append(el("span", "font-size:13px;color:var(--jz-text-strong);font-weight:600;", "共用提示词"));
    head.append(el("span", "flex:1 1 auto;"));
    const sizeLabel = el("span", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));", "");
    const ta = document.createElement("textarea");
    ta.className = "jzl-input";
    ta.spellcheck = false;
    ta.value = cur;
    ta.style.cssText = "width:100%;height:46vh;min-height:260px;box-sizing:border-box;resize:vertical;"
        + "background:var(--comfy-input-bg,var(--jz-bg-raise));color:var(--fg-color,var(--jz-text));"
        + "border:1px solid var(--border-color,var(--jz-border));border-radius:5px;"
        + "padding:8px 10px;line-height:1.6;font-family:inherit;white-space:pre-wrap;";
    const applyZoom = (px) => {
        const v = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(px)));
        ta.style.fontSize = `${v}px`;
        sizeLabel.textContent = `字号 ${v}px`;
        try { localStorage.setItem(ZOOM_KEY, String(v)); } catch (_) {}
    };
    const mkZoomBtn = (label, title, delta) => {
        const b = el("button", "width:28px;height:26px;border-radius:5px;cursor:pointer;"
            + "border:1px solid var(--border-color,var(--jz-border));"
            + "background:var(--jz-bg-raise);color:var(--jz-text-strong);font-size:12px;", label);
        b.title = title;
        b.addEventListener("click", () => {
            applyZoom(parseInt(ta.style.fontSize || String(zoomGet()), 10) + delta);
        });
        return b;
    };
    head.append(mkZoomBtn("A−", "缩小字号", -1), sizeLabel, mkZoomBtn("A+", "放大字号", +1));
    c.append(head);
    c.append(ta);
    applyZoom(zoomGet());

    ta.addEventListener("input", () => {
        if (pw) setWidgetValue(pw, ta.value);
    });

    c.append(el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin-top:8px;line-height:1.7;white-space:pre-line;",
        "· 这里就是节点表面那个「共用提示词」，两边同步。\n"
        + "· 每段的提示词在「🎬 分段」卡片里单独填写；留空 = 用这份。\n"
        + "· 字号只影响本编辑框（A− / A+），会记住你上次的选择。"));
}

// ══════════════════════════════════════════════════════════════
//  分段编辑弹窗
// ══════════════════════════════════════════════════════════════

const EDITOR_ID = "jzl-dh-seg-editor";

function closeEditor() {
    document.getElementById(EDITOR_ID)?.remove();
    if (closeEditor._esc) {
        window.removeEventListener("keydown", closeEditor._esc);
        closeEditor._esc = null;
    }
}
closeEditor._esc = null;

function openSegmentEditor(node, index) {
    closeEditor();
    const segs = readSegments(node) || [];
    const seg = segs[index];
    if (!seg) return;

    const overlay = el("div", "position:fixed;inset:0;background:rgba(0,0,0,.78);z-index:99999;"
        + "display:flex;align-items:center;justify-content:center;overflow:auto;");
    overlay.id = EDITOR_ID;
    overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) closeEditor(); });

    // 与「🎨 生成参数设置」等设置弹窗同尺寸（width 820 / height 90vh / 头-体-脚三段式）
    const dialog = el("section", "background:var(--jz-bg,#202024);"
        + "border-radius:8px;width:820px;height:90vh;max-height:90vh;"
        + "display:flex;flex-direction:column;box-shadow:0 20px 40px rgba(0,0,0,.6);flex:0 0 auto;");
    dialog.className = "jzl-modal";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    overlay.appendChild(dialog);

    const head = el("div", "padding:20px;border-bottom:1px solid var(--border-color,var(--jz-border));");
    const title = el("div", "font-size:18px;font-weight:700;color:var(--fg-color,var(--jz-text-strong));",
        `🎬 第 ${index + 1} / ${segs.length} 段`);
    head.append(title);
    head.append(el("div", "font-size:12px;color:var(--descrip-text,var(--jz-text-dim));margin-top:5px;",
        "编辑本段时长 / 帧数 / 锚定图 / 提示词；提示词留空 = 使用节点上的「共用提示词」。"));
    dialog.setAttribute("aria-label", title.textContent);
    dialog.appendChild(head);

    const box = el("div", "padding:16px 20px;overflow-y:auto;overflow-x:hidden;flex:1 1 auto;min-height:0;"
        + "display:flex;flex-direction:column;gap:10px;color:var(--jz-text,#d8d8de);");
    dialog.appendChild(box);

    const rowCss = "display:flex;align-items:center;gap:8px;";
    const labCss = "flex:0 0 72px;font-size:12px;color:var(--descrip-text,var(--jz-text-dim));";
    const mkRow = (label) => {
        const row = el("div", rowCss);
        row.appendChild(el("div", labCss, label));
        return row;
    };
    // 与「面积倍数」同款 ◀ 数值 ▶（原生上下箭头由 jzl-count-input 隐藏）
    const mkArrowInput = (row, unit, opts, onChange) => {
        const ctl = stepperControl(opts.value, opts, onChange);
        row.appendChild(ctl);
        row.appendChild(el("div", "flex:0 0 auto;font-size:11px;color:var(--jz-text-dim);", unit));
        return ctl.querySelector("input");
    };

    let syncing = false;
    const rowSec = mkRow("时长");
    const inSec = mkArrowInput(rowSec, "秒", {
        value: Number((seg.frames / FPS).toFixed(2)),
        min: SEG_MIN_FRAMES / FPS,
        max: SEG_MAX_FRAMES / FPS,
        step: GROUP / FPS,
    }, (v) => {
        if (syncing) return;
        syncing = true;
        inFrame.value = String(Math.max(0, Math.round(v * FPS)));
        syncing = false;
        updHint();
    });
    box.appendChild(rowSec);

    const rowFrame = mkRow("帧数");
    const inFrame = mkArrowInput(rowFrame, "帧", {
        value: seg.frames,
        min: SEG_MIN_FRAMES,
        max: SEG_MAX_FRAMES,
        step: GROUP,
    }, (v) => {
        if (syncing) return;
        syncing = true;
        inSec.value = (Math.max(0, Number(v) || 0) / FPS).toFixed(2);
        syncing = false;
        updHint();
    });
    box.appendChild(rowFrame);

    const hint = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));line-height:1.6;");
    function updHint() {
        const want = snapOut(Number(inFrame.value) || 0, index, overlapOf(node));
        hint.textContent = `实际生效 ${want} 帧 = ${secText(want)}`
            + `（模型帧网格 5+17k，单段 ${SEG_MIN_FRAMES}~${SEG_MAX_FRAMES} 帧）`;
    }
    updHint();
    box.appendChild(hint);

    const rowRef = mkRow("锚定图");
    const selRef = document.createElement("select");
    selRef.className = "jzl-input";
    selRef.style.flex = "1 1 auto";
    for (let i = 1; i <= REF_MAX; i++) {
        const o = document.createElement("option");
        o.value = String(i);
        o.textContent = `图${i}`;
        if (i === seg.ref) o.selected = true;
        selRef.appendChild(o);
    }
    rowRef.appendChild(selRef);
    box.appendChild(rowRef);

    box.appendChild(el("div", "font-size:12px;color:var(--descrip-text,var(--jz-text-dim));",
        "本段提示词（留空 = 使用节点上的「共用提示词」）"));
    const ta = document.createElement("textarea");
    ta.className = "jzl-input";
    ta.style.cssText = "width:100%;box-sizing:border-box;flex:1 1 auto;min-height:160px;resize:vertical;"
        + "line-height:1.55;font-family:inherit;white-space:pre-wrap;";
    ta.placeholder = "留空 = 使用节点上的「共用提示词」";
    ta.value = seg.prompt || "";
    box.appendChild(ta);

    const foot = el("div", "display:flex;gap:8px;align-items:center;padding:15px 20px;"
        + "border-top:1px solid var(--border-color,var(--jz-border));flex:0 0 auto;");
    const mkBtn = (label, css, fn) => {
        const b = document.createElement("button");
        b.className = "jzl-input";
        b.style.cssText = "cursor:pointer;font-size:12px;padding:6px 14px;" + (css || "");
        b.textContent = label;
        b.addEventListener("click", fn);
        return b;
    };
    foot.appendChild(mkBtn("🗑 删除本段", "color:#ff8a8a;", () => {
        if (segs.length <= 1) return;
        segs.splice(index, 1);
        writeSegments(node, segs);
        closeEditor();
    }));
    foot.appendChild(el("div", "flex:1 1 auto;"));
    foot.appendChild(mkBtn("取消", "", closeEditor));
    foot.appendChild(mkBtn("保存", "background:#2d6cdf;color:#fff;border-color:#2d6cdf;", () => {
        segs[index] = {
            frames: snapOut(Number(inFrame.value) || 0, index, overlapOf(node)),
            prompt: String(ta.value || ""),
            ref: Math.max(1, Math.round(Number(selRef.value) || 1)),
        };
        writeSegments(node, segs);
        closeEditor();
    }));
    dialog.appendChild(foot);

    document.body.appendChild(overlay);
    closeEditor._esc = (e) => { if (e.key === "Escape") closeEditor(); };
    window.addEventListener("keydown", closeEditor._esc);
    setTimeout(() => { try { ta.focus(); } catch (_) {} }, 30);
}

// ══════════════════════════════════════════════════════════════
//  节点初始化
// ══════════════════════════════════════════════════════════════

function setupPanel(node) {
    if (node.__jzlDh) return;
    ensureManagerStyle();

    for (const w of node.widgets || []) {
        if (!w || !HIDDEN_WIDGETS.includes(w.name)) continue;
        w.hidden = true;
        if (!w.options) w.options = {};
        w.options.hidden = true;
        w.computeSize = () => [0, -4];
    }
    try { if (Array.isArray(node.widgets)) node.widgets = node.widgets.slice(); } catch (_) {}

    const container = buildNodePanel(node);
    // 面板撑满节点：内容里「提示词框 / 分段框」各自 flex:1 撑到节点下边栏，
    // 其余块都是 flex:0 0 auto，所以只有那一块会跟着节点长（状态行不会）。
    const dom = node.addDOMWidget?.(PANEL_WIDGET, "JZL_DH_PANEL", container, {
        serialize: false,
        hideOnZoom: false,
        getMinHeight: () => 320,
        getHeight: () => "100%",
    });
    if (dom) {
        dom.serialize = false;
        dom.options = dom.options || {};
        dom.options.serialize = false;
        try { delete dom.computeSize; } catch (_) { dom.computeSize = undefined; }
    }

    // 面板放到「共用提示词」上面（提示词固定留在节点表面）
    try {
        const arr = node.widgets;
        const i = arr.indexOf(dom);
        if (i > -1) {
            arr.splice(i, 1);
            const ti = arr.findIndex((w) => w.name === "prompt");
            arr.splice(ti < 0 ? arr.length : ti, 0, dom);
        }
    } catch (_) {}

    // 共用提示词变化→卡片摘要（「（用共用提示词）」）与方案行刷新
    const pw = wOf(node, "prompt");
    // 老工作流里 prompt 存的是空串：补上默认六段式提示词（后端 execute 也会兜底同一份）
    if (pw && !String(pw.value ?? "").trim()) setWidgetValue(pw, DH_DEFAULT_PROMPT);
    if (pw) {
        const orig = pw.callback;
        pw.callback = function () {
            const r = orig?.apply(this, arguments);
            try { renderAll(node); } catch (_) {}
            return r;
        };
    }

    try {
        if ((Number(node.size?.[1]) || 0) < 560) node.setSize?.([node.size?.[0] || 400, 560]);
    } catch (_) {}

    // 面板/音频区改动后统一走这里刷新（模式、段数、方案行、卡片摘要）
    try { node.__jzlUpdateDisplay = () => { try { renderAll(node); } catch (_) {} }; } catch (_) {}

    renderAll(node);
}

// ── 注册：共用弹窗 + 本节点的一个专属面板 ──
registerSwapLikeType(NODE_TYPE);                 // 共用函数据此判定「按这套布局处理」
registerPanelLabels(NODE_TYPE, {
    video_params: "🎨 生成参数设置",
    preference: "🎭 采样解码设置",
    video_manager: "💾 生成视频管理",
});
registerPanelOverride(NODE_TYPE, {
    // ⚠️ 回调签名固定 (c, s, d, node)：buildModal 传 4 个参数
    // 身份锚定 / 口型也并进了这里（原「🧿 人物锚定设置」已合并）
    video_params: (c, s, d, node) => renderDhGenPanel(c, s, d, node),
    // preference / video_manager 不覆盖 → 直接用共用实现（与视频编辑完全一致）
});
registerSettingsHook(NODE_TYPE, {
    defaults: dhDefaults,
    prune: pruneDhSettings,
});

// 💾 生成视频管理：本节点专属的「保存分段视频」勾选（挂在共用面板的附加位上）
registerVideoManagerExtra(NODE_TYPE, (c, node, settings) => {
    const save = settings.save || (settings.save = { segments: false });
    const touch = () => { try { node?.__jzlUpdateDisplay?.(); } catch (_) {} };
    c.append(makeSectionTitle("分段视频"));
    c.append(field("保存分段视频", checkboxControl(!!save.segments,
        "勾上 = 除了成片，额外把每段采样结果单独存一份到 <视频名称>_分段/ 子目录；不勾 = 只留成片块文件",
        (v) => { save.segments = !!v; touch(); })));
    c.append(el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;",
        "勾上后，每段采样完就在「分段输出」目录下再存一份：output/视频/数字人_分段/数字人_分段1_00001.mp4、分段2…\n"
        + "· 是成片块文件的副本（同一份画面/音频，已混合好、已裁掉重叠帧），纯文件复制 → 不额外编码、几乎不占时间。\n"
        + "· 满足「整片用拼接保存、又想单独看/留着每一段」的场景；不勾则只留成片块文件。"));
});

app.registerExtension({
    name: "JZL.DigitalHuman.Panel",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData?.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            try { setupPanel(this); } catch (e) { console.error("[JZL 数字人] 面板初始化失败", e); }
            return result;
        };

        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            const result = onConfigure?.apply(this, arguments);
            setTimeout(() => {
                try {
                    // 载入旧工作流：prompt 可能是空串 → 补默认六段式提示词
                    const pw = wOf(this, "prompt");
                    if (pw && !String(pw.value ?? "").trim()) setWidgetValue(pw, DH_DEFAULT_PROMPT);
                    renderAll(this);
                } catch (_) {}
            }, 0);
            return result;
        };
    },
});

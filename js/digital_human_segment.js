import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import {
    checkboxControl, el, ensureManagerStyle, field, jzlCalcResolution,
    jzlSplitOutPrefix, makeSectionTitle, openModal, readWidgetValue,
    registerPanelLabels, registerPanelOverride, registerSettingsHook, registerSwapLikeType,
    registerVideoManagerExtra,
    jzlBindUIWheel, jzlBuildUIRow, jzlBuildZoomRow, jzlZoomApplyContainer,
    renderAutoSave, selectControl, setWidgetValue, stepperControl,
} from "./asset_manager.js";

// ============================================================
// JZL_MiniMaxDigitalHumanSegment — 「口播 / MV」节点的独立复刻实验版（改这里不影响原节点）
//   · 3 个设置按钮：🎨 生成参数设置（含身份锚定 / 口型）/ 🎭 采样解码设置 / 💾 生成视频管理
//   · 分段卡片网格（每张 2:1），单击卡片编辑该段时长 / 帧数 / 首尾帧图 / 提示词
//   · 采样解码设置、生成视频管理直接复用共用面板（与视频编辑完全一致）
// ============================================================

/** 轻提示（共用框架的 notify 未导出，这里复刻一份同款）。 */
function notify(msg, type = "success") {
    try {
        if (app?.ui?.toast) { app.ui.toast.add({ text: msg, type }); return; }
    } catch (_) {}
    console.log(`[JZL 数字人分段] ${msg}`);
}


const NODE_TYPE = "JZL_MiniMaxDigitalHumanSegment";
const SEG_WIDGET = "segment_settings";
const PANEL_WIDGET = "jzl_dh_seg_panel";
const FPS = 24;
const GROUP = 17;
const REF_MAX = 9;
const SEG_MIN_FRAMES = 39;
const SEG_MAX_FRAMES = 362;
const OVERLAP = 22;
const BTN_H = 32;
// 节点最小尺寸：面板内容（音频区 + 两排按钮 + 方案行 + 提示词/分段框）至少要这么高，
// 否则框会被挤出节点。撑到这个尺寸后，滚动只发生在提示词框 / 卡片区内部。
const MIN_NODE_W = 500;
const MIN_NODE_H = 800;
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

// 「分镜生成」卡片：时长恒在 4~20 秒（吸附到模型 5+17k 帧网格后的帧数区间）
const CARD_MIN_SEC = 4;
const CARD_MAX_SEC = 20;
const CARD_MIN_FRAMES_IDX0 = 5 + GROUP * Math.ceil((CARD_MIN_SEC * FPS - 5) / GROUP);
const CARD_MAX_FRAMES_IDX0 = 5 + GROUP * Math.floor((CARD_MAX_SEC * FPS - 5) / GROUP);
const CARD_MIN_FRAMES = GROUP * Math.ceil(CARD_MIN_SEC * FPS / GROUP);
const CARD_MAX_FRAMES = GROUP * Math.floor(CARD_MAX_SEC * FPS / GROUP);

/** 某一段允许的帧数区间（第 0 段输出 ≡5 mod 17，其余 ≡0 mod 17）。 */
function cardLimits(index) {
    return index === 0
        ? [CARD_MIN_FRAMES_IDX0, CARD_MAX_FRAMES_IDX0]
        : [CARD_MIN_FRAMES, CARD_MAX_FRAMES];
}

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

// 默认共用提示词（与后端 nodes_digital_human_segment.DEFAULT_PROMPT 逐字一致）：
const DH_DEFAULT_PROMPT = [
    "[SHOT_START]",
    "",
    "===H3_PROMPT===",
    "subject_definitions:",
    "<Subject 1> 是 <Picture 1> 中的人物。身份、五官、脸型、发型、发色、肤色、体型、服装与配饰全部以 <Picture 1> 为准；<Picture 1> 是画面内容的初始画面与场景依据。",
    "",
    "summary:",
    "[reference generation + audio driven] <Picture 1> 里的人担任出镜人，跟随输入音频讲话或演唱；口型、换气、停顿、神态与简单手势严格跟随输入音频，外观与身高体型以 <Picture 1> 为准。",
    "",
    "retention_analysis:",
    "<Picture 1>: fully_preserved —— 身份与外观（长相、发型、服装、配饰、配色）。",
    "输入音频: fully_preserved —— 人声、语气、节奏、字句与总时长一字不改，口型严格跟着它走。",
    "镜头与场景: fully_preserved —— 机位固定，景别、景深、构图、背景与灯光全程稳定。",
    "",
    "detailed_description:",
    "<Subject 1> 正面对着镜头，跟随输入音频讲话或演唱，状态松弛真实。张嘴咬字、换气、口型开合与音频逐字精准对齐，嘴型幅度与语速、音节长度匹配；演唱时面部与眼神随旋律有克制的情绪起伏，句间呼吸与停顿自然。允许配合节奏做出克制、简单的日常手部动作（单手轻抬示意、指尖微动、自然手势强调），上半身保持稳重。发型、服装与配饰造型全程锁定，不因动作而变款式、变色或变长度。机位保持固定，画面构图与主体比例全程恒定。灯光均匀、主体清晰，人脸不过曝、无光斑。画面中只有 <Subject 1> 一位出镜人，画面四角与背景保持干净空白。",
    "",
    "[Shot 1] 机位固定，<Subject 1> 跟着输入音频自然讲话或演唱，口型与音频同步。",
    "",
    "overall_soundscape: 声音完全沿用输入音频（原样播放，不重新生成、不改速度、不改音调，不添加额外音效）。",
    "non_diegetic_music: N/A",
    "[SHOT_END]",
].join("\n");

// 剧情版默认提示词（「添加剧情文本」）：与后端 DEFAULT_PROMPT_STORY 逐字一致。
const DH_DEFAULT_PROMPT_STORY = [
    "[SHOT_START]",
    "",
    "===H3_PROMPT===",
    "subject_definitions:",
    "<Subject 1> 是 <Picture 1> 中的主角，（填写主角描述：身份 / 服装 / 体态）。",
    "<Subject 2> 是 <Picture 1> 中的配角，（填写配角描述：身份 / 服装 / 体态；画面只有一位出镜人时删除本行）。",
    "",
    "summary:",
    "[reference generation + audio reuse] 延续 <Picture 1> 中已有的画面与场景继续发展：<Subject 1> 与 <Subject 2> 在原有环境里按本段剧情自然活动；输入音频只作为背景音乐。",
    "",
    "retention_analysis:",
    "<Picture 1>: fully_preserved —— 人物的身份与外观（长相、发型、服装、配饰、配色）与画面场景。",
    "输入音频: fully_preserved —— 仅作为背景音乐（BGM），内容、节奏与时长一字不改。",
    "",
    "detailed_description:",
    "<Subject 1> （填写主角剧情走向…），动作连贯可见。",
    "<Subject 2> （填写配角剧情走向…），动作连贯可见；没有配角时删除本行。",
    "两人之间的位置与朝向保持自然，（填写互动关系，例如：隔着一张木桌相对而坐，偶尔对视）。",
    "画面中只有 <Subject 1> 与 <Subject 2> 两位出镜人，动作连贯可见；灯光均匀、主体清晰，人脸不过曝、无光斑，画面四角与背景保持干净空白。",
    "",
    "[Shot 1] <Subject 1> 与 <Subject 2> 在既有场景中（在此填写一句话概括本段画面）。",
    "",
    "overall_soundscape: 声音完全沿用输入音频（原样播放，不重新生成、不改速度、不改音调，不添加额外音效）。",
    "non_diegetic_music: 背景音乐即输入音频本身，原样保留。",
    "[SHOT_END]",
].join("\n");

// ── 默认配置（与后端 nodes_digital_human_segment._DH_DEFAULTS 同构）──
function dhDefaults() {
    return {
        gen_params: {
            mode: MODE_LONG,
            megapixels: 0.4,
            segment_seconds: 5.17,
            default_blocks: 30,
            overlap_frames: OVERLAP,
            cross_seg: CROSS_MIX,
            // 自动分段：静音检测把切点落在语音停顿上（仅「分镜生成」生效）
            auto_cut: false,
            auto_cut_min: 5.0,
            auto_cut_max: 12.0,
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
    const [lo, hi] = cardLimits(index);
    const f = Math.min(hi, Math.max(lo, Math.round(Number(frames) || 0)));
    if (index === 0) {
        const k = Math.max((lo - 5) / GROUP, Math.min((hi - 5) / GROUP, Math.round((f - 5) / GROUP)));
        return 5 + GROUP * k;
    }
    const k = Math.max(lo / GROUP, Math.min(hi / GROUP, Math.round(f / GROUP)));
    return GROUP * k;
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
            first: String(s?.first ?? ""),
            last: String(s?.last ?? ""),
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
    // 自动分段：段长由静音切点决定，这里只排队去后端算，不按「每段时长」硬排
    if ((gp.mode || MODE_LONG) === MODE_CUT && gp.auto_cut) {
        scheduleAutoCuts(node);
        return false;
    }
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
            first: cur[i]?.first ?? "",
            last: cur[i]?.last ?? "",
        });
    }
    writeSegments(node, segs, true);
    return true;
}

// ── 自动分段（切点对齐语音停顿）────────────────────────────────────────────
// 后端 /jzl/dh_auto_cuts 与生成时用的是同一套纯函数，所以这里算出来的段长
// 就是最终落盘的段长（前端只是提前把卡片帧数显示出来）。

let _autoCutTimer = null;

function scheduleAutoCuts(node) {
    try { clearTimeout(_autoCutTimer); } catch (_) {}
    _autoCutTimer = setTimeout(() => { applyAutoCuts(node).catch(() => {}); }, 260);
}

function autoCutSig(node) {
    const gp = settingsOf(node).gp;
    const f = wOf(node, "audio_file");
    const st = wOf(node, "start_time");
    const du = wOf(node, "duration");
    return [
        String((f && readWidgetValue(f)) || ""),
        Number((st && readWidgetValue(st)) || 0).toFixed(3),
        Number((du && readWidgetValue(du)) || 0).toFixed(3),
        Number(gp.auto_cut_min || 5).toFixed(2),
        Number(gp.auto_cut_max || 12).toFixed(2),
    ].join("|");
}

async function applyAutoCuts(node) {
    const gp = settingsOf(node).gp;
    if ((gp.mode || MODE_LONG) !== MODE_CUT || !gp.auto_cut) return false;
    const fw = wOf(node, "audio_file");
    const file = String((fw && readWidgetValue(fw)) || "").trim();
    if (!file) return false;
    const sig = autoCutSig(node);
    if (node.__jzlDhAutoSig === sig) return false;

    const st = wOf(node, "start_time");
    const du = wOf(node, "duration");
    const body = {
        file,
        start: Number((st && readWidgetValue(st)) || 0),
        duration: Number((du && readWidgetValue(du)) || 0),
        min: Number(gp.auto_cut_min || 5),
        max: Number(gp.auto_cut_max || 12),
    };
    let js = null;
    try {
        const r = await api.fetchApi("/jzl/dh_auto_cuts", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        js = await r.json();
    } catch (e) {
        notify(`自动分段失败：${e?.message || e}`, "error");
        return false;
    }
    if (!js || !js.ok || !Array.isArray(js.segments) || !js.segments.length) {
        notify(`自动分段失败：${js?.error || "未知错误"}`, "error");
        return false;
    }
    node.__jzlDhAutoSig = sig;

    const segs = js.segments;
    const need = segs.length;
    const rows = Math.max(1, Math.ceil(need / 5)) + Math.max(0, segRowsOf(node));
    const n = Math.min(600, rows * 5);
    const cur = readSegments(node) || [];
    // 空位（凑整排/手动加排）沿用「每段时长」，别留 0 帧
    const padF = Math.max(GROUP, _snapSegFrames(gp.segment_seconds));
    const out = [];
    for (let i = 0; i < n; i++) {
        out.push({
            frames: i < need ? Number(segs[i].frames) || 0
                : (cur[i]?.frames || padF),
            prompt: cur[i]?.prompt ?? "",
            ref: cur[i]?.ref ?? 1,
            first: cur[i]?.first ?? "",
            last: cur[i]?.last ?? "",
        });
    }
    // 段数组变了必须重画卡片（这里是异步回来的，renderAll 早已跑完）
    writeSegments(node, out);
    notify(`自动分段：${need} 段（切点对齐语音停顿）`);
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

    const frameTxt = seg.first ? "参考图" : "⚠ 无参考图";
    card.appendChild(el("div", [
        "font-size:9px", "color:#8f8f9a", "white-space:nowrap", "overflow:hidden",
        "text-overflow:ellipsis",
    ].join(";"), `${seg.frames} 帧 · ${frameTxt}`));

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
        writeSegments(node, [{
            frames: snapOut(5 * FPS, 0, overlapOf(node)), prompt: "", ref: 1,
            first: "", last: "",
        }]);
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
        "box-sizing:border-box", "width:100%", "height:100%", "min-height:0",
        "overflow:hidden",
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
        + "flex:1 1 auto;min-height:96px;overflow:hidden;";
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
    const btnDefault = mkPromptBtn("默认文本", "把提示词恢复成默认的六段式口播 / 演唱模板（会覆盖当前内容）");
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
        + "flex:1 1 auto;min-height:96px;overflow:hidden;";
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
        "flex:1 1 auto", "min-height:0", "max-height:100%",
        "overflow-y:auto", "overflow-x:hidden", "overscroll-behavior:contain",
        "display:grid", "grid-template-columns:repeat(5, minmax(0, 1fr))",
        // ⚠️ 行高不能用 minmax(0, auto)：容器变矮时网格会把行压到 10px 以下，
        //    卡片（min-height:56px）就互相叠在一起了。下限锁 56px → 只滚动不重叠。
        "grid-auto-rows:minmax(56px, max-content)", "gap:6px", "align-content:start", "padding-right:2px",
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
        "flex:0 1 auto", "min-height:158px", "display:flex", "flex-direction:column", "gap:5px",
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
    // flex:0 0 auto —— 它是音频区里的「实际时长」行，不允许抢/让高度（否则会跟波形抢空间）
    const durTag = el("div", "flex:0 0 auto;font-size:10px;color:#7fb0ff;text-align:right;"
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
    cv.style.cssText = "width:100%;height:52px;flex:0 1 auto;min-height:26px;display:block;"
        + "border-radius:4px;background:#111;cursor:pointer;touch-action:none;";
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
        const cssH = Math.max(20, Math.round(cv.clientHeight || 52));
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
        const cut = (gp.mode || MODE_LONG) === MODE_CUT;
        segHint.textContent = cut
            ? "「分镜生成」模式下这一项完全不参与生成：段数与每段帧数 100% 由「🎬 分段」卡片里的时长决定"
              + "（卡片时长只做 5+17k 网格吸附，不会被再切一刀）。"
            : `单段一次生成上限 ${f} 帧 = ${(f / FPS).toFixed(2)} 秒（自动对齐到模型支持的帧数）。`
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
            ? "分镜生成模式下本项不生效：段长/段数完全由「🎬 分段」卡片里的时长决定（卡片时长只会吸附到 5+17k 网格，不会被二次切割）。"
            : "";
        syncSegHint();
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

    // ── 自动分段（切点对齐语音停顿）────────────────────────────────────────
    c.append(makeSectionTitle("自动分段（切点对齐语音停顿）"));
    const autoRow = el("div", "display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap;");
    const autoCb = el("input", "width:18px;height:18px;accent-color:#f59e0b;cursor:pointer;");
    autoCb.type = "checkbox";
    autoCb.checked = !!gp.auto_cut;
    autoCb.title = "用静音检测找出语音停顿，把分段切点落在停顿上（听不出接缝的关键）。"
        + "\n开启后「每段时长」与卡片里的时长不再生效，段长由停顿位置决定，"
        + "并尽量落在下面的时长范围内。";
    const autoCbLab = el("label", "display:flex;align-items:center;gap:6px;font-size:13px;"
        + "color:var(--descrip-text,var(--jz-text-dim));cursor:pointer;", "自动分段");
    autoCbLab.prepend(autoCb);
    autoRow.append(autoCbLab);
    c.append(field("自动分段", autoRow));

    const fMin = stepperControl(Number(gp.auto_cut_min ?? 5), { min: 4, max: 20, step: 0.5 },
        (v) => { gp.auto_cut_min = v; syncAutoHint(); touch(); });
    const fMax = stepperControl(Number(gp.auto_cut_max ?? 12), { min: 4, max: 20, step: 0.5 },
        (v) => { gp.auto_cut_max = v; syncAutoHint(); touch(); });
    c.append(field("最小时长（秒）", fMin));
    c.append(field("最大时长（秒）", fMax));
    const autoHint = el("div", "font-size:11px;color:var(--descrip-text,var(--jz-text-dim));"
        + "margin:-4px 0 10px 172px;line-height:1.7;white-space:pre-line;", "");
    c.append(autoHint);

    function syncAutoHint() {
        const on = !!gp.auto_cut;
        const lo = Number(gp.auto_cut_min ?? 5);
        const hi = Number(gp.auto_cut_max ?? 12);
        autoHint.textContent = on
            ? `切点吸附到语音停顿，每段尽量落在 ${lo.toFixed(2)}~${hi.toFixed(2)} 秒之间`
              + "（实际帧数会吸附到模型支持的 5+17k 网格）。"
              + "\n开启后卡片时长只作展示，生成时以后端同一套静音切点为准。"
            : "不开＝按「每段时长 / 卡片时长」硬切，接缝处可能切在字中间（容易听出断字）。";
        for (const f of [fMin, fMax]) {
            f.style.opacity = on ? "" : "0.5";
            f.style.pointerEvents = on ? "" : "none";
        }
    }
    syncAutoHint();
    autoCb.addEventListener("change", () => {
        gp.auto_cut = !!autoCb.checked;
        if (gp.auto_cut) node.__jzlDhAutoSig = null;
        syncAutoHint();
        touch();
        try { ensureAutoSegments(node); } catch (_) {}
    });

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
        + "「分镜生成」模式完全不用这些端口图：每段以自己卡片里的「参考图」作为 <Picture 1>；"
        + "只有某段没加载图时才回退用端口图。"));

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
    try { closeEditor._stop?.(); } catch (_) {}
    closeEditor._stop = null;
    document.getElementById(EDITOR_ID)?.remove();
    if (closeEditor._esc) {
        window.removeEventListener("keydown", closeEditor._esc);
        closeEditor._esc = null;
    }
}
closeEditor._esc = null;

// ── 六段式提示词 ↔ 上/中/下 三个输入框 ─────────────────────
// 上 = subject_definitions / summary / retention_analysis（3 段）
// 中 = detailed_description（1 段）
// 下 = overall_soundscape / non_diegetic_music（2 段）
// 本质仍是「一份完整提示词」：三个框只是切片，保存时拼回去。
const PROMPT_SPLIT_KEYS = ["detailed_description:", "overall_soundscape:"];

/** 完整提示词 → { top, mid, bottom }（找不到切分点时全部塞进中框）。 */
function promptSections(full) {
    const text = String(full || "");
    const lines = text.split(/\r?\n/);
    const findIdx = (key) => lines.findIndex((ln) => ln.trim().toLowerCase().startsWith(key));
    const iMid = findIdx(PROMPT_SPLIT_KEYS[0]);
    const iBot = findIdx(PROMPT_SPLIT_KEYS[1]);
    if (iMid < 0) return { top: "", mid: text.replace(/\s+$/, ""), bottom: "" };
    const top = lines.slice(0, iMid).join("\n").replace(/\s+$/, "");
    const midEnd = iBot > iMid ? iBot : lines.length;
    const mid = lines.slice(iMid, midEnd).join("\n").replace(/\s+$/, "");
    const bottom = iBot > iMid ? lines.slice(iBot).join("\n").replace(/\s+$/, "") : "";
    return { top, mid, bottom };
}

/** { top, mid, bottom } → 完整提示词（与 promptSections 严格互逆）。 */
function joinSections(sec) {
    return [String(sec.top || "").replace(/\s+$/, ""),
            String(sec.mid || "").replace(/\s+$/, ""),
            String(sec.bottom || "").replace(/\s+$/, "")]
        .filter((x) => x.trim())
        .join("\n\n");
}

/** 校验一份文本是不是六段式提示词（六段字段齐全才算）。 */
function looksLikeH3Prompt(text) {
    const t = String(text || "").toLowerCase();
    return ["subject_definitions:", "summary:", "retention_analysis:",
            "detailed_description:", "overall_soundscape:", "non_diegetic_music:"]
        .every((k) => t.includes(k));
}

// ── 参考图小卡片（正方形，与「📥 MiniMax 素材加载」的图片槽位同款）──

async function uploadFrameImage(file) {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", "image");
    const res = await fetch(api.apiURL("/jzl/upload_asset"), { method: "POST", body: fd });
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok || !data || !data.ok || !data.path) {
        throw new Error((data && data.error) || `上传失败（HTTP ${res.status}）`);
    }
    return data;
}

function fileNameOfPath(path) {
    const s = String(path || "");
    const i = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
    return i >= 0 ? s.slice(i + 1) : s;
}

/** 原图查看（点缩略图打开）：走 /jzl/asset_full 拿原图，不是 256 缩略图。 */
function openImageFullView(path) {
    const overlay = el("div", "position:fixed;inset:0;background:rgba(0,0,0,.88);"
        + "z-index:100001;display:flex;flex-direction:column;align-items:center;"
        + "justify-content:center;gap:8px;cursor:zoom-out;");
    const im = document.createElement("img");
    im.src = api.apiURL(`/jzl/asset_full?path=${encodeURIComponent(path)}`);
    im.style.cssText = "max-width:92vw;max-height:88vh;object-fit:contain;"
        + "box-shadow:0 12px 40px rgba(0,0,0,.8);background:#111;";
    const tip = el("div", "font-size:12px;color:#cfcfd6;user-select:none;",
        `${fileNameOfPath(path)} ｜ 点任意处关闭`);
    im.onerror = () => {
        im.remove();
        tip.textContent = `原图加载失败：${fileNameOfPath(path)}（点任意处关闭）`;
    };
    overlay.append(im, tip);
    overlay.addEventListener("click", () => overlay.remove());
    const onKey = (ev) => {
        if (ev.key === "Escape") { overlay.remove(); window.removeEventListener("keydown", onKey); }
    };
    window.addEventListener("keydown", onKey);
    document.body.appendChild(overlay);
}

/** 参考图槽位：空 = 点击/拖入；有图 = 缩略图 + 右上「替换」+ 右下 ✕ 清除。 */
function refImageCard(path, onChanged) {
    const cell = el("div", [
        "position:relative", "width:100%", "height:100%", "box-sizing:border-box",
        "border-radius:8px", "overflow:hidden", "cursor:pointer",
        "border:2px solid var(--jz-border-accent, #4a6fa5)",
        "background:var(--comfy-input-bg, var(--jz-bg-raise))",
    ].join(";"));
    cell.title = path ? `${path}\n点击查看大图 ｜ 右上角「替换」换图` : "点击选择参考图（也可直接拖入）";

    const tag = el("div", [
        "position:absolute", "left:4px", "top:4px", "z-index:3",
        "font-size:10px", "font-weight:700", "padding:1px 6px", "border-radius:4px",
        "background:#35507d", "color:#cfe0ff", "pointer-events:none",
    ].join(";"), "参考图");
    cell.appendChild(tag);

    const box = el("div", "position:absolute;inset:0;display:flex;align-items:center;"
        + "justify-content:center;");
    cell.appendChild(box);

    const pick = () => {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = "image/*";
        input.style.display = "none";
        document.body.appendChild(input);
        input.addEventListener("change", async () => {
            const file = input.files && input.files[0];
            input.remove();
            if (!file) return;
            try {
                const info = await uploadFrameImage(file);
                onChanged(String(info.path || ""));
            } catch (err) {
                notify(`上传失败：${err.message || err}`, "error");
            }
        });
        input.addEventListener("cancel", () => input.remove());
        input.click();
    };

    if (path) {
        const img = document.createElement("img");
        img.src = api.apiURL(`/jzl/asset_preview?path=${encodeURIComponent(path)}`);
        img.draggable = false;
        img.style.cssText = "max-width:100%;max-height:100%;width:100%;height:100%;"
            + "object-fit:contain;display:block;";
        img.onerror = () => {
            box.innerHTML = "";
            box.appendChild(el("div", "color:var(--jz-error,#e55);font-size:10px;padding:4px;"
                + "text-align:center;word-break:break-all;", "无法预览\n" + fileNameOfPath(path)));
        };
        box.appendChild(img);

        const nameRow = el("div", [
            "position:absolute", "left:0", "right:0", "bottom:0", "z-index:2",
            "padding:8px 4px 2px", "font-size:9px", "color:#eaeaea", "line-height:1.2",
            "background:linear-gradient(180deg, rgba(0,0,0,0) 0%, rgba(0,0,0,.72) 70%)",
            "white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis",
            "pointer-events:none",
        ].join(";"), fileNameOfPath(path));
        nameRow.title = path;
        cell.appendChild(nameRow);
    } else {
        box.appendChild(el("div", "color:var(--jz-text-dim,#8f8f9a);font-size:11px;"
            + "text-align:center;line-height:1.5;", "＋\n参考图"));
    }

    const btn = el("button", [
        "position:absolute", "right:4px", "top:4px", "z-index:3",
        "height:18px", "padding:0 6px", "border-radius:4px", "cursor:pointer",
        "font-size:10px", "line-height:1",
        "border:1px solid var(--jz-border, #3a3a42)",
        "background:rgba(0,0,0,.55)", "color:#eaeaea",
    ].join(";"), path ? "替换" : "载入");
    btn.addEventListener("pointerdown", (e) => e.stopPropagation());
    btn.addEventListener("click", (e) => { e.stopPropagation(); pick(); });
    cell.appendChild(btn);

    if (path) {
        const clr = el("button", [
            "position:absolute", "right:4px", "bottom:3px", "z-index:3",
            "width:18px", "height:18px", "padding:0", "border-radius:50%", "cursor:pointer",
            "font-size:10px", "line-height:1",
            "border:1px solid var(--jz-border, #3a3a42)",
            "background:rgba(0,0,0,.6)", "color:#ffdada",
        ].join(";"), "✕");
        clr.title = "清除参考图";
        clr.addEventListener("pointerdown", (e) => e.stopPropagation());
        clr.addEventListener("click", (e) => { e.stopPropagation(); onChanged(""); });
        cell.appendChild(clr);
    }

    cell.addEventListener("pointerdown", (e) => e.stopPropagation());
    cell.addEventListener("mousedown", (e) => e.stopPropagation());
    cell.addEventListener("click", (e) => {
        e.stopPropagation();
        if (!path) { pick(); return; }
        // 大图必须走 /jzl/asset_full（原图）；/jzl/asset_preview 只是长边 256 的缩略图
        openImageFullView(path);
    });
    cell.addEventListener("dragover", (e) => {
        e.preventDefault();
        e.stopPropagation();
        cell.style.outline = "2px solid var(--jz-btn-primary, #5b9bd5)";
    });
    cell.addEventListener("dragleave", () => { cell.style.outline = "none"; });
    cell.addEventListener("drop", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        cell.style.outline = "none";
        const file = e.dataTransfer?.files?.[0];
        if (!file) return;
        try {
            const info = await uploadFrameImage(file);
            onChanged(String(info.path || ""));
        } catch (err) {
            notify(`上传失败：${err.message || err}`, "error");
        }
    });
    return cell;
}

const SEG_AUTOSAVE_KEY = "jzl_seg_editor_autosave";
function segAutoSaveOn() {
    try { return localStorage.getItem(SEG_AUTOSAVE_KEY) !== "0"; } catch (_) { return true; }
}
function segSetAutoSave(on) {
    try { localStorage.setItem(SEG_AUTOSAVE_KEY, on ? "1" : "0"); } catch (_) {}
}

// ── 卡片里的「本段音频」：只读起点（= 节点开始时间 + 前面各段时长），只调音频时长 ──
//   起点自动扣掉被前面各段切掉的部分，所以点第 N 张卡片听到的就是它真正会用的那一段。

const _segPeaksCache = new Map();

function segAudioPeaks(name) {
    if (!name || name === "none") return Promise.resolve({ peaks: null, duration: 0 });
    if (!_segPeaksCache.has(name)) {
        const job = (async () => {
            try {
                const resp = await fetch(api.apiURL("/jzl/audio_waveform"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ filename: name, num_peaks: 8000 }),
                });
                const j = await resp.json();
                return { peaks: j?.peaks || null, duration: Number(j?.duration) || 0 };
            } catch (_) {
                return { peaks: null, duration: 0 };
            }
        })();
        _segPeaksCache.set(name, job);
    }
    return _segPeaksCache.get(name);
}

function buildSegAudio(opts) {
    // opts: { node, getRange: () => ({s,e}), getSec, setSec, loFrame, hiFrame }
    const row = el("div", "display:flex;flex-direction:column;gap:3px;min-width:0;flex:0 0 auto;");
    const head = el("div", "display:flex;align-items:center;gap:6px;min-width:0;");
    head.appendChild(el("div", "flex:0 0 44px;font-size:12px;"
        + "color:var(--descrip-text,var(--jz-text-dim));", "音频"));

    const playBtn = el("button", "flex:0 0 auto;height:22px;padding:0 8px;cursor:pointer;"
        + "border-radius:4px;border:1px solid #5b9bd5;background:#2f2f36;color:#d8d8de;"
        + "font-size:11px;line-height:1;white-space:nowrap;", "▶ 试听");
    playBtn.type = "button";
    playBtn.title = "试听本段音频（起点 = 节点「开始时间」+ 前面各段时长，终点 = 起点 + 本段音频时长）";
    head.appendChild(playBtn);

    // 音频时长：步长与「帧数」同网格（17 帧 = 0.70833s），避免显示值与实际帧数打架
    const ctl = stepperControl(Number(opts.getSec() || 0), {
        min: opts.loFrame / FPS,
        max: opts.hiFrame / FPS,
        step: GROUP / FPS,
    }, (v) => opts.setSec(v));
    ctl.style.flex = "0 1 150px";
    ctl.style.minWidth = "0";
    for (const b of ctl.querySelectorAll("button")) {
        b.style.width = "18px";
        b.style.height = "22px";
        b.style.fontSize = "10px";
    }
    const inDur = ctl.querySelector("input");
    inDur.style.height = "22px";
    head.appendChild(ctl);
    head.appendChild(el("div", "flex:0 0 auto;font-size:11px;"
        + "color:var(--jz-text-dim);", "秒"));

    const tag = el("div", "flex:1 1 auto;min-width:0;text-align:right;font-size:10px;"
        + "color:#7fb0ff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;", "");
    head.appendChild(tag);
    row.appendChild(head);

    const cv = document.createElement("canvas");
    cv.style.cssText = "width:100%;height:30px;display:block;border-radius:4px;"
        + "background:#111;cursor:pointer;touch-action:none;";
    cv.title = "本段音频波形（已扣掉前面各段）；点波形可跳到该位置试听";
    row.appendChild(cv);

    const st = { peaks: null, total: 0, name: "", loaded: "", audio: null };

    const range = () => {
        const { s, e } = opts.getRange();
        const total = st.total;
        const a = Math.max(0, total ? Math.min(s, total) : s);
        const b = Math.max(a, total ? Math.min(e, total) : e);
        return { s: a, e: b, total };
    };

    const draw = () => {
        const dpr = window.devicePixelRatio || 1;
        const cssW = Math.max(40, Math.round(cv.clientWidth || 200));
        const cssH = Math.max(20, Math.round(cv.clientHeight || 30));
        if (cv.width !== Math.round(cssW * dpr) || cv.height !== Math.round(cssH * dpr)) {
            cv.width = Math.round(cssW * dpr);
            cv.height = Math.round(cssH * dpr);
        }
        const ctx = cv.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cssW, cssH);
        ctx.fillStyle = "#111";
        ctx.fillRect(0, 0, cssW, cssH);
        const mid = cssH / 2;
        const { s, e, total } = range();
        if (!st.peaks || st.peaks.length < 2 || total <= 0) {
            ctx.fillStyle = "#2a2a30";
            ctx.fillRect(4, mid - 3, cssW - 8, 6);
            ctx.fillStyle = "#777";
            ctx.font = "10px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(st.name ? "波形加载中…" : "未选择音频", cssW / 2, mid + 3);
            ctx.textAlign = "start";
            return;
        }
        const n = st.peaks.length;
        let absMax = 0.001;
        for (let i = 0; i < n; i++) {
            absMax = Math.max(absMax, Math.abs(st.peaks[i][0] || 0), Math.abs(st.peaks[i][1] || 0));
        }
        const span = Math.max(1 / FPS, e - s);
        const cols = Math.max(1, Math.floor(cssW));
        for (let c = 0; c < cols; c++) {
            const t = s + (c / Math.max(1, cols - 1)) * span;
            if (t < 0 || t > total) continue;
            const idx = Math.max(0, Math.min(n - 1, Math.round((t / total) * (n - 1))));
            const pk = st.peaks[idx];
            const y1 = mid - (Math.abs(pk[0] || 0) / absMax) * (cssH * 0.42);
            const y2 = mid + (Math.abs(pk[1] || 0) / absMax) * (cssH * 0.42);
            ctx.fillStyle = "#4FC3F7";
            ctx.fillRect(c, y1, 1, Math.max(1, y2 - y1));
        }
        // 播放指针
        const a = st.audio;
        if (a && a.readyState >= 1 && a.currentTime >= s && a.currentTime <= e) {
            const px = ((a.currentTime - s) / span) * (cssW - 1);
            ctx.fillStyle = "#fff";
            ctx.fillRect(px - 1, 0, 2, cssH);
        }
        // 起点/终点
        ctx.fillStyle = "#4CAF50";
        ctx.fillRect(0, 0, 2, cssH);
        ctx.fillStyle = "#F44336";
        ctx.fillRect(cssW - 2, 0, 2, cssH);
    };

    const syncTag = () => {
        const { s, e, total } = range();
        const cut = Math.max(0, s - (opts.getStart0 ? opts.getStart0() : 0));
        tag.textContent = total
            ? `${s.toFixed(2)}s → ${e.toFixed(2)}s（共 ${(e - s).toFixed(2)}s`
              + (cut > 0.005 ? `，已扣除前面 ${cut.toFixed(2)}s` : "") + "）"
            : "—";
    };

    const syncDurInput = () => {
        const v = (opts.getSec() || 0).toFixed(2);
        if (inDur.value !== v && document.activeElement !== inDur) inDur.value = v;
    };

    const refresh = () => {
        syncDurInput();
        syncTag();
        draw();
    };

    // ── 音频源 ──
    let loading = "";
    const ensureAudio = async () => {
        const name = String(opts.audioName() || "");
        if (!name || name === "none") {
            st.peaks = null;
            st.total = 0;
            st.name = "";
            refresh();
            return;
        }
        if (name === loading) return;
        loading = name;
        st.name = name;
        refresh();
        if (!st.audio) {
            st.audio = document.createElement("audio");
            st.audio.preload = "metadata";
            st.audio.addEventListener("timeupdate", () => {
                const { s, e } = range();
                if (e > s && st.audio.currentTime >= e - 0.02) {
                    st.audio.pause();
                    st.audio.currentTime = s;
                    playBtn.textContent = "▶ 试听";
                }
                draw();
            });
            st.audio.addEventListener("play", () => { playBtn.textContent = "⏸ 暂停"; });
            st.audio.addEventListener("pause", () => { playBtn.textContent = "▶ 试听"; draw(); });
            st.audio.addEventListener("ended", () => { playBtn.textContent = "▶ 试听"; });
        }
        if (st.loaded !== name) {
            st.loaded = name;
            const q = new URLSearchParams({ filename: name, type: "input" });
            st.audio.src = api.apiURL("/view?" + q.toString());
        }
        const got = await segAudioPeaks(name);
        if (loading !== name) return;
        st.peaks = got.peaks;
        st.total = got.duration || (Number.isFinite(st.audio.duration) ? st.audio.duration : 0) || 0;
        refresh();
    };

    playBtn.addEventListener("click", async () => {
        await ensureAudio();
        if (!st.audio || !st.total) { notify("还没有选择音频文件", "warn"); return; }
        if (!st.audio.paused) { st.audio.pause(); return; }
        const { s, e } = range();
        if (e <= s) return;
        if (st.audio.currentTime < s || st.audio.currentTime >= e) st.audio.currentTime = s;
        try { await st.audio.play(); } catch (_) { notify("试听失败：浏览器拦住了播放", "error"); }
    });
    cv.addEventListener("click", async (ev) => {
        await ensureAudio();
        if (!st.audio || !st.total) return;
        const r = cv.getBoundingClientRect();
        const x = (ev.clientX - r.left) * (Math.max(1, cv.clientWidth) / Math.max(1, r.width));
        const { s, e } = range();
        const span = Math.max(1 / FPS, e - s);
        const t = s + (x / Math.max(1, cv.clientWidth)) * span;
        st.audio.currentTime = Math.max(s, Math.min(e, t));
        draw();
    });

    opts.setRefresh(refresh);
    closeEditor._stop = () => { try { st.audio?.pause(); } catch (_) {} };
    ensureAudio();
    return row;
}

function openSegmentEditor(node, index) {
    closeEditor();
    const segs = readSegments(node) || [];
    const seg = segs[index];
    if (!seg) return;
    const snapshot = JSON.stringify(seg);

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

    const head = el("div", "padding:14px 20px;border-bottom:1px solid var(--border-color,var(--jz-border));");
    const title = el("div", "font-size:18px;font-weight:700;color:var(--fg-color,var(--jz-text-strong));",
        `🎬 第 ${index + 1} / ${segs.length} 段`);
    head.append(title);
    head.append(el("div", "font-size:12px;color:var(--descrip-text,var(--jz-text-dim));margin-top:4px;",
        "参考图 / 时长 / 提示词（六段式 上·中·下）。编辑内容默认自动保存。"));
    dialog.setAttribute("aria-label", title.textContent);
    dialog.appendChild(head);

    const box = el("div", "padding:12px 20px;overflow-y:auto;overflow-x:hidden;flex:1 1 auto;min-height:0;"
        + "display:flex;flex-direction:column;gap:8px;color:var(--jz-text,#d8d8de);");
    dialog.appendChild(box);

    const [loFrame, hiFrame] = cardLimits(index);

    // ── 顶部区：左 = 正方形参考图（恒 104×104）；右 = 时长 / 帧数 / 本段音频 / 四个按钮 ──
    const TOP_H = 104;
    const topRow = el("div", `display:flex;align-items:flex-start;gap:10px;flex:0 0 auto;`);
    const imgWrap = el("div", `flex:0 0 auto;width:${TOP_H}px;height:${TOP_H}px;`);
    const rightCol = el("div", "flex:1 1 auto;min-width:0;display:flex;flex-direction:column;gap:4px;");
    topRow.append(imgWrap, rightCol);
    box.appendChild(topRow);

    let refPath = String(seg.first || "");
    const refreshRef = () => {
        imgWrap.innerHTML = "";
        imgWrap.appendChild(refImageCard(refPath, (p) => {
            refPath = p;
            refreshRef();
            scheduleSave();
        }));
    };
    refreshRef();

    const mkRow = (label) => {
        const row = el("div", "display:flex;align-items:center;gap:8px;min-width:0;");
        row.appendChild(el("div", "flex:0 0 44px;font-size:12px;"
            + "color:var(--descrip-text,var(--jz-text-dim));", label));
        return row;
    };
    // 与「面积倍数」同款 ◀ 数值 ▶（原生上下箭头由 jzl-count-input 隐藏）
    const mkArrowInput = (row, unit, opts, onChange) => {
        const ctl = stepperControl(opts.value, opts, onChange);
        row.appendChild(ctl);
        row.appendChild(el("div", "flex:0 0 auto;font-size:11px;color:var(--jz-text-dim);", unit));
        const inp = ctl.querySelector("input");
        inp.style.height = "24px";
        return { inp, ctl };
    };

    let syncing = false;
    const rowSec = mkRow("时长");
    const secCtl = mkArrowInput(rowSec, "秒", {
        value: Number((seg.frames / FPS).toFixed(2)),
        min: loFrame / FPS,
        max: hiFrame / FPS,
        step: GROUP / FPS,
    }, (v) => applySec(v));
    const inSec = secCtl.inp;
    rightCol.appendChild(rowSec);

    const rowFrame = mkRow("帧数");
    const frameCtl = mkArrowInput(rowFrame, "帧", {
        value: seg.frames,
        min: loFrame,
        max: hiFrame,
        step: GROUP,
    }, (v) => applyFrames(v));
    const inFrame = frameCtl.inp;
    rightCol.appendChild(rowFrame);

    // 时长 / 帧数 / 音频行的「音频时长」共用同一套读写（谁改都同步另外两个）
    let syncAudio = () => {};
    function applySec(v) {
        if (syncing) return;
        const sec = Math.max(0, Number(v) || 0);
        syncing = true;
        inSec.value = sec.toFixed(2);
        inFrame.value = String(Math.max(0, Math.round(sec * FPS)));
        syncing = false;
        updHint();
        syncAudio();
        scheduleSave();
    }
    function applyFrames(v) {
        if (syncing) return;
        const fr = Math.max(0, Number(v) || 0);
        syncing = true;
        inFrame.value = String(Math.round(fr));
        inSec.value = (fr / FPS).toFixed(2);
        syncing = false;
        updHint();
        syncAudio();
        scheduleSave();
    }

    // 提交后统一归一：两个框都显示「真正会生效」的值
    //  · 秒数固定两位小数（步进 17/24=0.70833… 会把 5.875000000000001 写进框里）
    //  · 秒/帧互相取整后按 5+17k 网格吸附，避免「显示 8.01s 实际跑 8.00s」
    const normalizeView = () => {
        const want = snapOut(Number(inFrame.value) || 0, index, overlapOf(node));
        if (String(inFrame.value) !== String(want)) inFrame.value = String(want);
        const secTxt = (want / FPS).toFixed(2);
        if (inSec.value !== secTxt) inSec.value = secTxt;
        syncAudio();
    };
    // ◀/▶ 是程序改值（不产生原生 change）→ 挂 stepperControl 补发的冒泡 change
    for (const c of [secCtl.ctl, frameCtl.ctl]) c.addEventListener("change", normalizeView);
    for (const i of [inSec, inFrame]) {
        i.addEventListener("change", normalizeView);
        i.addEventListener("blur", normalizeView);
    }
    // 打开时就归一：三个框（时长 / 帧数 / 音频时长）从一进来就显示同一份「实际生效」值
    normalizeView();

    const hint = el("div", "font-size:10px;color:var(--descrip-text,var(--jz-text-dim));"
        + "line-height:1.35;min-height:0;flex:0 0 auto;");
    function updHint() {
        const want = snapOut(Number(inFrame.value) || 0, index, overlapOf(node));
        hint.textContent = `实际生效 ${want} 帧 = ${secText(want)}`
            + `（卡片 ${CARD_MIN_SEC}~${CARD_MAX_SEC} 秒 · 网格 5+17k：${loFrame}~${hiFrame} 帧）`
            + "　·　左边「参考图」就是本段的 <Picture 1>（分镜生成只认卡片图，不用节点端口图）"
            + "　·　要用配角：请把配角也放进这张参考图，并在提示词里保留 <Subject 2> 那一行";
    }
    updHint();

    // 本段音频：起点由节点「开始时间」+ 前面各段时长算出（自动扣掉已用掉的部分），
    // 这里只留「音频时长」，步长与帧数同网格 → 不会和 5+17k 打架。
    const wantFrames = () => snapOut(Number(inFrame.value) || 0, index, overlapOf(node));
    const startOfSeg = (i) => {
        const list = readSegments(node) || [];
        const sw = wOf(node, "start_time");
        let t = Math.max(0, Number((sw && readWidgetValue(sw)) || 0) || 0);
        for (let j = 0; j < i && j < list.length; j++) t += (Number(list[j].frames) || 0) / FPS;
        return t;
    };
    const audioName = () => {
        const w = wOf(node, "audio_file");
        return String((w && readWidgetValue(w)) || "");
    };
    const audioRow = buildSegAudio({
        node,
        loFrame,
        hiFrame,
        audioName,
        getStart0: () => startOfSeg(0),
        getSec: () => wantFrames() / FPS,
        setSec: (v) => applySec(v),
        getRange: () => {
            const s0 = startOfSeg(index);
            return { s: s0, e: s0 + wantFrames() / FPS };
        },
        setRefresh: (fn) => { syncAudio = fn; },
    });
    rightCol.appendChild(audioRow);

    // 四个提示词按钮（第二行右侧的最后一行，与图片同高）
    const btnRow = el("div", "display:flex;align-items:center;gap:4px;flex-wrap:nowrap;overflow:hidden;");
    const mkPromptBtn = (text, title) => {
        const b = el("button", "height:22px;padding:0 6px;border-radius:4px;"
            + "border:1px solid #f59e0b;"
            + "background:var(--jz-bg-raise, #2b2b31);"
            + "color:var(--jz-text-strong, #f0f0f5);font-size:10px;cursor:pointer;"
            + "line-height:1;white-space:nowrap;flex:1 1 0;min-width:0;"
            + "overflow:hidden;text-overflow:ellipsis;", text);
        b.type = "button";
        if (title) b.title = title;
        b.addEventListener("pointerdown", (e) => e.stopPropagation());
        b.addEventListener("mousedown", (e) => e.stopPropagation());
        return b;
    };
    const bTalk = mkPromptBtn("添加口播文本", "填入默认口播 / 演唱六段式提示词（覆盖上/中/下三框）");
    const bStory = mkPromptBtn("添加剧情文本",
        "填入万能剧情六段式模板：前 3 段是通用骨架，剧情写在 detailed_description 的（在此填写…）里；输入音频只作背景音乐");
    const bImport = mkPromptBtn("导入自定文本", "从本地导入一份六段式提示词（.txt/.md）");
    const bCopy = mkPromptBtn("复制文本内容", "复制完整提示词（上+中+下）到剪贴板");
    btnRow.append(bTalk, bStory, bImport, bCopy);
    rightCol.append(btnRow);
    box.appendChild(hint);

    // ── 三个提示词框：铺满剩余高度，比例 2:3:1 ──
    const sec0 = promptSections(seg.prompt || "");
    const mkArea = (label, value, flex) => {
        // 标签做成覆盖在框内的角标（不占高度）→ 三个输入框的可见高度严格 2:3:1
        const wrap = el("div", `flex:${flex} 1 0;min-height:0;position:relative;display:flex;`);
        const ta = document.createElement("textarea");
        ta.className = "jzl-input";
        ta.spellcheck = false;
        ta.style.cssText = "width:100%;box-sizing:border-box;flex:1 1 0;min-height:0;resize:none;"
            + "line-height:1.5;font-family:inherit;white-space:pre-wrap;padding:16px 8px 6px;";
        ta.placeholder = label;
        ta.value = value;
        ta.addEventListener("keydown", (e) => e.stopPropagation());
        ta.addEventListener("input", () => scheduleSave());
        const tag = el("div", "position:absolute;left:8px;top:3px;z-index:2;font-size:10px;"
            + "color:var(--descrip-text,var(--jz-text-dim));pointer-events:none;"
            + "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:calc(100% - 16px);",
            label);
        wrap.append(ta, tag);
        box.appendChild(wrap);
        return ta;
    };
    const taTop = mkArea("上框：subject_definitions / summary / retention_analysis", sec0.top, 2);
    const taMid = mkArea("中框：detailed_description（含 [Shot 1]）", sec0.mid, 3);
    const taBot = mkArea("下框：overall_soundscape / non_diegetic_music", sec0.bottom, 1);

    const fillAll = (text, silent) => {
        const sec = promptSections(text);
        taTop.value = sec.top;
        taMid.value = sec.mid;
        taBot.value = sec.bottom;
        if (!silent) notify("已填入提示词");
        scheduleSave();
    };
    const currentFull = () => joinSections({
        top: taTop.value, mid: taMid.value, bottom: taBot.value,
    });

    // ── 自动保存：改动即写回 segment_settings（参考图/时长/提示词都算）──
    let saveTimer = null;
    const collect = () => ({
        frames: snapOut(Number(inFrame.value) || 0, index, overlapOf(node)),
        prompt: currentFull(),
        ref: Math.max(1, Math.round(Number(seg.ref) || 1)),
        // 参考图沿用「首帧图」字段（后端按段首第 0 帧钉住）；尾帧图已从界面移除
        first: refPath,
        last: "",
    });
    const commit = () => {
        const cur = readSegments(node) || [];
        if (!cur[index]) return;
        cur[index] = collect();
        writeSegments(node, cur, true);
        try { renderAll(node); } catch (_) {}
    };
    function scheduleSave() {
        if (!segAutoSaveOn()) return;
        clearTimeout(saveTimer);
        saveTimer = setTimeout(commit, 350);
    }
    const flushSave = () => { clearTimeout(saveTimer); if (segAutoSaveOn()) commit(); };

    // ── 提示词按钮 ──
    bTalk.addEventListener("click", () => {
        if (currentFull().trim() && !window.confirm("用「添加口播文本」的默认占位覆盖当前提示词？")) return;
        fillAll(DH_DEFAULT_PROMPT);
    });
    bStory.addEventListener("click", () => {
        if (currentFull().trim() && !window.confirm("用「添加剧情文本」的默认占位覆盖当前提示词？")) return;
        fillAll(DH_DEFAULT_PROMPT_STORY);
    });
    bImport.addEventListener("click", () => {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = ".txt,.md,.prompt,text/plain";
        input.style.display = "none";
        document.body.appendChild(input);
        input.addEventListener("change", async () => {
            const file = input.files && input.files[0];
            input.remove();
            if (!file) return;
            try {
                const text = await file.text();
                if (!looksLikeH3Prompt(text)) {
                    notify("导入失败：文件里没有完整的六段式字段"
                        + "（subject_definitions / summary / retention_analysis / "
                        + "detailed_description / overall_soundscape / non_diegetic_music）", "error");
                    return;
                }
                fillAll(text);
            } catch (err) {
                notify(`读取失败：${err.message || err}`, "error");
            }
        });
        input.addEventListener("cancel", () => input.remove());
        input.click();
    });
    bCopy.addEventListener("click", async (e) => {
        e.stopPropagation();
        const text = currentFull();
        const legacy = () => {
            const t = document.createElement("textarea");
            t.value = text;
            t.style.cssText = "position:fixed;left:-9999px;top:0;";
            document.body.appendChild(t);
            t.select();
            const ok = document.execCommand("copy");
            t.remove();
            return ok;
        };
        const done = () => { bCopy.textContent = "已复制"; setTimeout(() => { bCopy.textContent = "复制文本内容"; }, 1200); };
        const fail = () => { bCopy.textContent = "复制失败"; setTimeout(() => { bCopy.textContent = "复制文本内容"; }, 1200); };
        let ok = false;
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(text);
                ok = true;
            }
        } catch (_) { ok = false; }
        if (!ok) { try { ok = legacy(); } catch (_) { ok = false; } }
        if (ok) done(); else fail();
    });

    // ── 底部：自动保存 + 字号 A−/A+ + 界面 −/+ + 操作按钮（与设置弹窗同款）──
    const foot = el("div", "display:flex;gap:8px;align-items:center;padding:12px 20px;"
        + "border-top:1px solid var(--border-color,var(--jz-border));flex:0 0 auto;flex-wrap:wrap;");
    const autoRow = el("label", "display:flex;align-items:center;gap:6px;font-size:13px;"
        + "color:var(--descrip-text,var(--jz-text-dim));cursor:pointer;");
    const autoCb = el("input", "width:18px;height:18px;accent-color:#f59e0b;cursor:pointer;");
    autoCb.type = "checkbox";
    autoCb.checked = segAutoSaveOn();
    autoCb.addEventListener("change", () => {
        segSetAutoSave(autoCb.checked);
        if (autoCb.checked) scheduleSave();
    });
    autoRow.append(autoCb, el("span", "", "自动保存"));
    autoRow.title = "勾上 = 改完立刻写回分段设置（关掉后需点「完成」或「保存」）";
    const zoomRow = jzlBuildZoomRow(dialog);
    zoomRow.title = "调整本面板文本编辑字号（全局共享）";
    const uiRow = jzlBuildUIRow(dialog);
    uiRow.title = "调整整个弹窗界面大小（不缩放网页/画布）";
    jzlBindUIWheel(dialog);
    const footLeft = el("div", "display:flex;align-items:center;gap:12px;margin-right:auto;flex-wrap:wrap;");
    footLeft.append(autoRow, zoomRow, uiRow);
    foot.appendChild(footLeft);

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
        clearTimeout(saveTimer);
        segs.splice(index, 1);
        writeSegments(node, segs);
        closeEditor();
    }));
    foot.appendChild(mkBtn("取消", "", () => {
        // 取消 = 恢复到打开时的样子（自动保存已经写过，所以要显式回滚）
        clearTimeout(saveTimer);
        if (segAutoSaveOn()) {
            const cur = readSegments(node) || [];
            if (cur[index]) {
                try { cur[index] = JSON.parse(snapshot); } catch (_) {}
                writeSegments(node, cur, true);
                try { renderAll(node); } catch (_) {}
            }
        }
        closeEditor();
    }));
    foot.appendChild(mkBtn("完成", "background:#2d6cdf;color:#fff;border-color:#2d6cdf;", () => {
        flushSave();
        if (!refPath) notify("本段没有参考图：运行时会退回参考图身份锚定", "warn");
        closeEditor();
    }));
    dialog.appendChild(foot);

    // 关窗（Esc / 点遮罩）时把待写的内容落盘（遮罩的 flush 分支最先注册，见函数开头）
    document.body.appendChild(overlay);
    closeEditor._esc = (e) => { if (e.key === "Escape") { flushSave(); closeEditor(); } };
    window.addEventListener("keydown", closeEditor._esc);
    overlay.addEventListener("mousedown", (e) => {
        if (e.target === overlay) flushSave();
    }, true);
    jzlZoomApplyContainer(dialog);
}

// ══════════════════════════════════════════════════════════════
//  节点初始化
// ══════════════════════════════════════════════════════════════

/** 节点尺寸下限：500 × 800（再小面板就放不下了）。 */
function clampNodeSize(node) {
    if (!node || node.__jzlClampingSize) return false;
    try {
        const cur = node.size || [0, 0];
        const w = Math.max(MIN_NODE_W, Math.round(Number(cur[0]) || 0));
        const h = Math.max(MIN_NODE_H, Math.round(Number(cur[1]) || 0));
        if (w === Math.round(Number(cur[0]) || 0) && h === Math.round(Number(cur[1]) || 0)) return false;
        node.__jzlClampingSize = true;
        try { node.setSize?.([w, h]); } finally { node.__jzlClampingSize = false; }
        return true;
    } catch (_) {
        node.__jzlClampingSize = false;
        return false;
    }
}

// ── 参考图输入槽排到最上面 ──────────────────────────────────────────────────
// 后端把 ref_images 放在 optional 桶里（min=0 才能不接端口图），前端就把它排到
// 全部 widget 型输入之后 → 图片端口跑到节点最底下。这里把 ref_images.* 挪到
// 「第一个 widget 型输入」之前（= 模型/CLIP/VAE/源音频 那一排下面），
// 同时保证多个端口按序号排好。autogrow 加新端口是异步的，所以多挂几次。

function ensureRefSlotOrder(node) {
    const ins = node?.inputs;
    if (!Array.isArray(ins) || ins.length < 2) return false;
    const isWidget = (i) => !!(i && (i.widget || i.isWidgetInputSlot));
    const isRefRoot = (i) => !!i && String(i.name || "") === "ref_images";
    const isRefChild = (i) => !!i && String(i.name || "").startsWith("ref_images.");
    const refs = ins.filter(isRefChild)
        .sort((a, b) => (Number(a.slot ?? 0) - Number(b.slot ?? 0)));
    // autogrow 会长出 ref_image_N；widget 型输入（下拉框/数值框）本身不进端口区。
    // 目标顺序：所有真端口（含「音频」这种后端的 optional 端口）→ ref_images 容器
    // → ref_image_N → widget 型输入。不这么排，optional 端口会被前端甩到节点最底下。
    const plain = ins.filter((i) => !isWidget(i) && !isRefRoot(i) && !isRefChild(i));
    const refRoot = ins.filter(isRefRoot);
    const widgets = ins.filter(isWidget);
    const next = plain.concat(refRoot, refs, widgets);
    const same = next.length === ins.length && next.every((v, k) => v === ins[k]);
    if (same) return false;

    // ⚠️ 连线是「按输入序号」记的（graph.links[*].target_slot）。只挪 node.inputs 而不改
    //    target_slot，刷新后连线就挂到别的输入上（用户报障：图片接口乱窜）。
    //    先把「旧序号 → 它的 link 对象」查好，挪完再按新序号写回。
    const graph = node.graph || (window.app && window.app.graph);
    const slotLink = slotLinkMapOf(node);
    const oldIdx = new Map(ins.map((i, k) => [i, k]));
    for (const [slot, l] of slotLink) {
        if (slot >= ins.length) return false;               // 连线指向不存在的输入 → 说不清归属，别动
        void l;
    }
    for (const inp of ins) {
        const k = oldIdx.get(inp);
        let lid = null;
        try { lid = inp && inp.link; } catch (_) {}
        if (lid != null && !slotLink.has(k)) return false;   // 链路查不到 → 宁可不排，也不破坏连线
    }

    ins.splice(0, ins.length, ...next);
    ins.forEach((i, k) => {
        try { i.slot = k; } catch (_) {}
        const l = slotLink.get(oldIdx.get(i));
        if (l) { try { l.target_slot = k; } catch (_) {} }
    });
    try { node.setDirtyCanvas?.(true, true); } catch (_) {}
    try { graph?.setDirtyCanvas?.(true, true); } catch (_) {}
    return true;
}

/** 把面板外层容器的高度真正夹在节点内：解掉 min-height:auto + 让网格行可压缩 + 裁剪溢出。
 *  不处理这层，`height:100%` 会按「内容高度」算 → 内容比节点高就顶出节点外（显示框溢出）。 */
function clampPanelAncestors(container) {
    let e = container?.parentElement;
    let done = 0;
    for (let i = 0; i < 8 && e && done < 3; i++, e = e.parentElement) {
        let cs = null;
        try { cs = getComputedStyle(e); } catch (_) { continue; }
        if (!cs || cs.display === "contents") continue;   // 这一层没有盒子，跳过
        done++;
        try {
            e.style.minHeight = "0";
            e.style.overflow = "hidden";
            // 网格容器默认 auto 行高会被内容撑开 → 改成可压缩的 1fr
            if (cs.display === "grid" || cs.display === "inline-grid") {
                e.style.gridTemplateRows = "minmax(0, 1fr)";
            }
        } catch (_) {}
    }
}

/** DOM widget 的元素是稍后才挂进节点的，所以夹高度要多试几次。 */
function schedulePanelClamp(container) {
    for (const ms of [0, 80, 300, 1200]) {
        setTimeout(() => { try { clampPanelAncestors(container); } catch (_) {} }, ms);
    }
}

// ── 连线稳定性：连线按「输入序号」存储，而节点加载时 inputs 是按后端 schema 顺序重建的，
//    跟我们排过的顺序不一样 → 链接会挂到别的输入上（用户报障：图片接口乱窜 / 刷新后乱跑）。
//    办法：① 保存时把「输入名 → link id」写进 properties；
//         ② 加载后按名字把连线放回原位；
//         ③ 老工作流没有这张表时，按 link.target_slot 把输入挪回原位（自愈）。
const LINK_MAP_KEY = "__jzlLinkOf";

const _graphOf = (node) => node?.graph || (window.app && window.app.graph);
function _linkOf(graph, id) {
    const links = graph && graph.links;
    if (!links || id == null) return null;
    return links[id] || (links.get ? links.get(id) : null) || null;
}

/** 「输入序号 → link 对象」。⚠️ Nodes 2.0 里 input.link 是按序号派生的只读 getter
 *  （读它可能直接抛异常、写非 null 值会被忽略），事实来源只有 graph.links。 */
function slotLinkMapOf(node) {
    const map = new Map();
    const graph = _graphOf(node);
    const links = graph && graph.links;
    if (!links) return map;
    const take = (l) => {
        if (!l || String(l.target_id) !== String(node.id)) return;
        const s = Number(l.target_slot);
        if (Number.isFinite(s) && s >= 0 && !map.has(s)) map.set(s, l);
    };
    if (typeof links.forEach === "function") links.forEach(take);
    else for (const k of Object.keys(links)) take(links[k]);
    return map;
}

function saveInputLinkMap(node) {
    try {
        const map = {};
        const slotLink = slotLinkMapOf(node);
        (node.inputs || []).forEach((inp, idx) => {
            const l = slotLink.get(idx);
            if (inp && inp.name && l) map[inp.name] = l.id != null ? l.id : l;
        });
        node.properties = node.properties || {};
        const old = node.properties[LINK_MAP_KEY];
        // ⚠️ 载入过程中前端会为了撤销快照调一次 serialize，那时连线还没挂上；
        //    此时若用空表覆盖，就把刚读进来的映射毁了 → 只在「确实有连线」时写。
        if (Object.keys(map).length) node.properties[LINK_MAP_KEY] = map;
        else if (!old) node.properties[LINK_MAP_KEY] = {};
    } catch (_) {}
}

/** 按保存的「输入名 → link id」把连线放回同名输入（只改 target_slot，不去碰 input.link）。 */
function restoreInputLinks(node) {
    const ins = node?.inputs;
    if (!Array.isArray(ins)) return false;
    const map = node.properties && node.properties[LINK_MAP_KEY];
    if (!map || !Object.keys(map).length) return false;
    const graph = _graphOf(node);
    let changed = false;
    for (const name of Object.keys(map)) {
        const idx = ins.findIndex((i) => i && i.name === name);
        const l = _linkOf(graph, map[name]);
        if (idx < 0 || !l) continue;
        if (Number(l.target_slot) !== idx) {
            try { l.target_slot = idx; changed = true; } catch (_) {}
        }
    }
    if (changed) {
        try { node.setDirtyCanvas?.(true, true); } catch (_) {}
        try { graph?.setDirtyCanvas?.(true, true); } catch (_) {}
    }
    return changed;
}

/** 加载后统一修复：先按名字把连线放回原位，再重排端口（重排会同步 target_slot）。 */
function repairInputLinks(node) {
    try { restoreInputLinks(node); } catch (_) {}
}

/** autogrow 端口是异步长出来的：立刻试一次 + 稍后再补两次。 */
function scheduleRefSlotOrder(node) {
    try { repairInputLinks(node); } catch (_) {}
    try { ensureRefSlotOrder(node); } catch (_) {}
    for (const ms of [0, 60, 300]) {
        setTimeout(() => { try { ensureRefSlotOrder(node); } catch (_) {} }, ms);
    }
}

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
    const dom = node.addDOMWidget?.(PANEL_WIDGET, "JZL_DH_SEG_PANEL", container, {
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
    // DOM widget 的祖先链默认 min-height:auto → 面板内容一旦比节点高就顶出去（显示框超出节点）。
    // 给最近三层补 min-height:0 + overflow:hidden，高度才会被真正夹在节点内、由面板自己滚。
    try { schedulePanelClamp(container); } catch (_) {}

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

    clampNodeSize(node);

    // 面板/音频区改动后统一走这里刷新（模式、段数、方案行、卡片摘要）
    try { node.__jzlUpdateDisplay = () => { try { renderAll(node); } catch (_) {} }; } catch (_) {}

    scheduleRefSlotOrder(node);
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
    name: "JZL.DigitalHumanSegment.Panel",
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
                    clampNodeSize(this);
                    scheduleRefSlotOrder(this);
                    renderAll(this);
                } catch (_) {}
            }, 0);
            return result;
        };

        // 拖动缩放时把尺寸顶回下限（否则面板放不下、框会被挤出去）
        const onResize = nodeType.prototype.onResize;
        nodeType.prototype.onResize = function () {
            const result = onResize?.apply(this, arguments);
            try { clampNodeSize(this); } catch (_) {}
            return result;
        };

        // 接上/断开参考图时 autogrow 会长出新的 ref_image_N 槽位 → 立刻把它排回上面
        const onConnectionsChange = nodeType.prototype.onConnectionsChange;
        nodeType.prototype.onConnectionsChange = function () {
            const result = onConnectionsChange?.apply(this, arguments);
            try { scheduleRefSlotOrder(this); } catch (_) {}
            return result;
        };

        // 保存前把连线归属写进 properties（加载后按名字还原，避免「图片接口乱窜」）
        const serialize = nodeType.prototype.serialize;
        nodeType.prototype.serialize = function () {
            try { saveInputLinkMap(this); } catch (_) {}
            return serialize?.apply(this, arguments);
        };
    },

    // 载入工作流：每个节点挂好后修一次连线（resore by name → 自愈 → 排参考图端口）
    loadedGraphNode(node) {
        try {
            if (!node || node.type !== NODE_TYPE) return;
            repairInputLinks(node);
            ensureRefSlotOrder(node);
            setTimeout(() => { try { repairInputLinks(node); ensureRefSlotOrder(node); } catch (_) {} }, 0);
            setTimeout(() => { try { repairInputLinks(node); ensureRefSlotOrder(node); } catch (_) {} }, 200);
        } catch (_) {}
    },
});

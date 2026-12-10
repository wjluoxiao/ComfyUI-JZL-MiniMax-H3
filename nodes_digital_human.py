"""JZL MiniMax — 🧑‍🎤 数字人（口播 / MV）｜口播 / 歌曲 MV 节点（与「分段」节点代码完全一致）

音频驱动：音频 latent 用 ``noise_mask=0`` 锁死（模型只去噪视频），口型逐字对齐、成片直接
用源音频混流。

一镜到底：整片只做**一次**采样。采样器把长片切成若干「重叠窗口」（每窗 ≤ 分段时长，
落在模型训练区间 124~362 帧内），每次模型调用只看一窗，窗口之间按斜坡权重混合
→ 全片无剪辑点、无接缝。所以「段」不再承担质量职责；只有整片 latent / 混合缓冲区
放不进显存时（``_long_take_cap_frames`` 按画布与可用显存反推）才会再切批。

分镜生成：按面板卡片逐段独立采样（段间硬切），段与段之间不传尾部 latent。

参数与「人物替换 / 视频编辑」走同一套 ``manager_settings``：面板写什么、后端就读什么。
"""

import json
import math
import os
import re
import shutil
import sys
import time

import folder_paths
import torch

from comfy_api.latest import io

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

from . import h3_windows as _win
from . import jzl_logs as _log
from .nodes import _resize, align_frame_count
from .nodes_asset_manager import (
    VIDEO_FPS,
    _cleanup_vram,
    _cond_from_parts,
    _decode_av,
    _empty_av_latent,
    _encode_ref_to_video,
    _next_counter,
    _resolve_seed,
    _safe_story_name,
    _save_segment_mp4,
    _split_av_latent,
)
from .nodes_character_swap import (
    _cfg_bool,
    _cfg_num,
    _cfg_opt,
    _second_pass_windowed,
    _sigmas_from_text,
)

TAG = "数字人"
DEFAULT_OUT_PREFIX = "视频/数字人"

# 默认共用提示词：通用六段式（口播 / 演唱）。面板里的窗口会复用同一份提示词，
# 所以只用一套 [Shot 1]、不写镜头编号与时间码（C 线 ref2va 规范）。
DEFAULT_PROMPT = """[SHOT_START]

===H3_PROMPT===
subject_definitions:
<Subject 1> 是 <Picture 1> 中的人物。身份、五官、脸型、发型、发色、肤色、体型、服装与配饰全部以 <Picture 1> 为准；<Picture 1> 是画面内容的初始画面与场景依据。

summary:
[reference generation + audio driven] <Picture 1> 里的人担任出镜人，跟随输入音频讲话或演唱；口型、换气、停顿、神态与简单手势严格跟随输入音频，外观与身高体型以 <Picture 1> 为准。

retention_analysis:
<Picture 1>: fully_preserved —— 身份与外观（长相、发型、服装、配饰、配色）。
输入音频: fully_preserved —— 人声、语气、节奏、字句与总时长一字不改，口型严格跟着它走。
镜头与场景: fully_preserved —— 机位固定，景别、景深、构图、背景与灯光全程稳定。

detailed_description:
<Subject 1> 正面对着镜头，跟随输入音频讲话或演唱，状态松弛真实。张嘴咬字、换气、口型开合与音频逐字精准对齐，嘴型幅度与语速、音节长度匹配；演唱时面部与眼神随旋律有克制的情绪起伏，句间呼吸与停顿自然。允许配合节奏做出克制、简单的日常手部动作（单手轻抬示意、指尖微动、自然手势强调），上半身保持稳重。发型、服装与配饰造型全程锁定，不因动作而变款式、变色或变长度。机位保持固定，画面构图与主体比例全程恒定。灯光均匀、主体清晰，人脸不过曝、无光斑。画面中只有 <Subject 1> 一位出镜人，画面四角与背景保持干净空白。

[Shot 1] 机位固定，<Subject 1> 跟着输入音频自然讲话或演唱，口型与音频同步。

overall_soundscape: 声音完全沿用输入音频（原样播放，不重新生成、不改速度、不改音调，不添加额外音效）。
non_diegetic_music: N/A
[SHOT_END]"""

# 剧情版默认提示词（分镜卡片的「添加剧情文本」）：
# 前 3 段是流水账骨架，剧情全部放在 detailed_description 的填空里；音频只当 BGM。
# 只有一套 [Shot 1]、无时间码、无负向表述（C 线 ref2va 规范）。
DEFAULT_PROMPT_STORY = """[SHOT_START]

===H3_PROMPT===
subject_definitions:
<Subject 1> 是 <Picture 1> 中的主角，（填写主角描述：身份 / 服装 / 体态）。
<Subject 2> 是 <Picture 1> 中的配角，（填写配角描述：身份 / 服装 / 体态；画面只有一位出镜人时删除本行）。

summary:
[reference generation + audio reuse] 延续 <Picture 1> 中已有的画面与场景继续发展：<Subject 1> 与 <Subject 2> 在原有环境里按本段剧情自然活动；输入音频只作为背景音乐。

retention_analysis:
<Picture 1>: fully_preserved —— 人物的身份与外观（长相、发型、服装、配饰、配色）与画面场景。
输入音频: fully_preserved —— 仅作为背景音乐（BGM），内容、节奏与时长一字不改。

detailed_description:
<Subject 1> （填写主角剧情走向…），动作连贯可见。
<Subject 2> （填写配角剧情走向…），动作连贯可见；没有配角时删除本行。
两人之间的位置与朝向保持自然，（填写互动关系，例如：隔着一张木桌相对而坐，偶尔对视）。
画面中只有 <Subject 1> 与 <Subject 2> 两位出镜人，动作连贯可见；灯光均匀、主体清晰，人脸不过曝、无光斑，画面四角与背景保持干净空白。

[Shot 1] <Subject 1> 与 <Subject 2> 在既有场景中（在此填写一句话概括本段画面）。

overall_soundscape: 声音完全沿用输入音频（原样播放，不重新生成、不改速度、不改音调，不添加额外音效）。
non_diegetic_music: 背景音乐即输入音频本身，原样保留。
[SHOT_END]"""

MODE_LONG = "一镜到底"
MODE_CUT = "分镜生成"

# 段间采样方式（一镜到底）
CROSS_MIX = "整片一次混合"        # 窗口共享同一条去噪轨迹、重叠区斜坡混合（整片一致性好）
CROSS_SEQ = "逐段因果衔接"        # 每段独立采样，段首钉上一段真实尾部 latent（动作最连续）

ANCHOR_EVERY = "每窗口锚定参考图"
ANCHOR_FIRST = "仅首帧锚定"
ANCHOR_NONE = "不锚定"

DECODE_CLEANUP_OPTIONS = ["卸载显存模型", "不做清理"]

# 分段衔接：重叠帧（每段开头钉上一段尾部这么多帧，解码后丢掉）
BATCH_OVERLAP = 22
FRAME_GRID = 17                       # 模型帧网格：所有生成长度 ≡5 (mod 17)
# 单段帧数上限：模型的训练区间是 124~362 帧（分镜生成模式下的单张卡片上限）
BATCH_FRAMES_MAX = 362
# 一镜到底：整片一次采样（窗口已把每次模型调用压在一窗之内），正常情况下**不再分批**。
# 只有「整片 latent + 混合缓冲区」放不进显存时才按 _long_take_cap_frames() 算出的上限切批；
# 查不到显存时用这个保守值兜底（1195 帧 ≈ 50 秒，17k+5 网格）。
LONG_TAKE_FRAMES_MAX = 1195
# 一镜到底单批的下限：再小就没意义了（等于强制用户降分辨率），到这一步只会打印警告
LONG_TAKE_FRAMES_MIN = 124
# 单段生成的帧数下限：再短就凑不出一个可混合的窗口
SEG_FRAMES_MIN = 39
# 「分镜生成」卡片时长区间：最短 4 秒、最长 20 秒（会吸附到 5+17k 帧网格）
SEG_CARD_MIN_SECONDS = 4.0
SEG_CARD_MAX_SECONDS = 20.0
# 「分段时长 / 重叠帧数」吸附到模型帧网格（5+17k）后的可选值
SEG_SECONDS_MIN = SEG_FRAMES_MIN / 24.0
SEG_SECONDS_MAX = BATCH_FRAMES_MAX / 24.0
OVERLAP_CHOICES = (5, 22, 39, 56)
# 参考素材上限（与 ComfyUI 自带的 MiniMax H3 参考编码一致）
REF_IMAGE_MAX = 9

# ── 节点配置默认值（与前端 dhDefaults() 的 gen_params / sample_decode 同构）──
_DH_DEFAULTS = {
    "gen_params": {
        "mode": MODE_LONG,
        "megapixels": 0.4,
        # 分段时长（秒）：每段生成多少秒；内部会吸附到 5+17k 帧网格
        "segment_seconds": 5.17,
        # 默认分块数：分镜生成模式下至少切这么多段（整数，对齐 10 的倍数）
        "default_blocks": 30,
        # 重叠帧数：相邻窗口/相邻段的重叠帧（只能是 5 / 22 / 39 / 56）
        "overlap_frames": BATCH_OVERLAP,
        # 段间采样方式：整片一次混合（默认，窗口共享一条去噪轨迹）/ 逐段因果衔接
        "cross_seg": CROSS_MIX,
        # 自动分段：静音检测把切点落在语音停顿上（仅分镜生成模式生效）
        "auto_cut": False,
        # 自动分段时每段的时长范围（秒）
        "auto_cut_min": 5.0,
        "auto_cut_max": 12.0,
        "anchor": ANCHOR_FIRST,
        "anchor_ref": 1,
        "audio_guide": True,
        # 二采（放大后按同一套窗口再跑一次）
        "upscale_scale": 2.0,
        "second_mode": "放大倍数",
        "second_width": 1280,
        "second_height": 704,
    },
    # 💾 生成视频管理里的落盘选项（与前端 dhDefaults().save 同构）
    "save": {
        # 勾上 = 除了成片，额外把每段采样结果单独复制一份到 <保存目录>/<视频名称>_分段/
        "segments": False,
    },
    "sample_decode": {
        "sample_mode": "常规采样",
        "sampler": "euler",
        "scheduler": "simple",
        "sigmas_mode": "custom",
        "custom_sigmas": "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0",
        "steps": 6,
        "cfg": 1.0,
        "denoise": 1.0,
        "seed": 0,
        "seed_mode": "randomize",
        "decode_cleanup": "卸载显存模型",
        "second": {
            "enabled": False,
            "sampler": "euler",
            "scheduler": "simple",
            "sigmas_mode": "custom",
            "custom_sigmas": "0.909375, 0.725, 0.421875, 0.0000",
            "steps": 3,
            "denoise": 0.30,
            "precision": "fp32",
            "upscaler_model": "",
            "device": "cuda",
            "enable_chunking": True,
            "tiling": "关闭",
            "tiling_tiles": 2,
            "tiling_overlap": 128,
        },
    },
}


def _fmt_secs(sec):
    """秒 → 「49.6 秒」/「3 分 36 秒」，日志里更好读。"""
    try:
        sec = float(sec)
    except Exception:
        return "?"
    if sec < 60:
        return f"{sec:.1f} 秒"
    m, s = divmod(int(round(sec)), 60)
    if m < 60:
        return f"{m} 分 {s} 秒"
    h, m = divmod(m, 60)
    return f"{h} 小时 {m} 分"


def _norm_anchor(value):
    """锚定档位归一化：历史配置里的「每窗口锚定参考图」已废弃
    （它会把参考图钉在每个窗口起点 → 姿势每隔一个窗口被拽回参考姿态）。
    旧工作流统一迁移到「仅首帧锚定」。"""
    v = str(value or "").strip()
    if v == ANCHOR_NONE:
        return ANCHOR_NONE
    return ANCHOR_FIRST


def _parse_dh_settings(raw):
    """manager_settings JSON → 规范化配置（缺键/脏值一律安全回退默认值）。"""
    cfg = json.loads(json.dumps(_DH_DEFAULTS))
    if isinstance(raw, str) and raw.strip():
        try:
            got = json.loads(raw)
        except Exception:
            _log.key(f"[JZL-{TAG}] ⚠️ 节点配置 JSON 解析失败 → 本次全部使用默认配置")
            got = None
        if isinstance(got, dict):
            for grp in ("gen_params", "save", "sample_decode"):
                src = got.get(grp)
                if isinstance(src, dict):
                    for k, v in src.items():
                        if isinstance(v, dict) and isinstance(cfg[grp].get(k), dict):
                            cfg[grp][k].update({kk: vv for kk, vv in v.items() if vv is not None})
                        elif v is not None:
                            cfg[grp][k] = v
    gp, sd = cfg["gen_params"], cfg["sample_decode"]
    sv = cfg.get("save") or {}
    second = sd.get("second") or {}

    cfg["save"] = {
        # 💾「保存分段视频」：每段采样结果额外复制一份到 <保存目录>/<视频名称>_分段/
        "segments": _cfg_bool(sv, "segments", False),
    }

    cfg["gen_params"] = {
        "mode": _cfg_opt(gp, "mode", MODE_LONG, (MODE_LONG, MODE_CUT)),
        "megapixels": _cfg_num(gp, "megapixels", 0.4, 0.1, 4.0),
        "segment_seconds": _cfg_num(gp, "segment_seconds", 5.17,
                                    SEG_SECONDS_MIN, SEG_SECONDS_MAX),
        # 默认分块数：四舍五入到 10 的倍数，最少 10
        "default_blocks": int(round(_cfg_num(gp, "default_blocks", 30, 10, 300) / 10.0)) * 10,
        "overlap_frames": _snap_overlap(_cfg_num(gp, "overlap_frames", BATCH_OVERLAP,
                                                 5, 56)),
        "cross_seg": _cfg_opt(gp, "cross_seg", CROSS_MIX, (CROSS_MIX, CROSS_SEQ)),
        "auto_cut": _cfg_bool(gp, "auto_cut", False),
        "auto_cut_min": _cfg_num(gp, "auto_cut_min", 5.0, SEG_CARD_MIN_SECONDS,
                                 SEG_CARD_MAX_SECONDS),
        "auto_cut_max": _cfg_num(gp, "auto_cut_max", 12.0, SEG_CARD_MIN_SECONDS,
                                 SEG_CARD_MAX_SECONDS),
        "anchor": _norm_anchor(gp.get("anchor")),
        "anchor_ref": int(_cfg_num(gp, "anchor_ref", 1, 1, REF_IMAGE_MAX)),
        "audio_guide": _cfg_bool(gp, "audio_guide", True),
        "upscale_scale": _cfg_num(gp, "upscale_scale", 2.0, 1.0, 4.0),
        "second_mode": _cfg_opt(gp, "second_mode", "放大倍数", ("目标分辨率", "放大倍数")),
        "second_width": int(_cfg_num(gp, "second_width", 1280, 32, 4096)),
        "second_height": int(_cfg_num(gp, "second_height", 704, 32, 4096)),
    }
    cfg["sample_decode"] = {
        # 联合窗口采样与渐进分辨率不兼容 → 固定常规采样（与人物替换同一约束）
        "sample_mode": "常规采样",
        "sampler": str(sd.get("sampler") or "euler"),
        "scheduler": str(sd.get("scheduler") or "simple"),
        "sigmas_mode": _cfg_opt(sd, "sigmas_mode", "custom", ("scheduler", "custom")),
        "custom_sigmas": str(sd.get("custom_sigmas")
                             or "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"),
        "steps": int(_cfg_num(sd, "steps", 6, 1, 200)),
        "cfg": _cfg_num(sd, "cfg", 1.0, 0.0, 100.0),
        "denoise": _cfg_num(sd, "denoise", 1.0, 0.0, 1.0),
        "seed": sd.get("seed", 0),
        "seed_mode": str(sd.get("seed_mode") or "randomize"),
        "decode_cleanup": _cfg_opt(sd, "decode_cleanup", "卸载显存模型",
                                   tuple(DECODE_CLEANUP_OPTIONS)),
        "second": {
            "enabled": _cfg_bool(second, "enabled", False),
            "sampler": str(second.get("sampler") or "euler"),
            "scheduler": str(second.get("scheduler") or "simple"),
            "sigmas_mode": _cfg_opt(second, "sigmas_mode", "custom", ("scheduler", "custom")),
            "custom_sigmas": str(second.get("custom_sigmas")
                                 or "0.909375, 0.725, 0.421875, 0.0000"),
            "steps": int(_cfg_num(second, "steps", 3, 1, 200)),
            "denoise": _cfg_num(second, "denoise", 0.30, 0.0, 1.0),
            # 下面这几个由「🎭 采样解码设置 → 二次采样」直接写入，原样透传给放大器
            "precision": str(second.get("precision") or "fp32"),
            "upscaler_model": str(second.get("upscaler_model") or ""),
            "device": str(second.get("device") or "cuda"),
            "enable_chunking": _cfg_bool(second, "enable_chunking", True),
            "tiling": str(second.get("tiling") or "关闭"),
            "tiling_tiles": int(_cfg_num(second, "tiling_tiles", 2, 2, 8)),
            "tiling_overlap": int(_cfg_num(second, "tiling_overlap", 128, 0, 512)),
        },
    }
    return cfg


def _snap_overlap(frames):
    """重叠帧数吸附到最近的合法值（5+17k：5 / 22 / 39 / 56）。"""
    try:
        v = int(round(float(frames)))
    except Exception:
        v = BATCH_OVERLAP
    return int(min(OVERLAP_CHOICES, key=lambda c: (abs(c - v), -c)))


def _snap_seg_frames(seconds):
    """「分段时长（秒）」→ 模型帧网格上的帧数（5+17k，夹在 39~362 之间）。

    只用于「一采窗口长度」；段（批）长度由 _plan_batches 按训练区间自动决定。
    """
    try:
        want = int(round(float(seconds) * VIDEO_FPS))
    except Exception:
        want = 124
    want = max(SEG_FRAMES_MIN, min(BATCH_FRAMES_MAX, want))
    snapped = align_frame_count(want)
    if snapped > BATCH_FRAMES_MAX:
        snapped = 5 + 17 * ((BATCH_FRAMES_MAX - 5) // 17)
    return int(snapped)


def _frames_to_sec_text(frames):
    """帧数 → 「12.75s（306 帧）」这种给面板用的显示文本。"""
    f = int(frames or 0)
    return f"{f / float(VIDEO_FPS):.2f}s（{f} 帧）"


# ── 音频加载（节点自带，不用外接 LoadAudio）─────────────────────────────────

AUDIO_EXTS = (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma", ".webm")


def list_input_audios():
    """input 目录下的音频文件名（给面板下拉用）。"""
    try:
        d = folder_paths.get_input_directory()
        if not os.path.isdir(d):
            return []
        return sorted(f for f in os.listdir(d) if f.lower().endswith(AUDIO_EXTS))
    except Exception:
        return []


def load_audio_any(name):
    """按文件名（input 目录内）加载音频 → {"waveform": [1,C,L], "sample_rate": SR}。"""
    if not name or str(name).strip() in ("", "none"):
        raise ValueError("没有选择音频文件（在节点的音频区选择或上传一个）")
    path = folder_paths.get_annotated_filepath(str(name))
    if not path or not os.path.isfile(path):
        raise ValueError(f"音频文件不存在：{name}")
    from comfy_extras.nodes_audio import load as _load_audio

    wav, sr = _load_audio(path)
    return {"waveform": wav.unsqueeze(0), "sample_rate": int(sr)}


def slice_audio_time(audio, start_time=0.0, duration=0.0):
    """按「开始时间 / 时长（秒）」切音频；duration <= 0 表示切到结尾。"""
    if audio is None or audio.get("waveform") is None:
        raise ValueError("音频为空")
    wf = audio["waveform"]
    sr = int(audio.get("sample_rate") or 0)
    if sr <= 0:
        raise ValueError("音频采样率无效")
    total = int(wf.shape[-1])
    a = max(0, min(total, int(round(float(start_time or 0.0) * sr))))
    if float(duration or 0.0) > 0:
        b = min(total, a + int(round(float(duration) * sr)))
    else:
        b = total
    if b <= a:
        raise ValueError("音频切片为空：请检查「开始时间 / 音频时长」")
    return {"waveform": wf[..., a:b], "sample_rate": sr}

def _canvas_for(img_w, img_h, megapixels):
    """参考图宽高比 + 百万像素 → 32 对齐的生成画布。"""
    img_w = max(1, int(img_w))
    img_h = max(1, int(img_h))
    ratio = img_w / float(img_h)
    area = max(0.01, float(megapixels)) * 1024 * 1024
    width = math.sqrt(area * ratio)
    height = width / ratio
    return (max(32, int(round(width / 32.0)) * 32),
            max(32, int(round(height / 32.0)) * 32))


def _out_dir_prefix(prefix, fallback="数字人"):
    """「视频/数字人」→ (output 下的目录绝对路径, 文件名前缀)。"""
    root = folder_paths.get_output_directory()
    raw = str(prefix or "").strip().replace("\\", "/").strip("/") or f"视频/{fallback}"
    parts = [p for p in raw.split("/") if p]
    name = _safe_story_name(parts[-1]) if parts else fallback
    folder = os.path.join(root, *parts[:-1]) if len(parts) > 1 else root
    return folder, (name or fallback)


def _suffix_no(name):
    """Autogrow 端口名 → 序号（ref_image_3 → 3）；没有数字就按 0。"""
    m = re.search(r"(\d+)$", str(name or ""))
    return int(m.group(1)) if m else 0


def _autogrow_list(mapping):
    """Autogrow 输入（{ref_image_0: IMAGE, ...}）→ 按端口序号排好的列表，跳过空端口。

    提示词里的 ``<Picture N>`` 是 1 基，所以第 i 个非空项对应 ``<Picture i+1>``。
    """
    if not mapping:
        return []
    if not isinstance(mapping, dict):
        return [v for v in (mapping or []) if v is not None]
    items = sorted(mapping.items(), key=lambda kv: _suffix_no(kv[0]))
    return [v for _k, v in items if v is not None]


def _encode_audio_locked(audio_vae, audio, target_t, tag=TAG):
    """把源音频编码成「整片音频 latent」，并强制长度 = 模型的音频 token 数。

    长度必须严格等于 ``h3_windows.audio_tokens(帧数)``，否则窗口采样会直接报长度不一致。
    短了补零（= 静音，mask 依然是 0 表示不重采样），长了截断。
    """
    from comfy_extras.nodes_audio import VAEEncodeAudio

    z = VAEEncodeAudio.execute(audio_vae, audio).args[0]["samples"]
    cur = int(z.shape[-1])
    if cur > target_t:
        _log.info(f"[JZL-{tag}]   音频 latent 截断：{cur} → {target_t} 步")
        z = z[..., :target_t]
    elif cur < target_t:
        _log.info(f"[JZL-{tag}]   音频 latent 补零：{cur} → {target_t} 步（尾部静音，不重采样）")
        z = torch.nn.functional.pad(z, (0, target_t - cur))
    return z.contiguous()


def _slice_audio(audio, start_frame, keep_frames, fps=VIDEO_FPS):
    """按帧号切音频（帧 ↔ 秒 用 24fps 编辑时钟）。"""
    if audio is None or audio.get("waveform") is None:
        return None
    sr = int(audio.get("sample_rate") or 0)
    if sr <= 0:
        return None
    wf = audio["waveform"]
    total = int(wf.shape[-1])
    a = max(0, min(total, int(round(start_frame / float(fps) * sr))))
    b = max(a, min(total, a + int(round(keep_frames / float(fps) * sr))))
    return {"waveform": wf[..., a:b], "sample_rate": sr}


def _decode_one_chunk(vae, audio_vae, samples, chunk, sample_decode=None, tag=TAG):
    """解码一个「解码块」：切 latent → 解码 → 丢掉块首的上下文帧（VAE 时序因果）。

    sample_decode 透传给 `_decode_av`：其中的「解码后清理=卸载显存模型」决定解码前是否
    把采样模型退回内存。不传就等于永远不卸载 —— 采样模型和 VAE 同抢显存，解码会慢好几倍。
    """
    from comfy_extras.nodes_lt import LTXVConcatAVLatent

    video_latent, audio_latent = _split_av_latent(samples)
    v0, v1 = chunk["video"]
    a0, a1 = chunk["audio"]
    v_part = dict(video_latent)
    v_part["samples"] = video_latent["samples"][:, :, int(v0):int(v1)]
    a_part = dict(audio_latent)
    a_part["samples"] = audio_latent["samples"][..., int(a0):int(a1)]
    part = LTXVConcatAVLatent.execute(v_part, a_part).args[0]
    image, _audio = _decode_av(vae, audio_vae, part, sample_decode, tag=tag, skip_audio=True)
    if image is None:
        raise RuntimeError("VAE 解码返回空画面（检查「视觉VAE」是否接对、是否与模型匹配）")
    drop = int(chunk["drop_frames"])
    if drop:
        image = image[drop:]
    return image


# ── 分段：默认按单段帧数均分，面板可改成逐段自定义 ──────────────────────────


def _plan_batches_once(total, n, overlap):
    """把整片均分成 n 段（内部用）。

    帧数恒为 5+17k ⇒ 令 total = 17T+5。第 0 段输出 out0 = 17a0+5（不带重叠头），
    其余段 out_i = 17a_i（生成长度 = out_i + overlap，overlap = 22 ≡ 5 mod 17，对齐仍是 5+17k）。
    """
    T = (int(total) - 5) // 17
    if n <= 1 or T <= 0:
        return [(0, int(total), 0, int(total))]
    overlap = max(0, int(overlap))
    q, r = divmod(T, n)
    groups = [q + 1] * r + [q] * (n - r)
    pos, out = 0, []
    for i, a in enumerate(groups):
        if i == 0:
            out0 = 17 * a + 5
            out.append((pos, out0, 0, out0))
            pos += out0
        else:
            out_i = 17 * a
            out.append((pos, out_i + overlap, overlap, out_i))
            pos += out_i
    return out


def _long_take_cap_frames(width, height, model=None, free_bytes=None, model_bytes=None):
    """一镜到底「单批上限」帧数 —— 唯一的约束是显存，不是模型训练区间。

    一镜到底每批就是一个窗口（分段时长），窗口内部不再切分；批与批之间用上一批真实的
    尾部 latent 衔接。所以这里只要保证「一批的 latent + 采样器缓冲区」放得进显存即可：
    按画布反推，最多吃「装完模型后剩余显存」的 1/3，剩下的留给窗口激活值。

    返回恒为 17k+5 网格；显存查不到时退回 LONG_TAKE_FRAMES_MAX（保守 50 秒）。
    free_bytes / model_bytes 仅供测试注入。
    """
    # 每帧的 latent 元素数：24 通道 × 5/17 个时间 token × 空间（H/16 × W/16）
    per_frame = 24.0 * (5.0 / 17.0) * max(1, height // 16) * max(1, width // 16)
    # 整片级缓冲约 4 份（latent / noise / 输出 / 混合视频+权重），按 float32 计
    per_frame_bytes = per_frame * 4.0 * 4.0
    try:
        if free_bytes is None:
            import comfy.model_management as _mm
            free_bytes = float(_mm.get_free_memory())
            if model_bytes is None and model is not None:
                model_bytes = float(_mm.module_size(getattr(model, "model", model)))
        model_bytes = float(model_bytes or 0.0)
        # 模型还没加载：先预留 1.15 倍权重，剩下的才算能拿来放整片缓冲
        budget = max(0.0, float(free_bytes) - model_bytes * 1.15) * 0.33
    except Exception:
        budget = 0.0
    if budget <= 0:
        return LONG_TAKE_FRAMES_MAX
    frames = max(LONG_TAKE_FRAMES_MIN, int(budget / max(1.0, per_frame_bytes)))
    return 5 + 17 * max(1, (frames - 5) // 17)


def _plan_batches(total, batch_frames, overlap=BATCH_OVERLAP):
    """把整片均分成若干「采样批次」，每批长度不超过 ``batch_frames``。

    返回 [(pos, gen_len, head, out_len)]。``batch_frames <= 0`` 或整片不超过它时只有一批。
    每批推进量恒为 17 的倍数 ⇒ 批与批的帧网格天然对齐，不会累积错位。

    注意：一批内部还会再切重叠窗口（每窗 ≤ 分段时长），所以「批」不是质量边界，
    只是显存边界 —— 一镜到底按显存算（``_long_take_cap_frames``），分镜生成走面板卡片。
    """
    total = int(total)
    overlap = max(0, int(overlap))
    cap = int(batch_frames or 0)
    if cap <= 0:
        return [(0, total, 0, total)]
    cap = max(SEG_FRAMES_MIN, cap)
    if total <= cap:
        return [(0, total, 0, total)]
    a0_max = max(1, (cap - 5) // 17)
    ai_max = max(1, (cap - overlap) // 17)
    T = (total - 5) // 17
    n = 1
    while a0_max + (n - 1) * ai_max < T:
        n += 1
    plan = _plan_batches_once(total, n, overlap)
    guard = 0
    while any(g > cap for _p, g, _h, _o in plan) and guard < 64:
        n += 1
        plan = _plan_batches_once(total, n, overlap)
        guard += 1
    return plan


# 卡片时长区间 → 帧数区间（向下/向上取到 5+17k 网格）：
#   第 0 段输出 ≡ 5 (mod 17)：4s→107 帧(4.46s)，20s→464 帧(19.33s)
#   其余段输出 ≡ 0 (mod 17)：4s→102 帧(4.25s)，20s→476 帧(19.83s)
_CARD_MIN_FRAMES_IDX0 = 5 + 17 * int(math.ceil(
    (SEG_CARD_MIN_SECONDS * VIDEO_FPS - 5) / 17.0))
_CARD_MAX_FRAMES_IDX0 = 5 + 17 * int(math.floor(
    (SEG_CARD_MAX_SECONDS * VIDEO_FPS - 5) / 17.0))
_CARD_MIN_FRAMES = 17 * int(math.ceil(SEG_CARD_MIN_SECONDS * VIDEO_FPS / 17.0))
_CARD_MAX_FRAMES = 17 * int(math.floor(SEG_CARD_MAX_SECONDS * VIDEO_FPS / 17.0))


def _seg_out_limits(index, overlap):
    """某一段的「输出帧数」上下限：卡片时长恒在 4~20 秒之间。

    第 0 段不带重叠头（输出 ≡ 5 mod 17），其余段要腾出 overlap 给生成长度（输出 ≡ 0 mod 17）。
    """
    if index == 0:
        return _CARD_MIN_FRAMES_IDX0, _CARD_MAX_FRAMES_IDX0
    return _CARD_MIN_FRAMES, _CARD_MAX_FRAMES


def _snap_out(frames, index, overlap):
    """把用户填的段时长吸附成合法输出帧数（恒在 4~20 秒区间内）。

    第 0 段输出 ≡ 5 (mod 17)；其余段输出 ≡ 0 (mod 17)
    （这样生成长度 = 输出 + overlap 依然是 5+17k）。
    """
    try:
        want = int(frames or 0)
    except Exception:
        want = 0
    lo, hi = _seg_out_limits(index, overlap)
    if index == 0:
        k = int(round((max(lo, min(hi, want)) - 5) / 17.0))
        k = max((lo - 5) // 17, min((hi - 5) // 17, k))
        return int(5 + 17 * k)
    k = int(round(max(lo, min(hi, want)) / 17.0))
    k = max(lo // 17, min(hi // 17, k))
    return int(17 * k)


def _snap_out_down(frames, index, overlap):
    """把帧数「向下」吸附到合法输出帧数（用于把某段截到剩余音频长度）。"""
    try:
        want = int(frames or 0)
    except Exception:
        want = 0
    lo, hi = _seg_out_limits(index, overlap)
    want = min(hi, int(want))
    if want < lo:
        return 0                      # 剩余长度连一段最小都装不下 → 这一段放不进去
    if index == 0:
        out = 5 + 17 * ((want - 5) // 17)
    else:
        out = 17 * (want // 17)
    return int(out) if out >= lo else 0


def _normalize_segments(specs, total, overlap, default_prompt="", default_ref=1):
    """把面板给的段列表规范化成「首尾相接、不重不漏」的分段计划。

    spec 的 frames 是用户在小卡片里设定的**输出帧数**，必须原样生效：
      · 不超过单段上限 → 就按它（只做 5+17k 网格吸附），绝不按「每段时长」再切一刀；
      · 超过单段上限 → 均分成几个子段（模型单次调用的物理上限）；
      · 超出音频长度 → 该卡片整张丢弃（UI 上本来就标红「未使用」），
        **绝不**回头把前面已经定好的卡片缩短。
    只有「所有卡片加起来还没铺满音频」时才往后补默认段。

    返回 [(pos, gen_len, head, out_len, prompt, ref, first, last)]。
    """
    total = int(total)
    overlap = max(0, int(overlap))
    specs = [s for s in (specs or []) if isinstance(s, dict)]
    user_specs = bool(specs)      # 面板卡片（用户设定的时长）→ 一律不补段、不改前面的段
    if not specs:
        specs = [{"frames": total, "prompt": default_prompt, "ref": default_ref,
                  "first": "", "last": ""}]

    items = []
    remaining = total
    for s in specs:
        if remaining <= 0:
            break
        try:
            want = int(s.get("frames") or 0)
        except Exception:
            want = 0
        prompt = str(s.get("prompt") or "").strip() or default_prompt
        ref = max(1, int(s.get("ref") or default_ref))
        first = str(s.get("first") or "").strip()
        last = str(s.get("last") or "").strip()
        idx0 = len(items)
        _lo, hi = _seg_out_limits(idx0, overlap)

        if user_specs:
            # 卡片时长就是最终段长：只做 5+17k 网格吸附 + 截到剩余音频，
            # 绝不按「每段时长」再切一刀，也不因为「超过单段上限」拆段
            # （太长时由窗口化采样处理，段内依然是整段一次混合）。
            out = _snap_out(want, idx0, overlap)
            if out > remaining:
                out = _snap_out_down(remaining, idx0, overlap)
                if out <= 0:
                    break
            items.append({"out": out, "prompt": prompt, "ref": ref,
                          "first": first, "last": last})
            remaining -= out
            continue

        if want <= hi:
            out = _snap_out(want, idx0, overlap)
            if out > remaining:
                # 这张卡片比剩下的音频长：只把它截到剩余长度（前面已定的段一个都不动）
                out = _snap_out_down(remaining, idx0, overlap)
                if out <= 0:
                    break
            items.append({"out": out, "prompt": prompt, "ref": ref,
                          "first": first, "last": last})
            remaining -= out
            continue

        # 超过模型单段上限：均分成若干子段（提示词/参考图原样继承）
        k = max(2, int(math.ceil(want / float(hi))))
        per = want / float(k)
        for j in range(k):
            if remaining <= 0:
                break
            idx = len(items)
            lo, hi2 = _seg_out_limits(idx, overlap)
            out = _snap_out(per, idx, overlap)
            if out > remaining:
                out = _snap_out_down(remaining, idx, overlap)
                if out <= 0:
                    break
            items.append({
                "out": out, "prompt": prompt, "ref": ref,
                # 首帧只给第一个子段、尾帧只给最后一个子段
                "first": first if j == 0 else "",
                "last": last if j == k - 1 else "",
            })
            remaining -= out

    def _sum():
        return sum(it["out"] for it in items)

    # 卡片加起来没铺满音频 → 往后补默认段（默认提示词 / 参考图配置里的锚定图）
    # ⚠️ 用户自己排的卡片不补：卡片总长短于音频 = 就生成这么长（尾部音频不参与），
    #    这样「卡片设多少就是多少」，不会被我们偷偷加段或改段。
    guard = 0
    while (not user_specs) and _sum() < total and guard < 4000:
        guard += 1
        rest = total - _sum()
        idx = len(items)
        lo, hi = _seg_out_limits(idx, overlap)
        add = _snap_out(min(hi, max(lo, rest)), idx, overlap)
        if add <= 0 or add > hi:
            add = hi
        items.append({"out": add, "prompt": default_prompt, "ref": default_ref,
                      "first": "", "last": ""})

    # 兜底：补段导致超出时只缩「我们自己补的最后一段」，用户填的卡片一律不动
    guard = 0
    while (not user_specs) and _sum() > total and guard < 8000:
        guard += 1
        moved = False
        for i in range(len(items) - 1, -1, -1):
            lo, _hi = _seg_out_limits(i, overlap)
            nxt = items[i]["out"] - 17
            if lo <= nxt:
                items[i]["out"] = nxt
                moved = True
                if _sum() <= total:
                    break
        if moved:
            continue
        if len(items) > 1:
            items.pop()
        else:
            raise ValueError(f"音频 {total} 帧无法用当前分段时长装下")
    # 自动切：删段后可能变短 → 再补一次，直到刚好等于音频长度
    guard = 0
    while (not user_specs) and _sum() < total and guard < 4000:
        guard += 1
        rest = total - _sum()
        idx = len(items)
        lo, hi = _seg_out_limits(idx, overlap)
        add = _snap_out(min(hi, max(lo, rest)), idx, overlap)
        if add <= 0 or add > hi:
            add = hi
        items.append({"out": add, "prompt": default_prompt, "ref": default_ref,
                      "first": "", "last": ""})

    if user_specs:
        if _sum() <= 0:
            raise ValueError("分镜卡片没有任何可用时长")
        # 卡片总长略短于音频 → 只把「最后一段」往后补到音频结尾（网格以内），
        # 前面的卡片一格都不动。补不满（超单段上限）就只生成到卡片覆盖处。
        rest = total - _sum()
        # 只吸收「小尾巴」（剩余不足最后一段自身长度）；差距很大说明用户就是排得短，
        # 绝不把用户填的段撑大。
        if 0 < rest < items[-1]["out"]:
            i = len(items) - 1
            _lo2, hi2 = _seg_out_limits(i, overlap)
            want2 = min(hi2, items[i]["out"] + rest)
            got = _snap_out_down(want2, i, overlap)
            if got > items[i]["out"]:
                items[i]["out"] = got
        if _sum() > total:
            raise ValueError(f"分段时长与音频 {total} 帧对不上（内部规范化失败）")
        # 卡片总长 < 音频：只生成卡片覆盖的部分（尾部音频自动不参与）
    elif _sum() != total:
        raise ValueError(f"分段时长与音频 {total} 帧对不上（内部规范化失败）")

    plan, pos = [], 0
    for i, it in enumerate(items):
        head = 0 if i == 0 else overlap
        plan.append((pos, it["out"] + head, head, it["out"], it["prompt"], it["ref"],
                     it.get("first") or "", it.get("last") or ""))
        pos += it["out"]
    return plan


def _parse_segment_settings(raw):
    """解析面板写入的 segment_settings JSON；坏数据一律当作「没填」，回退默认分段。"""
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    segs = data.get("segments")
    if not isinstance(segs, list) or not segs:
        return None
    out = []
    for s in segs:
        if not isinstance(s, dict):
            continue
        try:
            frames = int(s.get("frames") or 0)
        except Exception:
            frames = 0
        try:
            ref = int(s.get("ref") or 1)
        except Exception:
            ref = 1
        out.append({
            "frames": frames,
            "prompt": str(s.get("prompt") or ""),
            "ref": ref,
            # 首帧图 / 尾帧图：input 目录下的相对路径（如 jzl/image/xxx.png），空 = 没给
            "first": str(s.get("first") or "").strip(),
            "last": str(s.get("last") or "").strip(),
        })
    return out or None


# ── 自动分段：用静音检测把切点落在语音停顿上 ──────────────────────────────

def _frame_rms(waveform, sample_rate, fps=VIDEO_FPS):
    """逐帧 RMS（24fps 编辑时钟）：静音检测的输入。纯 torch，无额外依赖。"""
    x = waveform.float()
    if x.dim() > 2:
        x = x.reshape(-1, x.shape[-1])
    if x.dim() == 1:
        x = x.unsqueeze(0)
    energy = (x ** 2).mean(dim=0)                 # [L] 每采样点能量（各声道平均）
    total = int(energy.shape[-1])
    sr = float(sample_rate or 0)
    if total <= 0 or sr <= 0:
        return []
    n = max(1, int(round(total * float(fps) / sr)))
    cs = torch.cumsum(energy, 0)
    edges = torch.clamp(
        torch.round(torch.arange(1, n + 1, dtype=torch.float64) * (sr / float(fps))).long(),
        1, total)
    prev = torch.cat([torch.zeros(1, dtype=torch.long), edges[:-1]])
    head = torch.where(prev > 0, cs[(prev - 1).clamp(min=0)], torch.zeros_like(cs[edges - 1]))
    sums = cs[edges - 1] - head
    counts = (edges - prev).clamp(min=1).double()
    rms = torch.sqrt((sums.double() / counts).clamp(min=0))
    return [float(v) for v in rms]


def _silence_midpoints(rms, fps=VIDEO_FPS, min_pause_sec=0.18):
    """静音段中点（帧号）——优先把切点落在这里。

    阈值取「第 20 百分位」与「最大值的 4%」的较大者：既不会被整片底噪骗到，
    也不会在有持续背景音乐时判不出停顿。
    """
    if not rms:
        return []
    vals = sorted(rms)
    p20 = vals[max(0, min(len(vals) - 1, int(len(vals) * 0.20)))]
    peak = max(vals) or 1e-6
    thr = max(p20 * 1.6, peak * 0.04, 1e-6)
    need = max(2, int(round(float(min_pause_sec) * fps)))
    out, run = [], 0
    for i, v in enumerate(rms):
        if v <= thr:
            run += 1
            continue
        if run >= need:
            out.append(i - run // 2)
        run = 0
    if run >= need:
        out.append(len(rms) - run // 2)
    return out


def plan_auto_cuts(waveform, sample_rate, total_frames, min_sec, max_sec,
                   overlap=BATCH_OVERLAP, fps=VIDEO_FPS):
    """静音驱动的分段边界（帧号列表，含 0 与 total）。

    · 切点吸附到模型帧网格 **≡5 (mod 17)**：第 0 段输出 5+17k、其余段 17k，
      这样每段「落盘帧数」都能精确落在 5+17k 上，且总和恒等于 total。
    · 每段时长被夹在 [min_sec, max_sec] 内；区间内优先挑静音中点，找不到就硬切在边界。
    """
    total = int(total_frames)
    if total <= 5:
        return [0, total]
    lo = max(SEG_FRAMES_MIN, _CARD_MIN_FRAMES, int(round(float(min_sec) * fps)))
    hi = max(lo + FRAME_GRID, int(round(float(max_sec) * fps)))
    hi = min(hi, _CARD_MAX_FRAMES + overlap)      # 留出重叠头，生成长度仍在网格内
    if hi <= lo:
        hi = lo + FRAME_GRID

    pauses = _silence_midpoints(_frame_rms(waveform, sample_rate, fps), fps)

    def _grid(f):
        """最近的一个 ≡5 (mod 17) 帧号。"""
        k = int(round((int(f) - 5) / float(FRAME_GRID)))
        return 5 + FRAME_GRID * k

    cuts = [0]
    pos = 0
    guard = 0
    while total - pos > hi and guard < 4000:
        guard += 1
        want_lo, want_hi = pos + lo, min(total - _CARD_MIN_FRAMES, pos + hi)
        if want_hi <= want_lo:
            want_hi = want_lo + FRAME_GRID
        cands = [_grid(p) for p in pauses if want_lo <= p <= want_hi]
        if cands:
            # 优先「离理想位置最近」的停顿：理想位置取区间中点
            mid = (want_lo + want_hi) // 2
            nxt = min(cands, key=lambda c: abs(c - mid))
        else:
            nxt = _grid(want_hi)
        nxt = max(want_lo, min(want_hi, nxt))
        if nxt <= pos:
            nxt = _grid(want_hi)
            if nxt <= pos:
                break
        cuts.append(nxt)
        pos = nxt

    # 尾段太短（< 4s）时并到上一段
    while len(cuts) > 1 and (total - cuts[-1]) < _CARD_MIN_FRAMES:
        cuts.pop()
    cuts.append(total)
    # 保证每段 ≥ 下限：不足就从后往前合并
    changed = True
    while changed and len(cuts) > 2:
        changed = False
        for i in range(len(cuts) - 2, 0, -1):
            if cuts[i + 1] - cuts[i] < _CARD_MIN_FRAMES:
                cuts.pop(i)
                changed = True
                break
    return cuts


def _load_frame_image(path):
    """首帧/尾帧图路径 → IMAGE tensor [1,H,W,C]（找不到返回 None，不抛异常）。"""
    if not path:
        return None
    try:
        from .nodes_h3_media_loader import load_image, resolve_media_path
        abs_path = resolve_media_path(path)
        if not abs_path:
            _log.key(f"[JZL-{TAG}] ⚠️ 首尾帧图找不到文件：{path}")
            return None
        return load_image(abs_path)
    except Exception as exc:
        _log.key(f"[JZL-{TAG}] ⚠️ 首尾帧图读取失败（{path}）：{exc}")
        return None


def _batch_audio_latent(full_z, gen_len, start_frame=0):
    """从「整片音频 latent」里切出本段要用的那一段（长度 = 本段视频帧对应的音频 token 数）。

    ``start_frame`` 是本段**生成范围**的起始源帧（= pos − head；第一批就是 pos）。
    ⚠️ 必须是「本段在整片里的位置」，不能只传 head —— 否则第 2 段起会一直拿开头的音频，
    画面在后段、口型还在开头（音画完全错位）。

    从整片切而不是逐段重新编码：重新编码会因每段起点不同产生几毫秒舍入偏差，
    段数一多就累积成可听的音画不同步。
    """
    want = _win.audio_tokens(int(gen_len))
    a0 = max(0, int(round(max(0, int(start_frame)) * _win.AUDIO_PER_FRAME)))
    seg = full_z[..., a0:a0 + want]
    if int(seg.shape[-1]) < want:
        seg = torch.nn.functional.pad(seg, (0, want - int(seg.shape[-1])))
    return seg.contiguous()


def _tail_guide(samples, overlap=BATCH_OVERLAP):
    """取上一段采样结果的「尾部 overlap 帧」latent，用作下一段第 0 帧的引导。"""
    tokens = _win.video_tokens(int(overlap))
    tensors = samples.tensors if getattr(samples, "is_nested", False) else [samples]
    video = tensors[0]
    return video[:, :, int(video.shape[2]) - int(tokens):].contiguous()


def _build_window_cond(clip, prompt, ref_items, ref_blocks, window, anchor_latent,
                       keep_image_anchor, audio_slice, tail_latent=None,
                       last_latent=None, last_index=0):
    """单个窗口的条件：参考块 + 首帧（参考图 / 上一段尾部 / 首帧图）+ 尾帧图 + 该窗口音频片。

    ⚠️ 关键帧的 ``resolved_frame_index`` 是**窗口内坐标**（我们的窗口采样每次只喂一个窗口），
    所以首帧恒为 0，尾帧由调用方换算成窗口内索引传进来。
    参考块（ref_items / ref_blocks）由调用方算好后复用；这里只做文本编码。
    """
    import node_helpers

    cond = _cond_from_parts(clip, prompt, ref_items, ref_blocks)

    anchor0 = {"resolved_frame_index": 0}
    if keep_image_anchor and anchor_latent is not None:
        anchor0["latent"] = anchor_latent
    if tail_latent is not None:
        anchor0["latent"] = tail_latent          # 上一段的尾部：时间延续优先于参考图
    if audio_slice is not None:
        anchor0["audio_latent"] = audio_slice
    keyframes = [anchor0] if len(anchor0) > 1 else []
    if last_latent is not None:
        keyframes.append({"resolved_frame_index": int(last_index), "latent": last_latent})
    return node_helpers.conditioning_set_values(cond, {"minimax_keyframes": keyframes})


class JZL_MiniMaxDigitalHuman(io.ComfyNode):
    """数字人（口播 / 歌曲MV）— 音频驱动 + 窗口混合采样，段内无剪辑点、段间 latent 衔接。"""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="JZL_MiniMaxDigitalHuman",
            display_name="JZL - 🧑‍🎤 MiniMax-H3 数字人（口播 / MV）",
            category="JZL/MiniMax",
            description=(
                "音频驱动的数字人口播 / 歌曲 MV。音频用 noise_mask=0 锁死（口型逐字对齐、成片直接用源音频），"
                "视频按段采样 + 重叠窗口加权混合（段内无剪辑点），段与段用尾部 latent 钉引导衔接。"
                "「分镜生成」模式只用每张分段卡片里的参考图（<Picture 1>），所以「参考图」端口可以不接。"),
            inputs=[
                io.Model.Input("model", display_name="模型"),
                io.Clip.Input("clip", display_name="CLIP"),
                io.Vae.Input("vae", display_name="视觉VAE"),
                io.Vae.Input("audio_vae", display_name="音频VAE"),
                io.Audio.Input("audio", display_name="源音频（可选）", optional=True,
                               tooltip="可以从别的节点接 AUDIO 进来；不接就用下面的「音频文件」。"
                                       "两者都走「开始时间 / 音频时长」切片"),
                io.Combo.Input("audio_file", options=list_input_audios() or ["none"],
                               default="none", display_name="音频文件",
                               upload=io.UploadType.audio,
                               tooltip="input 目录里的音频文件。选好后在节点下方的波形窗里可以试听、拖选区间"),
                io.Float.Input("start_time", default=0.0, min=0.0, max=36000.0, step=0.01,
                               display_name="开始时间（秒）",
                               tooltip="从音频的第几秒开始取"),
                io.Float.Input("duration", default=0.0, min=0.0, max=36000.0, step=0.01,
                               display_name="音频时长（秒）",
                               tooltip="取多长；0 = 从开始时间一直到结尾。成片总长度由它决定"),
                io.String.Input("duration_display", default="", socketless=True,
                                display_name="实际时长",
                                tooltip="只读：按开始时间/时长切出来的实际长度（帧数 + 秒）"),
                # min=0 → ref_image_0 也只是「可选」输入：分镜生成完全用卡片里的参考图，
                # 不接端口图不该在排队校验阶段就被「Required input is missing」拦下来。
                io.Autogrow.Input("ref_images", optional=True,
                                  template=io.Autogrow.TemplatePrefix(
                                      io.Image.Input("ref_image", tooltip="参考图（<Picture N>）：人物、场景、道具都放这里；"
                                                                          "分镜生成模式下每段用卡片里的参考图，这里可以不接"),
                                      prefix="ref_image_", min=0, max=REF_IMAGE_MAX)),
                io.String.Input("prompt", multiline=True, default=DEFAULT_PROMPT, display_name="共用提示词",
                                tooltip="所有段默认使用这份 H3 六段式提示词（默认已填好「照音轨唱歌/演讲」的通用版）；"
                                        "分段面板里单独填写的段会覆盖它"),
                io.String.Input("segment_settings", display_name="分段设置", multiline=False,
                                socketless=True, default="",
                                tooltip="分段列表 JSON（由节点上的「🎬 分段」面板写入）："
                                        "每段的时长、提示词、参考图。随工作流保存"),
                io.String.Input("story_name", default=DEFAULT_OUT_PREFIX, display_name="分段输出",
                                tooltip="文件名前缀，格式「文件夹/视频名称」，例如 视频/数字人 → "
                                        "落盘到 output/视频/ 下，文件名以 数字人 开头。（在「💾 生成视频管理」面板里修改）"),
                io.String.Input("manager_settings", display_name="节点配置", multiline=True,
                                socketless=True, default="",
                                tooltip="本节点完整配置 JSON（由 🎨 生成参数设置 / "
                                        "🎭 采样解码设置 写入），随工作流保存"),
            ],
            outputs=[
                io.Video.Output("videos", display_name="成片", is_output_list=True,
                                tooltip="落盘的每一段（VIDEO 指向文件，不占内存）；"
                                        "多段时接「XB-BOX - 🎬 视频批量拼接」勾选拼接保存"),
            ],
            is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, manager_settings="", seed=0, **kwargs):
        """配置变了就必须重跑；种子随机时每轮都算新输入。"""
        try:
            data = {}
            for k, v in kwargs.items():
                if isinstance(v, dict):
                    v = {kk: ("<img>" if hasattr(vv, "shape") else vv) for kk, vv in v.items()}
                elif hasattr(v, "shape"):
                    v = "<tensor>"
                data[k] = v
            return json.dumps([data, str(manager_settings)], sort_keys=True,
                              ensure_ascii=False, default=str)
        except Exception:
            return "no-fingerprint"

    @classmethod
    def execute(cls, model, clip, vae, audio_vae, prompt="", segment_settings="",
                story_name=DEFAULT_OUT_PREFIX, manager_settings="",
                audio=None, audio_file="none", start_time=0.0, duration=0.0,
                duration_display="", ref_images=None) -> io.NodeOutput:
        cfg = _parse_dh_settings(manager_settings)
        gp, sd = cfg["gen_params"], cfg["sample_decode"]
        save_segments = bool(cfg["save"]["segments"])

        imgs = _autogrow_list(ref_images)
        # 参考图检查放到分段计划之后：分镜生成允许「只用卡片里的参考图、不接端口图」

        # ── 音频：优先用接进来的 AUDIO，否则读「音频文件」，再按开始时间/时长切片 ──
        if audio is None:
            audio = load_audio_any(audio_file)
        audio = slice_audio_time(audio, start_time, duration)

        base_prompt = (prompt or "").strip() or DEFAULT_PROMPT
        wf = audio.get("waveform")
        sr = int(audio.get("sample_rate") or 0)
        if wf is None or sr <= 0:
            raise ValueError("源音频没有波形数据（可能接错了端口）。")
        seconds = float(wf.shape[-1]) / float(sr)
        frames = max(5, int(round(seconds * VIDEO_FPS)))
        total = align_frame_count(frames)

        # 画布以「第一张可用图」为准：端口图优先，没有就取第一张卡片参考图
        _first_card_img = None
        for _sp in (_parse_segment_settings(segment_settings) or []):
            if str(_sp.get("first") or "").strip():
                _first_card_img = _load_frame_image(_sp["first"])
                if _first_card_img is not None:
                    break
        _canvas_ref = imgs[0] if imgs else _first_card_img
        if _canvas_ref is None:
            raise ValueError("必须至少给 1 张参考图：接「参考图」输入端口，"
                             "或在分镜卡片里加载参考图（画布尺寸也要靠它算）。")
        ih, iw = int(_canvas_ref.shape[1]), int(_canvas_ref.shape[2])
        width, height = _canvas_for(iw, ih, gp["megapixels"])

        # 「分段时长」→ 一采窗口帧数；「重叠帧数」同时用于窗口之间与段与段之间
        win_frames = _snap_seg_frames(gp["segment_seconds"])
        overlap = _snap_overlap(gp["overlap_frames"])
        cut_mode = gp["mode"] == MODE_CUT
        # 分镜生成：段与段独立采样（不传尾部 latent），接缝处只保留最小重叠后丢掉
        seam_overlap = 5 if cut_mode else overlap

        # ── 分段计划 ──────────────────────────────────────────────────────────
        # 一镜到底：整片一次采样（窗口负责把每次模型调用压在一窗之内），
        #           分不分批只看显存预算（_long_take_cap_frames）。
        # 分镜生成：面板卡片逐段独立采样；一镜到底忽略分段卡片。
        long_cap = 0
        chunk = 0
        specs = _parse_segment_settings(segment_settings) if cut_mode else None
        if specs is None:
            # 一镜到底两种采样方式（都保留尾部 latent 跨批衔接，只是「批」的粒度不同）：
            #  · 整片一次混合：批 = 显存允许的整片 → 窗口共享一条去噪轨迹、重叠区斜坡混合
            #                （整片一致性好，接缝是"算出来"的）
            #  · 逐段因果衔接：批 = 一个窗口（分段时长）→ 每段独立采样，段首钉上一段真实尾部
            #                （动作最连续，代价是段间一致性全靠条件引导）
            long_cap = _long_take_cap_frames(width, height, model=model)
            if gp["cross_seg"] == CROSS_SEQ:
                chunk = max(SEG_FRAMES_MIN, min(int(win_frames), int(long_cap)))
                if chunk < int(win_frames):
                    _log.key(f"[JZL-{TAG}] ⚠️ 显存预算只够单批 {chunk} 帧（设定 {win_frames} 帧）→ "
                             f"已自动缩小每批；想恢复请降画布或换更小的模型")
            else:
                chunk = int(long_cap)
            plan = _plan_batches(total, chunk, seam_overlap)
            plan = [(p, g, h, o, base_prompt, gp["anchor_ref"], "", "") for (p, g, h, o) in plan]
        else:
            if gp["auto_cut"]:
                # 自动分段：静音检测给出切点，卡片只提供提示词/参考图（时长按切点重排）
                _lo = max(SEG_CARD_MIN_SECONDS, min(gp["auto_cut_min"], gp["auto_cut_max"]))
                _hi = min(SEG_CARD_MAX_SECONDS, max(gp["auto_cut_min"], gp["auto_cut_max"]))
                cuts = plan_auto_cuts(wf, sr, total, _lo, _hi, overlap=seam_overlap)
                auto_specs = []
                for _i in range(len(cuts) - 1):
                    _src = specs[_i] if _i < len(specs) else {}
                    auto_specs.append({
                        "frames": int(cuts[_i + 1] - cuts[_i]),
                        "prompt": str(_src.get("prompt") or ""),
                        "ref": int(_src.get("ref") or gp["anchor_ref"]),
                        "first": str(_src.get("first") or ""),
                        "last": str(_src.get("last") or ""),
                    })
                _log.key(f"[JZL-{TAG}] 自动分段（静音切点）：{len(auto_specs)} 段"
                         f"｜时长范围 {_lo:.1f}~{_hi:.1f}s"
                         f"｜切点帧 {cuts}")
                plan = _normalize_segments(auto_specs, total, seam_overlap,
                                           default_prompt=base_prompt,
                                           default_ref=gp["anchor_ref"])
            else:
                plan = _normalize_segments(specs, total, seam_overlap,
                                           default_prompt=base_prompt,
                                           default_ref=gp["anchor_ref"])
        base_seed = int(_resolve_seed(sd["seed_mode"], int(sd["seed"] or 0), 0))
        _log.key(f"[JZL-{TAG}] ─────────────────────────────────────────────")
        _log.key(f"[JZL-{TAG}] 音频 {seconds:.2f} 秒 → {frames} 帧（对齐 {total} 帧 = "
                 f"{total / float(VIDEO_FPS):.2f} 秒）")
        _log.key(f"[JZL-{TAG}] 画布 {width}×{height}｜锚定图 {iw}×{ih}｜{gp['megapixels']} MP")
        _log.key(f"[JZL-{TAG}] 参考：图 {len(imgs)} 张（分镜生成按卡片图计）")
        _log.key(f"[JZL-{TAG}] 分段：{len(plan)} 段"
                 + ("" if len(plan) == 1 else f"（段间重叠 {seam_overlap} 帧）")
                 + f"｜来源={'分段面板' if specs is not None else '按音频长度自动切'}"
                 + ("" if specs is not None
                    else f"｜{gp['cross_seg']}：每批 ≤{chunk} 帧，批内按 {win_frames} 帧窗口，"
                         f"跨批钉上一批真实尾部 latent"))
        _seg_txt = ("每段时长=卡片设置（面板「每段时长」不参与）"
                    if cut_mode else
                    f"分段时长 {win_frames / float(VIDEO_FPS):.2f}s（{win_frames} 帧）")
        _log.key(f"[JZL-{TAG}] 配置：{gp['mode']}｜{sd['sampler']} {sd['steps']} 步｜"
                 f"CFG {sd['cfg']}｜{_seg_txt}"
                 f"｜重叠 {overlap} 帧｜锚定={gp['anchor']}｜"
                 f"段间={gp['cross_seg']}｜"
                 f"音频引导={'开' if gp['audio_guide'] else '关'}｜"
                 f"二采={'开' if sd['second']['enabled'] else '关'}｜"
                 f"解码清理={sd['decode_cleanup']}｜种子 {base_seed}（{sd['seed_mode']}）")

        # ── 音频锁死：整片编码一次 → 每段按 token 索引精确切片 ────────────────
        target_t = _win.audio_tokens(total)
        _t = time.time()
        audio_z_full = _encode_audio_locked(audio_vae, audio, target_t, tag=TAG)
        _log.key(f"[JZL-{TAG}] 音频编码完成：{target_t} 步 latent｜{_fmt_secs(time.time() - _t)}")

        def _encode_refs_at(cw, ch, length, imgs_override=None, prompt=None):
            """参考块只在给定画布上编码一次（VAE），窗口条件复用这些块。

            imgs_override 不为 None 时用这批图作为 <Picture N>（分镜生成：每段用自己的卡片图）；
            prompt 为该段的提示词（参考物编号/呈现顺序由它决定，缺省用共用提示词）。
            """
            holder = []
            _encode_ref_to_video(
                clip, vae, audio_vae, (prompt or base_prompt), cw, ch, int(length),
                ref_images=(imgs if imgs_override is None else imgs_override),
                ref_videos=[], ref_video_audios=[], ref_audios=[],
                defer=holder)
            return holder[0]["ref_items"], holder[0]["ref_blocks"]

        # 分镜生成且没接端口图时，参考块完全由每段的卡片图决定 → 不做这次全局编码
        _t = time.time()
        if imgs or not cut_mode:
            ref_items, ref_blocks = _encode_refs_at(width, height, plan[0][1])
        else:
            ref_items, ref_blocks = [], []
        n_img_blk = len([b for b in ref_blocks if b.get("kind") == "image"])
        n_vid_blk = len([b for b in ref_blocks if b.get("kind") in ("video", "video_audio")])
        n_aud_blk = len([b for b in ref_blocks if b.get("kind") == "audio"])
        _log.key(f"[JZL-{TAG}] 参考块编码完成：图 {n_img_blk}｜视频 {n_vid_blk}｜音频 {n_aud_blk}"
                 f"｜{_fmt_secs(time.time() - _t)}"
                 + ("｜分镜生成：每段用各自卡片的参考图" if cut_mode else ""))

        anchor_cache = {}

        def _anchor_of(idx, cw, ch):
            if not imgs:
                return None
            idx = max(1, min(len(imgs), int(idx or 1)))
            key = (idx, int(cw), int(ch))
            if key not in anchor_cache:
                anchor_cache[key] = vae.encode(_resize(imgs[idx - 1][:1], cw, ch, "disabled"))
            return anchor_cache[key]

        ref_cache = {}

        def _refs_for_seg(seg_img, cw, ch, length, prompt=None):
            """分镜生成：每段用自己的卡片参考图当 <Picture 1>（不再用节点端口的图）。

            没有卡片图（或一镜到底）时回退到节点端口图片，保证老工作流仍能跑。
            """
            if specs is None:
                return _encode_refs_at(cw, ch, length), "端口图"
            key = ("seg", str(seg_img or ""), int(cw), int(ch))
            if key in ref_cache:
                return ref_cache[key]
            img = _load_frame_image(seg_img) if seg_img else None
            if img is None:
                got = (_encode_refs_at(cw, ch, length, prompt=prompt), "端口图（卡片无图）")
            else:
                got = (_encode_refs_at(cw, ch, length, imgs_override=[img], prompt=prompt),
                       f"卡片图 {os.path.basename(str(seg_img))}")
            ref_cache[key] = got
            return got

        frame_cache = {}

        def _frame_lat_of(path, cw, ch):
            """首帧/尾帧图 → 该画布上的单帧 latent（同图同画布只编码一次）。"""
            if not path:
                return None
            key = (str(path), int(cw), int(ch))
            if key not in frame_cache:
                img = _load_frame_image(path)
                frame_cache[key] = (None if img is None
                                    else vae.encode(_resize(img[:1], cw, ch, "disabled")))
            return frame_cache[key]

        def _build_conds(seg_prompt, seg_ref, anchor_allowed, tail, audio_z, gen_len,
                         cw, ch, ri, rb, tag_b, first_lat=None, last_lat=None):
            """给一个采样阶段（一采 / 二采）构建整套窗口条件。"""
            # 分镜生成：一段 = 一张卡片，「每段时长」完全不参与 —— 窗口长度就是该段自身长度
            # （只有超过模型单次调用上限时才被迫拆窗，那是物理限制，不是按设置二次切割）。
            win_len = int(win_frames)
            if specs is not None:
                win_len = int(gen_len)
                if win_len > BATCH_FRAMES_MAX:
                    win_len = _snap_seg_frames(BATCH_FRAMES_MAX)
            windows_ = _win.plan_windows(int(gen_len), win_len, overlap)
            # 分镜生成：卡片上有首帧/尾帧图时以它们为准，不再钉参考图
            #（「锚定图」在分镜模式下已废弃，参考图只提供身份，不再强推姿势）
            use_frames = (first_lat is not None) or (last_lat is not None)
            anchor_lat = None if (not anchor_allowed or use_frames) else _anchor_of(seg_ref, cw, ch)
            _t2 = time.time()
            conds_ = []
            for i, w in enumerate(windows_):
                # 参考图只钉「整片（或该批）的第 0 帧」：每窗口都钉 = 每 N 帧把姿势拽回参考图。
                # 窗口 i>0 / 非首批的衔接一律靠上一段尾部 latent（真实前文），不钉图。
                keep_img = (gp["anchor"] != ANCHOR_NONE and i == 0 and tail is None)
                a_slice = None
                if gp["audio_guide"]:
                    a0 = int(w.audio_start)
                    a_slice = audio_z[..., a0:a0 + int(w.audio_len)].contiguous()
                # 首帧图只钉本段第 0 帧（窗口内坐标恒为 0）；有首帧图时不再用上一段尾部
                win_first = first_lat if (first_lat is not None and i == 0) else None
                win_tail = None if win_first is not None else (tail if i == 0 else None)
                # 尾帧图只钉在「含本段最后一帧」的那个窗口上（换算成窗口内索引）
                win_last = None
                last_idx = 0
                if last_lat is not None:
                    local = int(gen_len) - 1 - int(w.frame_start)
                    if 0 <= local < int(w.frames):
                        win_last, last_idx = last_lat, local
                conds_.append(_build_window_cond(
                    clip, seg_prompt, ri, rb, w, anchor_lat, keep_img, a_slice,
                    tail_latent=win_tail, last_latent=win_last, last_index=last_idx))
            _log.key(f"[JZL-{tag_b}] 条件编码完成：{len(windows_)} 个窗口｜"
                     f"{_fmt_secs(time.time() - _t2)}"
                     + ("｜首帧图" if first_lat is not None else "")
                     + ("｜尾帧图" if last_lat is not None else ""))
            return windows_, conds_

        from comfy_extras.nodes_lt import LTXVConcatAVLatent

        out_dir, story = _out_dir_prefix(story_name, fallback="数字人")
        # 💾「保存分段视频」：每段采样结果额外复制一份到 <保存目录>/<视频名称>_分段/
        seg_dir = os.path.join(out_dir, f"{story}_分段") if save_segments else None
        seg_counter0 = _next_counter(seg_dir, f"{story}_分段") if seg_dir else 1
        out_files = []
        counter0 = _next_counter(out_dir, f"{story}_成片")
        prev_samples = None
        done_frames = 0

        for bi, (pos, gen_len, head, out_len, seg_prompt, seg_ref,
                 seg_first, seg_last) in enumerate(plan):
            tag_b = TAG if len(plan) == 1 else f"{TAG}·段{bi + 1}"
            if out_len <= 0:
                continue
            # 首帧图 / 尾帧图 → 该画布上的单帧 latent（分镜模式的面板卡片提供）
            first_lat = _frame_lat_of(seg_first, width, height)
            last_lat = _frame_lat_of(seg_last, width, height)
            # 分镜生成：本段参考块（<Picture 1>）= 本段的卡片参考图
            seg_ref_items, seg_ref_blocks = ref_items, ref_blocks
            ref_src = "端口图"
            if specs is not None:
                (seg_ref_items, seg_ref_blocks), ref_src = _refs_for_seg(
                    seg_first, width, height, gen_len, prompt=seg_prompt)
            if specs is not None:
                if seg_first and first_lat is None:
                    _log.key(f"[JZL-{tag_b}] ⚠️ 首帧图不可用（{seg_first}）→ 本段忽略首帧图")
                if seg_last and last_lat is None:
                    _log.key(f"[JZL-{tag_b}] ⚠️ 尾帧图不可用（{seg_last}）→ 本段忽略尾帧图")
                if not seg_first and not seg_last:
                    _log.key(f"[JZL-{tag_b}] ⚠️ 本段没有首帧图/尾帧图（建议至少给一个）")
            if len(plan) > 1:
                _log.key(f"[JZL-{TAG}] ── 段 {bi + 1}/{len(plan)}：源帧 "
                         f"{pos - head}..{pos - head + gen_len}｜生成 {gen_len} 帧 → 输出 {out_len} 帧"
                         + (f"（丢开头 {head} 帧重叠）" if head else "")
                         + f"｜参考={ref_src}"
                         + ("｜首帧图" if first_lat is not None else "")
                         + ("｜尾帧图" if last_lat is not None else ""))

            latent, _fc = _empty_av_latent(width, height, int(gen_len))
            # 本段的音频 = 整片音频里 [pos-head, pos-head+gen_len) 那一段
            audio_z = _batch_audio_latent(audio_z_full, int(gen_len), int(pos) - int(head))
            if len(plan) > 1:
                _a0 = int(round((int(pos) - int(head)) * _win.AUDIO_PER_FRAME))
                _log.key(
                    f"[JZL-{tag_b}] 音画对齐：音频 token {_a0}..{_a0 + int(audio_z.shape[-1])}"
                    f"（源帧 {pos - head}..{pos - head + gen_len}）"
                    f"｜落盘 {pos / float(VIDEO_FPS):.3f}s..{(pos + out_len) / float(VIDEO_FPS):.3f}s"
                    f"（{out_len} 帧）")
            audio_part = {"samples": audio_z, "noise_mask": torch.zeros_like(audio_z)}
            latent = LTXVConcatAVLatent.execute(latent, audio_part).args[0]
            _log.info(f"[JZL-{tag_b}] 音频锁死：noise_mask=0（模型只去噪视频，音频每步原样保留）")

            # 分镜生成：段与段之间不做 latent 引导（接缝硬切）
            tail = None
            if (not cut_mode) and prev_samples is not None:
                tail = _tail_guide(prev_samples, seam_overlap)
            windows, conds = _build_conds(
                seg_prompt, seg_ref, gp["anchor"] != ANCHOR_NONE, tail, audio_z,
                gen_len, width, height, seg_ref_items, seg_ref_blocks, tag_b,
                first_lat=first_lat, last_lat=last_lat)
            _log.key(f"[JZL-{tag_b}] {_win.describe(windows, int(gen_len))}")

            ws = _win.WindowSet(windows, conds, int(gen_len))
            conditioning = _win.windowed_conditioning(ws)
            _log.key(f"[JZL-{tag_b}] 开始采样…（整段一次采样，{len(windows)} 个窗口重叠混合）")
            _t = time.time()
            seg_seed = int(_resolve_seed(sd["seed_mode"], base_seed, bi))
            if sd["sigmas_mode"] == "custom":
                vals = _sigmas_from_text(sd["custom_sigmas"])
                samples = _win.sample_windowed(
                    model, conditioning, latent, seg_seed,
                    sampler_name=sd["sampler"], cfg=float(sd["cfg"]),
                    sigmas=torch.FloatTensor(vals), disable_pbar=False, tag=tag_b)
                steps_used = max(1, len(vals) - 1)
            else:
                samples = _win.sample_windowed(
                    model, conditioning, latent, seg_seed,
                    steps=int(sd["steps"]), cfg=float(sd["cfg"]),
                    sampler_name=sd["sampler"], scheduler=sd["scheduler"],
                    denoise=float(sd["denoise"]), sigmas=None, disable_pbar=False, tag=tag_b)
                steps_used = int(sd["steps"])
            _log.key(f"[JZL-{tag_b}] ✅ 采样完成：{_fmt_secs(time.time() - _t)}"
                     f"（{steps_used} 步 × {len(windows)} 窗口）")

            # ── 二采：放大 latent 后按同一套窗口再跑一次 ────────────────────
            if sd["second"]["enabled"]:
                sec_cfg = sd["second"]
                if gp["second_mode"] == "目标分辨率":
                    sec_w, sec_h = int(gp["second_width"]), int(gp["second_height"])
                else:
                    s = math.sqrt(float(gp["upscale_scale"]))
                    sec_w = max(32, int(round(width * s / 32.0)) * 32)
                    sec_h = max(32, int(round(height * s / 32.0)) * 32)
                _log.key(f"[JZL-{tag_b}] 二采：放大到 {sec_w}×{sec_h} 后按同一套窗口再跑一次")
                try:
                    if specs is not None:
                        (ri2, rb2), _src2 = _refs_for_seg(
                            seg_first, sec_w, sec_h, gen_len, prompt=seg_prompt)
                    else:
                        ri2, rb2 = _encode_refs_at(sec_w, sec_h, gen_len)
                    win2, conds2 = _build_conds(
                        seg_prompt, seg_ref, gp["anchor"] != ANCHOR_NONE, None,
                        _batch_audio_latent(audio_z_full, int(gen_len), int(pos) - int(head)),
                        gen_len, sec_w, sec_h, ri2, rb2, f"{tag_b}·二采",
                        first_lat=_frame_lat_of(seg_first, sec_w, sec_h),
                        last_lat=_frame_lat_of(seg_last, sec_w, sec_h))
                    samples = _second_pass_windowed(
                        model, samples, conds2, win2, int(gen_len), sec_w, sec_h,
                        gp, sec_cfg, sd, seg_seed, tag=tag_b)
                    width, height = sec_w, sec_h
                    _log.key(f"[JZL-{tag_b}] ✅ 二采完成")
                except Exception as _se:
                    _log.key(f"[JZL-{tag_b}] ⚠️ 二采失败，退回一采结果"
                             f"（{type(_se).__name__}: {_se}）")
            prev_samples = samples

            # 解码前卸载采样模型：采样已结束，模型没理由继续占显存
            sample_decode = {"decode_cleanup": sd["decode_cleanup"]}
            if sample_decode["decode_cleanup"] == "卸载显存模型":
                _cleanup_vram("卸载显存模型", tag=tag_b, label="解码前卸载显存模型")

            chunks = _win.plan_decode_chunks(int(gen_len), BATCH_FRAMES_MAX)
            _log.key(f"[JZL-{tag_b}] 开始解码…（{len(chunks)} 块｜"
                     f"清理={sample_decode['decode_cleanup']}）")
            for ci, ch in enumerate(chunks):
                _t = time.time()
                start = int(ch["frame_start"])          # 本块在「生成本段」坐标系里的起点
                keep = int(ch["keep_frames"])
                # 本段开头 head 帧是上一段的尾部（被 keyframe 钉住、用来续接动作），解码后要丢掉；
                # 丢掉之后剩下的才是本段真正贡献的画面。
                skip = max(0, int(head) - start)
                avail = keep - skip
                if avail <= 0:
                    continue
                out_at = max(0, start - int(head))       # 本块在「输出」坐标系里的起点
                n = min(avail, out_len - out_at)
                if n <= 0:
                    continue
                image = _decode_one_chunk(vae, audio_vae, samples, ch,
                                          sample_decode=sample_decode, tag=tag_b)[skip:skip + n]
                src_start = pos + out_at
                audio_out = _slice_audio(audio, src_start, n)
                label = "成片" if len(plan) * len(chunks) == 1 else f"成片块{len(out_files) + 1}"
                path = _save_segment_mp4(
                    image, audio_out, out_dir, len(out_files) + 1,
                    story_name=story, counter=counter0 + len(out_files), label=label)
                out_files.append(path)
                done_frames += n
                _log.key(f"[JZL-{tag_b}] 块 {ci + 1}/{len(chunks)} 已落盘：{path}"
                         f"（源帧 {src_start}..{src_start + n}，{n} 帧｜"
                         f"{_fmt_secs(time.time() - _t)}）")
                # 💾「保存分段视频」：同一份文件再放一份到 分段/ 子目录（纯复制，不二次编码）
                if seg_dir:
                    try:
                        os.makedirs(seg_dir, exist_ok=True)
                        seg_tail = "" if len(chunks) == 1 else f"块{ci + 1}"
                        dst = os.path.join(
                            seg_dir,
                            f"{story}_分段{bi + 1}{seg_tail}_"
                            f"{seg_counter0 + len(out_files) - 1:05d}.mp4")
                        shutil.copy2(path, dst)
                        _log.key(f"[JZL-{tag_b}] 分段副本已存：{dst}")
                    except Exception as _ce:
                        _log.key(f"[JZL-{tag_b}] ⚠️ 分段副本保存失败"
                                 f"（{type(_ce).__name__}: {_ce}）")

        _log.key(f"[JZL-{TAG}] ─────────────────────────────────────────────")
        _log.key(f"[JZL-{TAG}] 成片 {done_frames} 帧 = {done_frames / float(VIDEO_FPS):.2f} 秒"
                 f"（{len(plan)} 段）")
        if len(out_files) > 1:
            _log.key(f"[JZL-{TAG}] 已分 {len(out_files)} 块落盘：接「XB-BOX - 🎬 视频批量拼接」"
                     f"勾选「拼接保存」即可无损拼成一整条")
        if seg_dir:
            _log.key(f"[JZL-{TAG}] 分段视频：{len(out_files)} 个副本 → {seg_dir}")

        videos = []
        try:
            from comfy_api.input_impl import VideoFromFile
            videos = [VideoFromFile(p) for p in out_files]
        except Exception as exc:
            _log.key(f"[JZL-{TAG}] ⚠️ 无法把落盘文件包成 VIDEO 输出：{exc}")
        return io.NodeOutput(videos, ui={"jzl_dh_seg_seed": [str(int(base_seed))]})

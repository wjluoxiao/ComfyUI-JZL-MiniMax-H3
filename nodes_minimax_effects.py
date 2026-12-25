"""JZL MiniMax H3 — 特效/运镜触发节点（embedding 注入器）。

背景（已对照 ComfyUI 源码核对，v0.50.0）：
  · MiniMax-H3 的文本编码器是 Qwen3-VL-32B（特征维度 5120，embedding_key="qwen3vl_32b"）。
    见 comfy/text_encoders/minimax.py：embedding_size=5120, embedding_key="qwen3vl_32b"。
  · 官方特效 .safetensors 内部键就是 ``qwen3vl_32b``，形状 [N, 5120]；放到
    ``ComfyUI/models/embeddings/`` 下（子目录也可以，ComfyUI 会递归扫描），
    在提示词里写 ``embedding:文件名(不带后缀)`` 即可原位注入。

ComfyUI 解析 embedding 的规则（也是最容易踩的坑，来自 comfy/sd1_clip.py）：
  1) ``embedding:`` 前面必须是空白（空格/换行）或位于字符串最开头，否则不被识别；
  2) 名字以空白结束：只自动剥离尾部**逗号**，**不剥离句号**。
     → 写 ``embedding:minimaxh3_art_is_explosion.``（名字后紧跟句号）会去找不存在的
       ``minimaxh3_art_is_explosion.`` → 静默失效（不会报错，只会打一条 warning）。
     → 正确写法：名字后接空格或逗号，例如 ``embedding:minimaxh3_art_is_explosion, ``。
  3) 本节点不改变提示词语义，只负责把 ``embedding:xxx`` 以“正确格式”插进去，并在
     执行时校验引用——弥补官方**没有** "Loaded embedding" 成功日志的缺口。

备注名（中文别名）可自定义，持久化到 ComfyUI user 目录的 jzl_minimax_effects.json。
自动识别：递归扫描 embeddings 目录，按 safetensors 头部是否含 ``qwen3vl_32b`` 键判定
是否属于 MiniMax-H3 特效；用户自己丢进目录的特效会自动出现在面板里。
"""

import json
import os
import re
import struct

# ── 官方 10 个特效：文件名（去掉 .safetensors）→ 默认中文备注 ──────────────
OFFICIAL_EFFECTS = {
    "minimaxh3_art_is_explosion": "爆炸艺术（火光 / 冲击波 / 爆破氛围）",
    "minimaxh3_blooming_flowers": "鲜花盛开（绽放动态效果）",
    "minimaxh3_bullet_time": "子弹时间（电影级慢动作环绕运镜）",
    "minimaxh3_dark_magic": "暗黑魔法（黑雾 / 紫暗能量光效）",
    "minimaxh3_fire_breath": "喷火 / 火焰吐息",
    "minimaxh3_four_seasons": "四季更替（同一场景春夏秋冬延时）",
    "minimaxh3_kiss_camera": "亲吻镜头（聚焦双人的浪漫环绕特写）",
    "minimaxh3_spiral_ascent": "螺旋上升（镜头围绕主体盘旋拉升）",
    "minimaxh3_storm_magic": "风暴魔法（雷电 / 狂风 / 乌云能量汇聚）",
    "minimaxh3_truman_show": "楚门的世界（戏剧化构图与监视感推拉）",
}

# ── 官方 10 个特效的完整示例提示词（每段只挂一个特效，便于直观验证能力） ──
# 触发器都放在对应动作/镜头描述句中；名字后用逗号，避免 ComfyUI 把句号当作名字的一部分。
OFFICIAL_EXAMPLES = {
    "minimaxh3_art_is_explosion": (
        "Hollywood blockbuster wide shot of a towering abandoned concrete sculpture in a vast "
        "desert, embedding:minimaxh3_art_is_explosion, the entire structure erupts into a massive "
        "stylized burst. Brilliant orange and white-hot fireballs expand symmetrically like a "
        "blooming flower while charcoal-black volumetric smoke, glowing embers and shattered "
        "debris hang in dramatic slow motion. A visible shockwave ripples through the dust as the "
        "camera performs a controlled high-speed pull-back. Warm amber-and-charcoal cinematic "
        "color grade, golden rim light cutting through the smoke, monumental apocalyptic "
        "atmosphere, anamorphic lens flares, photorealistic VFX, 8k."
    ),
    "minimaxh3_blooming_flowers": (
        "Hollywood fantasy macro shot of a barren dark branch in a quiet courtyard suddenly "
        "bursting into life, embedding:minimaxh3_blooming_flowers, hundreds of pink cherry "
        "blossoms and white peonies rapidly unfold in a sweeping time-lapse wave. Petals swell, "
        "open and rise toward the camera as the lens glides gently forward through the bloom. "
        "Soft warm spring sunlight, floating golden pollen, luminous emerald foliage and a "
        "dreamlike pastel color grade create an enchanted romantic atmosphere. Shallow depth of "
        "field, elegant anamorphic bokeh, photorealistic botanical VFX, 8k."
    ),
    "minimaxh3_bullet_time": (
        "Hollywood action blockbuster shot of a martial artist leaping across a rain-soaked neon "
        "alleyway as time suddenly freezes, embedding:minimaxh3_bullet_time, thousands of "
        "crystal-clear raindrops and shattered glass shards hang motionless in the air. The camera "
        "accelerates into a fast 360-degree bullet-time orbit around the frozen subject, then "
        "pushes toward his face with razor-sharp focus. Electric cyan-and-magenta neon color grade, "
        "wet reflective streets, dense rain haze and a tense futuristic atmosphere. Anamorphic "
        "lens, high-detail action VFX, photorealistic 8k."
    ),
    "minimaxh3_dark_magic": (
        "Hollywood dark-fantasy wide shot of a hooded figure standing on a mossy stone altar in "
        "an ancient ruined cathedral, embedding:minimaxh3_dark_magic, the figure raises both hands "
        "as obsidian-black smoke coils upward and erupts into eerie violet lightning. Floating dark "
        "runes ignite around the camera as the lens slowly cranes upward and pushes toward the "
        "figure. Desaturated blue-black color grade with vivid ultraviolet accents, heavy fog, "
        "deep shadows and a suffocating forbidden-ritual atmosphere. Low-key cinematic lighting, "
        "anamorphic flare, ultra-detailed blockbuster VFX."
    ),
    "minimaxh3_fire_breath": (
        "Hollywood fantasy blockbuster low-angle shot of a colossal armored dragon perched on a "
        "jagged volcanic cliff at twilight, embedding:minimaxh3_fire_breath, the dragon draws a "
        "deep breath and unleashes a roaring jet of blinding yellow-white and deep-orange flames "
        "across the frame. The camera jolts backward as sparks, ash and heat-distortion waves rush "
        "toward it, illuminating the rocky terrain and scorching the clouds. Molten amber-and-black "
        "color grade, fierce flickering practical light, smoky apocalyptic atmosphere, anamorphic "
        "lens flares, photorealistic 8k VFX."
    ),
    "minimaxh3_four_seasons": (
        "Hollywood prestige-drama locked-off wide shot of an ancient oak tree beside a wooden cabin "
        "in a quiet meadow, embedding:minimaxh3_four_seasons, a seamless hyper-smooth time-lapse "
        "cycles through one complete year. Spring brings tender green buds and soft rain, summer "
        "turns the canopy lush and sunlit, autumn ignites the leaves in fiery amber and sends them "
        "drifting to the ground, and winter blankets the branches in heavy snow. The camera stays "
        "fixed while natural light, atmosphere and color grade transform from fresh pastel greens "
        "to golden warmth, deep rust reds and crystalline blue-white. Epic poetic atmosphere, "
        "cinematic 8k photography."
    ),
    "minimaxh3_kiss_camera": (
        "Hollywood romantic-drama close-up of a young couple under warm string lights on a quiet "
        "city rooftop at golden hour, embedding:minimaxh3_kiss_camera, they slowly lean toward each "
        "other as the camera glides into a gentle circular orbit and finishes with an intimate "
        "push-in. Soft wind lifts their hair, warm bokeh city lights bloom behind them and delicate "
        "lens flare crosses the frame. Rich amber-and-teal cinematic color grade, shallow depth of "
        "field, elegant romantic atmosphere, anamorphic film texture, emotionally resonant 8k."
    ),
    "minimaxh3_spiral_ascent": (
        "Hollywood epic aerial shot beginning tightly framed on a solitary traveler inside a misty "
        "bamboo forest clearing, embedding:minimaxh3_spiral_ascent, the camera smoothly accelerates "
        "into a sweeping corkscrew spiral, continuously rotating and rising above the treetops to "
        "reveal endless rolling mountains. Golden sunbeams pierce through the fog while the camera "
        "pulls higher and wider. Rich emerald-and-gold cinematic color grade, vast awe-inspiring "
        "atmosphere, sweeping orchestral scale, fluid continuous camera motion, photorealistic "
        "anamorphic 8k."
    ),
    "minimaxh3_storm_magic": (
        "Hollywood blockbuster wide shot of a lone mage on a stormy cliff above a churning ocean, "
        "embedding:minimaxh3_storm_magic, the mage summons the wrath of the skies as massive dark "
        "thunderclouds spiral into a towering vortex. Jagged cyan-blue lightning strikes around the "
        "figure while fierce winds whip the cloak and ocean spray through the frame. The camera "
        "performs a tense low-angle push-in, then cranes upward to reveal the storm's scale. "
        "Cold steel-blue-and-black color grade with electric cyan highlights, heavy rain haze and "
        "a catastrophic magical atmosphere, anamorphic flare, photorealistic VFX, 8k."
    ),
    "minimaxh3_truman_show": (
        "Hollywood surreal-drama shot of a cheerful man walking through a perfectly manicured "
        "suburban street surrounded by impossibly neat pastel houses and synchronized smiling "
        "neighbors, embedding:minimaxh3_truman_show, the camera begins in slightly uncanny "
        "symmetrical framing and slowly pulls back with a voyeuristic surveillance feel. Crisp "
        "artificial-looking blue sky, painted clouds, hidden stage lights and carefully timed extras "
        "make the world feel constructed. Saturated pastel color grade with nostalgic 1990s film "
        "tones, theatrical daylight, subtle wide-angle distortion and an eerie yet polished "
        "Hollywood atmosphere, cinematic 8k."
    ),
}

EMBEDDING_KEY = "qwen3vl_32b"   # MiniMax-H3 文本特征空间的键名
EMBEDDING_DIM = 5120           # 与 embedding_size 对应
_IDENTIFIER = "embedding:"
_VALID_EXT = (".safetensors", ".pt", ".bin")
# ComfyUI 只剥逗号，不剥这些尾部标点 → 会踏坑
_BAD_TAIL_PUNCT = ".;:!?)]}\"'"


# ── 备注名持久化（存 ComfyUI user 目录） ──────────────────────────────────
def _notes_file():
    try:
        import folder_paths
        base = folder_paths.get_user_directory()
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "jzl_minimax_effects.json")


def _read_notes():
    try:
        with open(_notes_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _write_notes(notes):
    try:
        path = _notes_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(notes, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def save_effect_note(name, note):
    """保存单个特效的备注名；note 为空则清除自定义备注。返回给前端的结果字典。"""
    name = str(name or "").strip()
    if not name:
        return {"ok": False, "error": "empty name"}
    notes = _read_notes()
    note = str(note or "").strip()
    if note:
        notes[name] = note
    else:
        notes.pop(name, None)
    ok = _write_notes(notes)
    return {"ok": ok, "notes": notes}


# ── 特效文件扫描 ─────────────────────────────────────────────────────────
def _embeddings_dirs():
    try:
        import folder_paths
        return [d for d in folder_paths.get_folder_paths("embeddings") if d]
    except Exception:
        return []


def _iter_embedding_files():
    """递归遍历所有 embeddings 目录，产出 (文件名, 绝对路径)。"""
    for root in _embeddings_dirs():
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root, followlinks=True):
            for fn in sorted(files):
                if os.path.splitext(fn)[1].lower() in _VALID_EXT:
                    yield fn, os.path.join(dirpath, fn)


def _read_safetensors_header(path):
    """只读 safetensors 的 JSON 头部（很快，不加载张量）。失败返回 None。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(8)
            if len(raw) < 8:
                return None
            n = struct.unpack("<Q", raw)[0]
            if n <= 0 or n > 64 * 1024 * 1024:
                return None
            return json.loads(fh.read(n))
    except Exception:
        return None


def _is_minimax_embedding(path):
    """判定文件是否为 MiniMax-H3 特效：safetensors 头部含 qwen3vl_32b 键。"""
    if not path.lower().endswith(".safetensors"):
        return False
    header = _read_safetensors_header(path)
    return bool(header) and EMBEDDING_KEY in header


def _all_embedding_stems():
    """embeddings 目录下所有文件名（去扩展名）——用于校验提示词里的引用是否存在。"""
    return {os.path.splitext(fn)[0] for fn, _path in _iter_embedding_files()}


def list_minimax_effects():
    """列出识别到的 MiniMax-H3 特效（官方 + 用户自定义），供前端面板展示。

    仅保留：头部验证为 MiniMax-H3 的 safetensors，或名字命中官方 10 个、
    或以 minimaxh3_ 开头的文件（后两条是给非 safetensors / 验证失败时留的余量）。
    """
    notes = _read_notes()
    seen = {}
    for fn, path in _iter_embedding_files():
        name = os.path.splitext(fn)[0]
        if name in seen:
            # 同名文件（不同子目录）：load_embed 递归搜索时取哪个不确定，这里标记出来
            seen[name]["duplicate"] = seen[name].get("duplicate") or path
            continue
        minimax = _is_minimax_embedding(path) or name in OFFICIAL_EFFECTS or name.startswith("minimaxh3_")
        if not minimax:
            continue
        try:
            size = os.path.getsize(path)
        except Exception:
            size = 0
        seen[name] = {
            "name": name,
            "official": name in OFFICIAL_EFFECTS,
            "default_note": OFFICIAL_EFFECTS.get(name, ""),
            "example": OFFICIAL_EXAMPLES.get(name, ""),
            "note": notes.get(name, ""),
            "path": path,
            "size": size,
            "minimax": bool(minimax),
            "duplicate": "",
        }
    effects = list(seen.values())
    effects.sort(key=lambda e: (0 if e["official"] else 1, e["name"]))
    return effects


# ── 提示词里的 embedding 引用解析（严格复刻 ComfyUI sd1_clip 的行为） ──────
def extract_embedding_refs(text):
    """按 ComfyUI 的规则抽出提示词里所有待加载的 embedding 名（原始 token）。

    复刻 comfy/sd1_clip.py：先按 ``(?<=\\s)embedding:`` 切分，再对每段取
    ``embedding:`` 之后、按空白切出的第一个词。这样能忠实反映“名字到空白为止、
    只剥离尾部逗号”的真实行为，从而提前发现句号坑。
    """
    text = text or ""
    parts = re.split(r"(?<=\s)" + re.escape(_IDENTIFIER), text)
    words = [parts[0]] + [_IDENTIFIER + p for p in parts[1:]]
    refs = []
    for word in words:
        if word.startswith(_IDENTIFIER):
            name = word[len(_IDENTIFIER):].strip("\n")
            tokens = name.split()
            if tokens:
                refs.append(tokens[0])
    return refs


def analyze_prompt_embeddings(text, known_names):
    """把提示词里的引用分成：有效 / 不存在 / 标点坑（句号等会被并入名字）。"""
    ok, unknown, trap = [], [], []
    seen = set()
    for raw in extract_embedding_refs(text):
        if raw in seen:
            continue
        seen.add(raw)
        if raw in known_names:
            ok.append(raw)
            continue
        # ComfyUI 会剥离尾部逗号，所以 "name," 等价于 "name"
        stripped_comma = raw.strip(",")
        if stripped_comma != raw and stripped_comma in known_names:
            ok.append(stripped_comma)
            continue
        # 尾部是句号/分号等不会被剥离的标点 → 名字被“污染”，会静默失效
        if raw and raw[-1] in _BAD_TAIL_PUNCT:
            base = raw.rstrip(_BAD_TAIL_PUNCT)
            if base in known_names:
                trap.append({"raw": raw, "suggestion": base})
                continue
        unknown.append(raw.strip(","))
    return {"ok": ok, "unknown": unknown, "period_trap": trap}


class JZL_MiniMaxH3EffectInjector:
    """MiniMax-H3 特效/运镜触发器：把 embedding:xxx 以正确格式写进提示词。

    纯文本节点，不做任何生成；输出 STRING 直接接文本编码 / 参考编码的 prompt 输入。
    面板按钮由 js/minimax_effects.js 提供：点击特效即可在光标处插入 embedding:xxx，
    并可修改每个特效的中文备注名（持久化保存）。
    """

    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "prompt_text": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "tooltip": (
                        "MiniMax-H3 提示词。点上方「🎆 添加特效」打开面板，选择特效即可在光标处插入 "
                        "embedding:文件名（自动处理空格/逗号，避免名字后紧跟句号导致的静默失效）。\n"
                        "• 支持自动识别 models/embeddings 下的官方 & 自定义特效文件；\n"
                        "• 每个特效的中文备注名可自定义（保存在 user 目录）；\n"
                        "• 注意：embedding: 前需有空格（或位于句首），名字后接空格或逗号；\n"
                        "• 权重语法 (embedding:xxx:0.8) 在 MiniMax-H3 上无效。"
                    ),
                }),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("提示词",)
    FUNCTION = "build"
    CATEGORY = "JZL/MiniMax"

    def build(self, prompt_text):
        prompt_text = prompt_text or ""
        # 执行时校验引用：官方没有 "Loaded embedding" 成功日志，这里主动给一条确认/告警，
        # 能提前抓到“名字拼错 / 用了句号”这类会静默失效的坑（真正加载在下游文本编码器里）。
        try:
            refs = extract_embedding_refs(prompt_text)
            if refs:
                known = _all_embedding_stems()
                report = analyze_prompt_embeddings(prompt_text, known)
                for item in report["period_trap"]:
                    print(
                        f"[JZL 特效] ⚠️ embedding:{item['raw']} 名字后紧跟标点，"
                        f"ComfyUI 只剥逗号不剥句号 → 该特效会被静默忽略；"
                        f"请改成空格或逗号（建议写法：embedding:{item['suggestion']} ）"
                    )
                if report["unknown"]:
                    print(
                        "[JZL 特效] ⚠️ 以下 embedding 未在 embeddings 目录找到，"
                        "会被 ComfyUI 忽略：" + ", ".join(report["unknown"])
                    )
                if report["ok"]:
                    print("[JZL 特效] ✅ 引用有效：" + ", ".join(report["ok"]))
        except Exception as e:
            print(f"[JZL 特效] 引用校验跳过：{type(e).__name__}: {e}")
        return (prompt_text,)

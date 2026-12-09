"""JZL 数字人节点（nodes_digital_human.py）的纯逻辑测试。

不跑采样：只验证「不接 GPU 也能错」的那些常量与纯函数 —— 画布计算、音频切片、
音频 latent 长度、以及「音频锁死 / 窗口混合」这两条关键约定没有被改坏。
"""

import importlib
import importlib.util
import os
import re
import sys
import types
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    """按文件加载模块（造一个虚拟父包，满足模块内的相对导入）。"""
    try:
        sys.path.insert(0, r"Z:\AI_work\ComfyUI")
        importlib.import_module("folder_paths")   # 确认是 ComfyUI 环境
    except Exception:
        return None
    pkg_name = "jzldh"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [_ROOT]
        sys.modules[pkg_name] = pkg
    full = f"{pkg_name}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, os.path.join(_ROOT, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


def _read(name):
    with open(os.path.join(_ROOT, name), encoding="utf-8") as fh:
        return fh.read()


class DigitalHumanSourceTest(unittest.TestCase):
    """源码级约定：这两条是「无缝」的根，改坏了必须有人知道。"""

    def test_audio_is_locked_by_zero_noise_mask(self):
        src = _read("nodes_digital_human.py")
        self.assertIn("noise_mask", src)
        self.assertIn("torch.zeros_like(audio_z)", src)
        self.assertIn("LTXVConcatAVLatent.execute", src)

    def test_sampling_is_single_pass_windowed(self):
        src = _read("nodes_digital_human.py")
        self.assertIn("_win.plan_windows", src)
        self.assertIn("_win.windowed_conditioning", src)
        self.assertIn("_win.sample_windowed", src)
        # 不许退回「逐段独立生成 → 硬切拼接」
        self.assertNotIn("_merge_mp4_concat", src)

    def test_window_sampler_forwards_latent_noise_mask(self):
        src = _read("h3_windows.py")
        self.assertIn('denoise_mask=latent.get("noise_mask")', src)

    def test_decode_honours_cleanup_setting(self):
        """解码必须把「卸载显存模型」传下去：不传就等于永远不卸载，
        采样模型和 VAE 同时占显存，小显存机器解码会慢好几倍。"""
        src = _read("nodes_digital_human.py")
        self.assertIn('"decode_cleanup": sd["decode_cleanup"]', src)
        self.assertIn("sample_decode=sample_decode", src)
        self.assertIn("_cleanup_vram(", src)
        # _decode_one_chunk 不许再把 None 当 sample_decode 传出去
        self.assertNotIn("part, None, tag=tag", src)

    def test_registered_in_init(self):
        src = _read("__init__.py")
        self.assertIn('(".nodes_digital_human", ("JZL_MiniMaxDigitalHuman",))', src)
        self.assertIn('("JZL_MiniMaxDigitalHuman", "JZL - 🧑‍🎤 MiniMax-H3 数字人（口播 / MV）")', src)


class DigitalHumanPanelTest(unittest.TestCase):
    """前端面板：与「视频编辑」同一套框架（4 个按钮 + 共用弹窗 UI）。"""

    @classmethod
    def setUpClass(cls):
        cls.src = _read(os.path.join("js", "digital_human.js"))
        cls.py = _read("nodes_digital_human.py")

    def test_three_setting_buttons_in_one_row(self):
        """人物锚定已并进「生成参数设置」：下面只剩 3 个按钮，且排成一排。"""
        for label in ("🎨 生成参数设置", "🎭 采样解码设置", "💾 生成视频管理"):
            self.assertIn(label, self.src, label)
        m = re.search(r"const buttons = \[(.*?)\n    \];", self.src, re.S)
        self.assertIsNotNone(m, "按钮表不见了")
        body = m.group(1)
        self.assertEqual(body.count("panel:"), 3, "按钮必须是 3 个")
        self.assertNotIn('"gen_settings"', body, "锚定设置已合并进生成参数设置")
        g = re.search(r"const grid = el\(\"div\", \[(.*?)\]\.join\(\";\"\)\);", self.src, re.S)
        self.assertIsNotNone(g, "按钮 grid 不见了")
        self.assertIn("repeat(3, minmax(0, 1fr))", g.group(1))

    def test_uses_shared_panel_framework(self):
        """必须接视频编辑那套框架：共用弹窗（含字体调节/界面缩放/自动保存）+ swap-like 布局。"""
        for token in ("ensureManagerStyle", "openModal", "registerSwapLikeType",
                      "registerPanelOverride", "registerSettingsHook"):
            self.assertIn(token, self.src, token)

    def test_preference_and_video_manager_use_shared_impl(self):
        """采样解码设置 / 生成视频管理 不覆盖 → 直接用共用实现（与视频编辑逐像素一致）。"""
        m = re.search(r"registerPanelOverride\(NODE_TYPE, \{(.*?)\n\}\);", self.src, re.S)
        self.assertIsNotNone(m, "registerPanelOverride 不见了")
        body = m.group(1)
        self.assertIn("video_params:", body)
        self.assertNotIn("gen_settings:", body, "锚定设置已合并进 video_params")
        self.assertNotIn("preference:", body, "采样解码设置不该覆盖（要用共用面板）")
        self.assertNotIn("video_manager:", body, "生成视频管理不该覆盖（要用共用面板）")

    def test_segment_editor_matches_setting_modal_size(self):
        """分段卡片编辑器要和「🎨 生成参数设置」等弹窗同尺寸（820 × 90vh，头-体-脚三段式）。"""
        m = re.search(r"function openSegmentEditor\(node, index\) \{(.*?)\n\}\n", self.src, re.S)
        self.assertIsNotNone(m, "openSegmentEditor 不见了")
        body = m.group(1)
        self.assertIn("width:820px;height:90vh;max-height:90vh", body)
        self.assertIn('dialog.className = "jzl-modal"', body)
        self.assertIn("dialog.appendChild(foot)", body)
        self.assertNotIn("620px", body, "旧的窄弹窗尺寸必须去掉")
        self.assertNotIn("max-height:88vh", body)

    def test_anchor_controls_live_in_gen_panel(self):
        """锚定参考图编号 / 参考图锚定 / 音频引导 三个控件必须在 renderDhGenPanel 里。"""
        m = re.search(r"function renderDhGenPanel\(c, s, d, node\) \{(.*?)\n\}\n", self.src, re.S)
        self.assertIsNotNone(m, "renderDhGenPanel 不见了")
        body = m.group(1)
        for needle in ("锚定参考图编号", "参考图锚定", "音频引导", "身份锚定", "ANCHOR_MODES"):
            self.assertIn(needle, body, needle)
        self.assertNotIn("function renderDhAnchorPanel", self.src)

    def test_blocks_section_sits_right_before_notes(self):
        """「默认分块数」搬到界面最底部、独立成「分镜默认卡片数」分区，紧跟「说明」之前。"""
        m = re.search(r"function renderDhGenPanel\(c, s, d, node\) \{(.*?)\n\}\n", self.src, re.S)
        self.assertIsNotNone(m, "renderDhGenPanel 不见了")
        body = m.group(1)
        i_blocks = body.find('makeSectionTitle("分镜默认卡片数")')
        i_notes = body.find('makeSectionTitle("说明")')
        i_anchor = body.find('makeSectionTitle("身份锚定")')
        self.assertGreater(i_blocks, 0, "缺少「分镜默认卡片数」分区")
        self.assertGreater(i_notes, i_blocks, "「说明」必须在「分镜默认卡片数」之后")
        self.assertGreater(i_blocks, i_anchor, "「分镜默认卡片数」必须排在所有参数分区之后")
        # 必须只有一处（不能再留在「画面」里）
        self.assertEqual(body.count('field("默认分块数"'), 1)

    def test_only_internal_widgets_are_hidden(self):
        """参数全进 manager_settings；节点表面只隐藏内部 widget + 音频区绑定的 widget。"""
        m = re.search(r"const HIDDEN_WIDGETS = \[(.*?)\];", self.src, re.S)
        self.assertIsNotNone(m, "HIDDEN_WIDGETS 不见了")
        body = m.group(1)
        self.assertIn('"story_name"', body)
        self.assertIn('"manager_settings"', body)
        self.assertIn("SEG_WIDGET", body)
        # 音频区（节点表面自带加载/开始时间/时长/波形）绑定的 4 个 widget 必须藏起来
        for name in ("audio_file", "start_time", "duration", "duration_display"):
            self.assertIn(f'"{name}"', body, f"{name} 由节点音频区写入，必须隐藏")
        # 参数名绝不能出现在隐藏列表里（它们已经全进了 manager_settings）
        for name in ("megapixels", "steps", "sampler", "anchor", "segment_seconds",
                     "overlap_frames", "out_prefix"):
            self.assertNotIn(f'"{name}"', body, f"{name} 应该走 manager_settings，不该单独隐藏")

    def test_frontend_defaults_match_backend(self):
        """前端 dhDefaults 与后端 _DH_DEFAULTS 的键必须一致（否则面板显示与实跑不符）。"""
        DH = _load("nodes_digital_human")
        if DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境才能加载 nodes_digital_human")
        backend = DH._DH_DEFAULTS
        for grp in ("gen_params", "sample_decode"):
            for key in backend[grp]:
                self.assertIn(f"{key}:", self.src, f"前端默认值缺 {grp}.{key}")
        for key in backend["sample_decode"]["second"]:
            self.assertIn(f"{key}:", self.src, f"前端默认值缺 sample_decode.second.{key}")

    def test_panel_shows_live_summary(self):
        self.assertIn("function infoText(", self.src)
        self.assertIn("方案（只读）", self.src)

    def test_segment_cards_are_2_to_1(self):
        self.assertIn('"aspect-ratio:2 / 1"', self.src)
        self.assertIn("snapOut", self.src)
        self.assertIn("SEG_MAX_FRAMES = 362", self.src)

    def test_prompt_panel_has_font_zoom(self):
        """📝 提示词预设面板自带字号调节（A− / A+）。"""
        self.assertIn("renderDhPromptPanel", self.src)
        self.assertIn("A−", self.src)
        self.assertIn("A+", self.src)

    def test_segment_length_is_a_select_like_video_editor(self):
        """「每段时长」必须是固定 4~20 秒的下拉（与视频编辑节点一致），不再用帧数旋钮。"""
        self.assertIn("const SEG_SECONDS_OPTIONS = Array.from({ length: 17 }", self.src)
        self.assertIn('c.append(field("每段时长", segSel));', self.src)
        self.assertIn("function segLabelOf(", self.src)
        self.assertIn("function segSecondsOf(", self.src)
        self.assertNotIn('field("分段时长（秒）"', self.src)
        self.assertNotIn('field("窗口帧数"', self.src)

    def test_segment_length_locked_in_cut_mode(self):
        """分镜生成：段数自动算，每段时长只读。"""
        self.assertIn("segSel.disabled = cut;", self.src)
        self.assertIn("const syncSegEnable = () => {", self.src)

    def test_mode_switch_drives_prompt_or_cards(self):
        """一镜到底：提示词框；分镜生成：提示词框换成按音频时长自动算的卡片（两块都撑满下边栏）。"""
        self.assertIn("setWidgetHidden(wOf(node, \"prompt\"), true)", self.src)
        self.assertIn("function ensureAutoSegments(", self.src)
        self.assertIn("Math.ceil(total / segF)", self.src)
        self.assertIn('st.promptBox.style.display = cut ? "none" : "flex"', self.src)
        # 一镜到底不再吃分段卡片：后端必须忽略 segment_settings
        backend = _read("nodes_digital_human.py")
        self.assertIn("_parse_segment_settings(segment_settings) if cut_mode else None", backend)

    def test_audio_player_locks_to_selection(self):
        """试听只播选区：越红线就暂停并回到绿线；拖绿/红线只改各自那一个参数。"""
        self.assertIn('"加载音频文件"', self.src)
        self.assertIn('mkStep("开始时间", "start_time"', self.src)
        self.assertIn('mkStep("音频时长", "duration"', self.src)
        self.assertIn("const AUDIO_STEP = 0.05;", self.src)
        self.assertIn("drag.type === \"start\"", self.src)
        self.assertIn("if (e0 > s0 && t >= e0 - 0.02)", self.src)

    def test_waveform_drag_uses_mouse_events(self):
        """波形拖拽沿用 XB「音频切片V1」那套 mousedown + window mousemove/mouseup。"""
        self.assertIn('cv.addEventListener("mousedown"', self.src)
        self.assertIn('window.addEventListener("mousemove"', self.src)
        self.assertIn('window.addEventListener("mouseup"', self.src)
        self.assertNotIn('cv.addEventListener("pointerdown"', self.src)
        self.assertIn("const AUDIO_HANDLE_HIT = 12;", self.src)
        self.assertIn("const handleAt = (mx) => {", self.src)

    def test_waveform_view_is_fixed(self):
        """绿/红线恒定在窗口 10% / 90%（与「音频切片V1」一致）：拖完线回原位，变的是波形。"""
        self.assertIn("const sVis = s - 0.125 * selW;", self.src)
        self.assertIn("const eVis = e + 0.125 * selW;", self.src)
        # 关键：不能把视野夹到 [0, total]，夹了绿红线就会跑位
        self.assertNotIn("Math.max(0, s - 0.125 * selW)", self.src)
        self.assertNotIn("Math.min(total || (e + 0.125 * selW)", self.src)

    def test_waveform_mouse_position_is_zoom_compensated(self):
        """LiteGraph 会给节点套缩放 transform，鼠标坐标必须按 clientWidth/rect.width 换算。"""
        self.assertIn("const toCanvasX = (clientX) => {", self.src)
        self.assertIn("return (clientX - r.left) * (cssW / Math.max(1, r.width));", self.src)
        self.assertIn("const mx = toCanvasX(ev.clientX);", self.src)

    def test_start_and_duration_are_independent(self):
        """改开始时间不许带动音频时长（反之亦然）。"""
        self.assertIn("const setStart = (v) => {", self.src)
        self.assertIn("const setDur = (v) => {", self.src)
        start = self.src.split("const setStart = (v) => {", 1)[1].split("};", 1)[0]
        self.assertNotIn('setW("duration"', start)
        dur = self.src.split("const setDur = (v) => {", 1)[1].split("};", 1)[0]
        self.assertNotIn('setW("start_time"', dur)

    def test_native_spin_buttons_are_hidden(self):
        """所有自定义数值框都用 stepperControl（jzl-count-input 隐藏原生上下箭头）。"""
        self.assertIn('const ctl = stepperControl(0, { min: 0, max: 36000, step: AUDIO_STEP }, onChange);', self.src)
        self.assertIn("const mkArrowInput = (row, unit, opts, onChange)", self.src)
        self.assertIn("stepperControl(opts.value, opts, onChange)", self.src)

    def test_audio_element_is_never_squashed(self):
        """原生 <audio> 有 ~54px 最小高度，写死 height:30px 会只剩一截。"""
        self.assertIn("flex:0 0 auto;min-height:32px;", self.src)
        self.assertNotIn('style.cssText = "width:100%;height:30px', self.src)

    def test_panel_fills_node_with_one_growing_box(self):
        """面板撑满节点；只有「提示词框 / 分段框」flex:1 撑到下边栏，状态行固定高。"""
        self.assertIn('getHeight: () => "100%"', self.src)
        self.assertIn('"height:100%", "min-height:0"', self.src)
        self.assertIn('"flex:1 1 auto;min-height:88px;overflow:hidden;"', self.src)
        self.assertIn('"flex:1 1 auto;min-height:80px;overflow:hidden;"', self.src)
        self.assertIn('"white-space:pre-line", "word-break:break-all", "overflow:hidden", "min-height:26px"', self.src)

    def test_prompt_textarea_is_the_real_prompt(self):
        """面板里的 textarea 才是用户看到的提示词框，双向同步到隐藏的 prompt widget。"""
        self.assertIn('const promptTa = document.createElement("textarea");', self.src)
        self.assertIn('if (pw) setWidgetValue(pw, promptTa.value);', self.src)
        self.assertIn('"prompt",\n    "audio_file"', self.src)
        self.assertIn("if (document.activeElement !== st.promptTa && st.promptTa.value !== v)", self.src)

    def test_cards_never_overlap(self):
        """卡片不能再靠 aspect-ratio 定高（5 列时被压成 50px 互相覆盖）：内容定高 + 区内滚动。"""
        self.assertIn('"min-height:56px"', self.src)
        self.assertIn('"flex:1 1 auto", "min-height:0", "overflow-y:auto", "overflow-x:hidden"', self.src)

    def test_segment_cards_are_five_per_row(self):
        """卡片每行 5 个；恢复显示时必须写 display:grid（写 "" 会退回 block → 一张占一行）。"""
        self.assertIn('"grid-template-columns:repeat(5, minmax(0, 1fr))"', self.src)
        self.assertIn('st.cards.style.display = cut ? "grid" : "none"', self.src)
        self.assertIn('st.segBox.style.display = cut ? "flex" : "none"', self.src)

    def test_each_group_is_its_own_box(self):
        """音频一块框；六个按钮（模式 2 + 设置 4）同一块框；方案行裸在节点表面。"""
        self.assertIn("const DH_BOX_CSS = [", self.src)
        self.assertIn('"background:transparent"', self.src)
        self.assertIn('const btnBox = el("div", DH_BOX_CSS);', self.src)
        self.assertIn("btnBox.appendChild(modeRow);", self.src)
        self.assertIn("btnBox.appendChild(grid);", self.src)
        # 音频框排在按钮框前面
        self.assertLess(self.src.index("wrap.appendChild(audioSt);"),
                        self.src.index("wrap.appendChild(btnBox);"))
        self.assertNotIn("const modeBox = el(", self.src)

    def test_anchor_modes_are_checkbox_radios(self):
        """参考图锚定＝方形勾选单选（与「空间分块」一致）；「每窗口锚定」已废弃。"""
        self.assertIn("const ANCHOR_MODES = [ANCHOR_FIRST, ANCHOR_NONE];", self.src)
        self.assertIn("const anchorCbs = [];", self.src)
        self.assertIn("accent-color:#f59e0b", self.src)
        self.assertIn("cb.checked = normAnchor(gp.anchor) === val;", self.src)
        self.assertNotIn('bigBoxGrid(\n        [ANCHOR_FIRST', self.src)

    def test_add_and_sub_work_by_row(self):
        """分镜模式：段数 = max(音频段数, 默认分块数) 后向上补成整排（一排 5 个），➕/➖ 都是一排。"""
        self.assertIn('const btnAdd = mkBtn("➕", "加一排（5 段）"', self.src)
        self.assertIn('const btnSub = mkBtn("➖", "减一排（5 段）"', self.src)
        self.assertIn("node.__jzlDhRows = segRowsOf(node) + 1;", self.src)
        self.assertIn("node.__jzlDhRows = segRowsOf(node) - 1;", self.src)
        self.assertIn("function segRowsOf(node)", self.src)
        # 1~5 段 → 一排；6~10 → 两排（向上取整到 5 的倍数）
        self.assertIn("const base = Math.max(need, blocks);", self.src)
        self.assertIn("const rowsAuto = Math.max(1, Math.ceil(base / 5));", self.src)
        self.assertIn("const n = Math.min(600, totalRows * 5);", self.src)
        self.assertIn("if (node.__jzlDhSegSig === sig) return false;", self.src)
        # 最少留一排
        self.assertIn("if (cur.length <= 5) return;   // 最少留一排", self.src)
        self.assertIn("const canSub = cut && segs && segs.length > 5;", self.src)
        # 清空按钮已换成 ➖
        self.assertNotIn("const btnClear = mkBtn(", self.src)

    def test_default_blocks_sets_minimum_segments(self):
        """「默认分块数」取代面板里的「生成模式」，四舍五入对齐 10 的倍数，默认 30。"""
        self.assertIn("default_blocks: 30,", self.src)
        self.assertIn('field("默认分块数", stepperControl(Number(gp.default_blocks ?? 30),', self.src)
        self.assertIn("{ min: 10, max: 300, step: 10 }", self.src)
        self.assertIn("Math.round(Number(v) / 10) * 10", self.src)
        # 面板里不再有「生成模式」按钮组（模式切换在节点表面）
        self.assertNotIn('field("生成模式", bigBoxGrid(', self.src)
        backend = _read("nodes_digital_human.py")
        self.assertIn('"default_blocks": 30,', backend)
        self.assertIn('int(round(_cfg_num(gp, "default_blocks", 30, 10, 300) / 10.0)) * 10', backend)

    def test_cards_show_used_dot(self):
        """卡片用绿点/红点表示这段是否真的会被采样（绿=用，红=超出音频时长）。"""
        self.assertIn('const dotColor = used === false ? "#F44336" : "#4CAF50";', self.src)
        self.assertIn('dot.title = used === false ? "未使用（超出音频时长）" : "使用中";', self.src)
        self.assertIn("i < usedCount", self.src)
        self.assertIn("用 ${usedCount} 段", self.src)

    def test_segment_editor_uses_horizontal_arrows(self):
        """分段编辑弹窗的「时长/帧数」用 ◀ ▶（stepperControl），步长走 17 帧网格。"""
        self.assertIn("const mkArrowInput = (row, unit, opts, onChange)", self.src)
        self.assertIn("step: GROUP / FPS,", self.src)
        self.assertIn("step: GROUP,", self.src)


class DigitalHumanPureTest(unittest.TestCase):
    """纯函数：画布 / 音频切片 / 音频 latent 长度。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")

    def test_canvas_keeps_aspect_and_aligns_32(self):
        for iw, ih, mp in ((1920, 1080, 0.4), (1080, 1920, 0.3), (1000, 1000, 0.2)):
            w, h = self.DH._canvas_for(iw, ih, mp)
            self.assertEqual(w % 32, 0, (iw, ih, w))
            self.assertEqual(h % 32, 0, (iw, ih, h))
            self.assertAlmostEqual(w / float(h), iw / float(ih), delta=0.06)
            self.assertAlmostEqual(w * h / (1024.0 * 1024.0), mp, delta=mp * 0.15)

    def test_audio_slice_follows_frame_clock(self):
        import torch
        sr = 32000
        wf = torch.arange(sr * 4, dtype=torch.float32).reshape(1, 1, -1)   # 4 秒
        audio = {"waveform": wf, "sample_rate": sr}
        piece = self.DH._slice_audio(audio, 24, 24)                        # 第 2 秒起 1 秒
        self.assertEqual(int(piece["waveform"].shape[-1]), sr)
        self.assertEqual(float(piece["waveform"][0, 0, 0]), float(sr))

    def test_audio_slice_clamps_to_end(self):
        import torch
        audio = {"waveform": torch.zeros(1, 1, 64000), "sample_rate": 32000}   # 2 秒
        piece = self.DH._slice_audio(audio, 24, 48)                            # 要 2 秒，只剩 1 秒
        self.assertEqual(int(piece["waveform"].shape[-1]), 32000)

    def test_locked_audio_matches_model_token_count(self):
        """编码结果被强制对齐到模型的音频 token 数（短了补零、长了截断）。"""
        import torch
        W = _load("h3_windows")
        total = 124
        want = W.audio_tokens(total)

        class _FakeVaeEncode:
            @staticmethod
            def execute(audio_vae, audio):
                class _Out:
                    args = ({"samples": audio["waveform"]},)
                return _Out()

        fake_mod = types.ModuleType("comfy_extras.nodes_audio")
        fake_mod.VAEEncodeAudio = _FakeVaeEncode
        saved = sys.modules.get("comfy_extras.nodes_audio")
        sys.modules["comfy_extras.nodes_audio"] = fake_mod
        try:
            short = {"waveform": torch.zeros(1, 32, 2, want - 7)}
            got = self.DH._encode_audio_locked(None, short, want)
            self.assertEqual(int(got.shape[-1]), want)
            long = {"waveform": torch.zeros(1, 32, 2, want + 9)}
            got = self.DH._encode_audio_locked(None, long, want)
            self.assertEqual(int(got.shape[-1]), want)
        finally:
            if saved is None:
                sys.modules.pop("comfy_extras.nodes_audio", None)
            else:
                sys.modules["comfy_extras.nodes_audio"] = saved

    def test_cut_mode_does_not_guide_between_segments(self):
        """分镜生成：段与段独立采样（不传尾部 latent），接缝处只留最小重叠。"""
        src = _read("nodes_digital_human.py")
        self.assertIn('seam_overlap = 5 if cut_mode else overlap', src)
        self.assertIn("if (not cut_mode) and prev_samples is not None:", src)
        # 分镜生成不再抛错，必须是真能跑的模式
        self.assertNotIn("还没实现", src)


class BatchPlanTest(unittest.TestCase):
    """长片分批：每批必须在模型训练区间内，且各批首尾相接不重不漏。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")

    def test_short_audio_is_single_batch(self):
        for frames in (124, 192, 340):
            self.assertEqual(self.DH._plan_batches(frames, 340), [(0, frames, 0, frames)])

    def test_one_take_keeps_a_long_audio_in_one_batch(self):
        """一镜到底：窗口已经在批内切好，30 / 60 / 120 秒都不该再按「音频总长」硬切批。"""
        A = self.DH.align_frame_count
        free, model = 24 * 1024 ** 3, 12 * 1024 ** 3      # 24G 卡装 12G 模型
        for secs in (30, 60, 120):
            total = A(int(round(secs * 24)))
            cap = self.DH._long_take_cap_frames(480, 864, free_bytes=free, model_bytes=model)
            self.assertGreaterEqual(cap, total, f"{secs} 秒不应切批（cap={cap} < {total}）")
            self.assertEqual(self.DH._plan_batches(total, cap, self.DH.BATCH_OVERLAP),
                             [(0, total, 0, total)], secs)

    def test_cap_shrinks_with_canvas_and_vram(self):
        """上限由显存预算反推：画布越大 / 可用显存越少 → 单批越短，但仍有可用下限。"""
        free, model = 24 * 1024 ** 3, 12 * 1024 ** 3
        cap_small = self.DH._long_take_cap_frames(480, 864, free_bytes=free, model_bytes=model)
        cap_big = self.DH._long_take_cap_frames(1440, 2560, free_bytes=free, model_bytes=model)
        self.assertGreater(cap_small, cap_big, "大画布的单批必须更短")
        cap_tight = self.DH._long_take_cap_frames(
            480, 864, free_bytes=24 * 1024 ** 3, model_bytes=23.9 * 1024 ** 3)
        self.assertGreaterEqual(cap_tight, self.DH.LONG_TAKE_FRAMES_MIN)
        self.assertLess(cap_tight, cap_small)
        # 显存查不到 → 保守退回 LONG_TAKE_FRAMES_MAX
        self.assertEqual(self.DH._long_take_cap_frames(480, 864, free_bytes=0),
                         self.DH.LONG_TAKE_FRAMES_MAX)
        for cap in (cap_small, cap_big, cap_tight, self.DH.LONG_TAKE_FRAMES_MAX):
            self.assertEqual(cap % 17, 5, cap)

    def test_long_take_batch_cap_is_used_by_execute(self):
        src = _read("nodes_digital_human.py")
        # 一镜到底：每批 = 一个窗口（分段时长），并受显存预算裁剪
        self.assertIn("chunk = max(SEG_FRAMES_MIN, min(int(win_frames), int(long_cap)))", src)
        self.assertIn("plan = _plan_batches(total, chunk, seam_overlap)", src)
        self.assertNotIn("plan = _plan_batches(total, BATCH_FRAMES_MAX, seam_overlap)", src)

    def test_reference_anchor_only_pins_the_first_window(self):
        """参考图只钉整片/该批第 0 帧；后续窗口靠上一段真实尾部 latent。

        这是「手放下又被举回去」的根因：每窗口钉参考图 = 每 N 帧把姿势拽回参考姿态。
        """
        src = _read("nodes_digital_human.py")
        self.assertIn('keep_img = (gp["anchor"] != ANCHOR_NONE and i == 0 and tail is None)', src)
        self.assertNotIn('keep_img = (tail is None or i > 0)', src)

    def test_legacy_anchor_mode_migrates(self):
        """老工作流里的「每窗口锚定参考图」必须迁移到「仅首帧锚定」。"""
        self.assertEqual(self.DH._norm_anchor("每窗口锚定参考图"), self.DH.ANCHOR_FIRST)
        self.assertEqual(self.DH._norm_anchor("仅首帧锚定"), self.DH.ANCHOR_FIRST)
        self.assertEqual(self.DH._norm_anchor("不锚定"), self.DH.ANCHOR_NONE)
        self.assertEqual(self.DH._norm_anchor(None), self.DH.ANCHOR_FIRST)
        cfg = self.DH._parse_dh_settings('{"gen_params": {"anchor": "每窗口锚定参考图"}}')
        self.assertEqual(cfg["gen_params"]["anchor"], self.DH.ANCHOR_FIRST)
        self.assertEqual(self.DH._DH_DEFAULTS["gen_params"]["anchor"], self.DH.ANCHOR_FIRST)

    def test_overlap_head_frames_are_dropped_after_decode(self):
        """段首那段「上一段尾部」必须解码后裁掉，否则每段会重复 22 帧、且音画错位。"""
        src = _read("nodes_digital_human.py")
        self.assertIn("skip = max(0, int(head) - start)", src)
        self.assertIn("[skip:skip + n]", src)
        self.assertIn("src_start = pos + out_at", src)
    def test_zero_disables_batching(self):
        total = 4340
        self.assertEqual(self.DH._plan_batches(total, 0), [(0, total, 0, total)])

    def test_batches_tile_exactly_and_stay_in_range(self):
        A = self.DH.align_frame_count
        for raw in (365, 725, 1445, 4325, 9000):
            total = A(raw)
            for cap in (158, 192, 340, 362):
                plan = self.DH._plan_batches(total, cap, self.DH.BATCH_OVERLAP)
                self.assertEqual(sum(o for *_x, o in plan), total, (total, cap))
                pos = 0
                for _p, gen, head, out in plan:
                    self.assertEqual(_p, pos, (total, cap))
                    self.assertGreater(out, 0)
                    self.assertEqual(gen % 17, 5, (total, cap, gen))
                    self.assertLessEqual(gen, cap, (total, cap, gen))
                    if head:
                        self.assertEqual(gen - head, out, (total, cap))
                    pos += out
                if len(plan) > 1:
                    self.assertLessEqual(plan[0][1], cap, (total, cap))

    def test_batches_are_never_tiny(self):
        """均分之后尾批不该只剩几十帧（那等于白起一次采样）。"""
        plan = self.DH._plan_batches(self.DH.align_frame_count(4325), 340)
        self.assertGreaterEqual(min(o for *_x, o in plan), 124)

    def test_batch_audio_slice_uses_token_clock(self):
        """每段的音频片按「该段在整片里的源帧位置 → token」切，避免逐段重编码累积偏差。"""
        import torch
        W = _load("h3_windows")
        gen, start = 345, 168
        full = torch.arange(W.audio_tokens(2000), dtype=torch.float32).reshape(1, 1, 1, -1)
        seg = self.DH._batch_audio_latent(full, gen, start)
        self.assertEqual(int(seg.shape[-1]), W.audio_tokens(gen))
        self.assertEqual(float(seg[0, 0, 0, 0]), float(round(start * W.AUDIO_PER_FRAME)))

    def test_each_segment_gets_its_own_audio_slice(self):
        """回归：第 2 段起必须拿到「本段位置」的音频，不能一直从 0 开始（口型会全错）。"""
        import torch
        W = _load("h3_windows")
        full = torch.arange(W.audio_tokens(4000), dtype=torch.float32).reshape(1, 1, 1, -1)
        total = self.DH.align_frame_count(30 * 24)
        plan = self.DH._plan_batches(total, 124, 22)
        self.assertGreater(len(plan), 2)
        firsts = []
        for pos, gen, head, _out in plan:
            seg = self.DH._batch_audio_latent(full, gen, pos - head)
            firsts.append(float(seg[0, 0, 0, 0]))
        # 每段的音频起点必须严格递增，且与「生成范围起始源帧」一一对应
        self.assertEqual(firsts, sorted(firsts))
        self.assertEqual(len(set(firsts)), len(firsts), f"有重复的音频起点：{firsts}")
        for (pos, gen, head, _out), got in zip(plan, firsts):
            self.assertAlmostEqual(got, round((pos - head) * W.AUDIO_PER_FRAME), delta=1.0)


class SegmentSettingsTest(unittest.TestCase):
    """分段设置：面板给的时长/提示词/参考图必须精确落地，坏数据必须安全回退。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")

    def test_padding_does_not_stretch_user_segment(self):
        """用户只填第 1 段 5 秒：补齐的段要用共用提示词，且第 1 段时长不能被撑大。"""
        total = self.DH.align_frame_count(4325)
        plan = self.DH._normalize_segments([{"frames": 120, "prompt": "开场", "ref": 2}],
                                           total, self.DH.BATCH_OVERLAP, "共用", 1)
        self.assertEqual(plan[0][3], 124)              # 5.17s，没被撑到 15 秒
        self.assertEqual(plan[0][4], "开场")
        self.assertEqual(plan[0][5], 2)
        self.assertEqual(plan[1][4], "共用")            # 自动补齐的段用共用提示词
        self.assertGreaterEqual(min(p[3] for p in plan), 124)   # 不出现碎段
        self.assertEqual(sum(p[3] for p in plan), total)

    def test_oversized_segment_is_split_not_clamped(self):
        """单段填 60 秒（超模型上限）：拆成若干子段，且提示词/锚定图全部保留。"""
        total = self.DH.align_frame_count(4325)
        plan = self.DH._normalize_segments(
            [{"frames": 1440, "prompt": "跳舞", "ref": 3}], total,
            self.DH.BATCH_OVERLAP, "共用", 1)
        dance = [p for p in plan if p[4] == "跳舞"]
        self.assertGreater(len(dance), 1, "60 秒必须被拆成多段")
        self.assertTrue(all(p[5] == 3 for p in dance), "拆出来的子段都要保留锚定图")
        self.assertTrue(all(p[1] <= self.DH.BATCH_FRAMES_MAX for p in plan))
        self.assertEqual(sum(p[3] for p in plan), total)

    def test_bad_or_empty_settings_fall_back(self):
        for raw in ("", "{}", "not json", '{"segments":[]}', '{"segments":"x"}', "[1,2]"):
            self.assertIsNone(self.DH._parse_segment_settings(raw), raw)

    def test_parse_keeps_prompt_and_ref(self):
        raw = '{"segments":[{"frames":300,"prompt":"挥手","ref":2},{"frames":120,"ref":3}]}'
        segs = self.DH._parse_segment_settings(raw)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["prompt"], "挥手")
        self.assertEqual(segs[0]["ref"], 2)
        self.assertEqual(segs[1]["prompt"], "")
        self.assertEqual(segs[1]["ref"], 3)

    def test_segments_tile_the_whole_audio(self):
        A = self.DH.align_frame_count
        for total in [A(t) for t in (365, 725, 1445, 4340)]:
            for sizes in ((300,), (300, 300), (500, 200, 200), (124, 124, 124), (17, 17, 17)):
                specs = [{"frames": f, "prompt": f"p{i}", "ref": 1} for i, f in enumerate(sizes)]
                plan = self.DH._normalize_segments(specs, total, self.DH.BATCH_OVERLAP, "base", 1)
                self.assertEqual(sum(p[3] for p in plan), total, (total, sizes))
                pos = 0
                for p in plan:
                    self.assertEqual(p[0], pos, (total, sizes))
                    self.assertEqual(p[1] % 17, 5, (total, sizes))
                    self.assertLessEqual(p[1], self.DH.BATCH_FRAMES_MAX, (total, sizes))
                    pos += p[3]

    def test_each_segment_keeps_its_own_prompt_and_ref(self):
        """第 2 段写「挥手」、锚定第 2 张图 → 计划里必须原样保留（不被共用提示词覆盖）。"""
        specs = [{"frames": 200, "prompt": "A", "ref": 1},
                 {"frames": 200, "prompt": "挥手", "ref": 2}]
        plan = self.DH._normalize_segments(specs, self.DH.align_frame_count(500),
                                           self.DH.BATCH_OVERLAP, "共用", 1)
        self.assertEqual(plan[0][4], "A")
        self.assertEqual(plan[1][4], "挥手")
        self.assertEqual(plan[0][5], 1)
        self.assertEqual(plan[1][5], 2)
        # 音频比两段总和长 → 后面自动补齐的段用共用提示词
        self.assertTrue(all(p[4] == "共用" for p in plan[2:]))

    def test_blank_prompt_falls_back_to_shared(self):
        specs = [{"frames": 200, "prompt": "  ", "ref": 1}]
        plan = self.DH._normalize_segments(specs, self.DH.align_frame_count(200),
                                           self.DH.BATCH_OVERLAP, "共用", 1)
        self.assertEqual(plan[0][4], "共用")

    def test_segments_beyond_audio_are_dropped_not_squeezed(self):
        """音频只够 2 段时，面板里多出来的段（UI 标红「未使用」）必须忽略。

        曾经的反向 bug：把音频装不满的多余段逐个压缩 → 12 段各被压到 17 帧，
        实际每段只生成 22 帧。这里锁死「保留的段仍是用户设定的长度」。
        """
        total = self.DH.align_frame_count(216)          # 9.00 秒 → 226 帧
        specs = [{"frames": 124, "prompt": f"p{i}", "ref": 1} for i in range(12)]
        plan = self.DH._normalize_segments(specs, total, 5, "共用", 1)
        self.assertEqual(sum(p[3] for p in plan), total)
        self.assertEqual(len(plan), 2, f"226 帧只该用 2 段（124+102），实际 {len(plan)} 段")
        self.assertEqual(plan[0][3], 124, "第 1 段必须还是面板里设的 124 帧")
        self.assertGreaterEqual(plan[1][3], 102, "第 2 段只许吸收剩余帧，不许被压成碎段")
        self.assertEqual([p[4] for p in plan], ["p0", "p1"])

    def test_autogrow_order_follows_port_index(self):
        """Autogrow 输入按端口序号排序（ref_image_2 在 ref_image_10 之前不对，必须按数字）。"""
        m = {"ref_image_10": "ten", "ref_image_2": "two", "ref_image_1": "one"}
        self.assertEqual(self.DH._autogrow_list(m), ["one", "two", "ten"])

    def test_autogrow_skips_empty_ports(self):
        m = {"ref_image_0": "a", "ref_image_1": None, "ref_image_2": "c"}
        self.assertEqual(self.DH._autogrow_list(m), ["a", "c"])
        self.assertEqual(self.DH._autogrow_list(None), [])

    def test_out_prefix_splits_folder_and_name(self):
        folder, name = self.DH._out_dir_prefix("视频/数字人/口播")
        self.assertTrue(folder.replace("\\", "/").endswith("视频/数字人"))
        self.assertEqual(name, "口播")


class DigitalHumanAnchorTest(unittest.TestCase):
    """锚定 / 音频引导的组装：窗口条件里的 keyframe 必须按开关长出正确的字段。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.W = _load("h3_windows")
        import torch
        cls.torch = torch

    def test_every_window_keeps_image_and_audio(self):
        win = self.W.plan_windows(124, 124, 5)[0]
        audio = self.torch.zeros(1, 32, 2, 7)
        kfs = self._build(win, True, audio)
        self.assertEqual(kfs[0]["resolved_frame_index"], 0)
        self.assertEqual(kfs[0]["latent"], "IMG")
        self.assertIs(kfs[0]["audio_latent"], audio)

    def test_first_frame_only_drops_image_but_keeps_audio(self):
        win = self.W.plan_windows(124, 124, 5)[0]
        audio = self.torch.zeros(1, 32, 2, 7)
        kfs = self._build(win, False, audio)
        self.assertNotIn("latent", kfs[0])
        self.assertIs(kfs[0]["audio_latent"], audio)

    def test_no_audio_guide_leaves_image_only(self):
        win = self.W.plan_windows(124, 124, 5)[0]
        kfs = self._build(win, True, None)
        self.assertEqual(kfs[0]["latent"], "IMG")
        self.assertNotIn("audio_latent", kfs[0])

    def test_tail_guide_overrides_reference_anchor(self):
        """段衔接：上一段尾部 latent 必须顶掉参考图锚定（时间延续优先）。"""
        win = self.W.plan_windows(124, 124, 5)[0]
        kfs = self._build(win, True, None, tail="TAIL")
        self.assertEqual(kfs[0]["latent"], "TAIL")

    def test_tail_guide_keeps_audio_slice(self):
        win = self.W.plan_windows(124, 124, 5)[0]
        audio = self.torch.zeros(1, 32, 2, 7)
        kfs = self._build(win, False, audio, tail="TAIL")
        self.assertEqual(kfs[0]["latent"], "TAIL")
        self.assertIs(kfs[0]["audio_latent"], audio)

    def test_decode_chunk_passes_cleanup_to_decode_av(self):
        """_decode_one_chunk 必须把 sample_decode 透传给 _decode_av（清理开关的落点）。"""
        seen = {}
        orig_av = self.DH._decode_av
        orig_split = self.DH._split_av_latent

        def _spy(vae, audio_vae, samples, sample_decode=None, **kw):
            seen["sd"] = sample_decode
            return self.torch.zeros(2, 4, 4, 3), None

        self.DH._decode_av = _spy
        self.DH._split_av_latent = lambda s: ({"samples": self.torch.zeros(1, 24, 2, 4, 4)},
                                              {"samples": self.torch.zeros(1, 32, 2, 8)})
        fake_lt = types.ModuleType("comfy_extras.nodes_lt")

        class _Concat:
            @staticmethod
            def execute(v, a):
                class _O:
                    args = ({"samples": "x"},)
                return _O()

        fake_lt.LTXVConcatAVLatent = _Concat
        saved = sys.modules.get("comfy_extras.nodes_lt")
        sys.modules["comfy_extras.nodes_lt"] = fake_lt
        try:
            chunk = {"video": (0, 2), "audio": (0, 8), "drop_frames": 0, "keep_frames": 2}
            self.DH._decode_one_chunk(None, None, {"samples": "x"}, chunk,
                                      sample_decode={"decode_cleanup": "卸载显存模型"})
        finally:
            self.DH._decode_av = orig_av
            self.DH._split_av_latent = orig_split
            if saved is None:
                sys.modules.pop("comfy_extras.nodes_lt", None)
            else:
                sys.modules["comfy_extras.nodes_lt"] = saved
        self.assertEqual(seen.get("sd"), {"decode_cleanup": "卸载显存模型"})

    def _build(self, window, keep_img, audio_slice, tail=None, anchor_lat="IMG",
               prompt="p", ref_blocks=None):
        """用假的 _cond_from_parts 调真实的 _build_window_cond（验证 keyframe 组装）。"""
        orig = self.DH._cond_from_parts
        self.DH._cond_from_parts = lambda clip, pr, items, blocks: [["MARK", {"p": pr}]]
        try:
            cond = self.DH._build_window_cond(
                None, prompt, ["item"], ref_blocks or [], window,
                anchor_lat if keep_img else None, keep_img, audio_slice, tail_latent=tail)
        finally:
            self.DH._cond_from_parts = orig
        return cond[0][1]["minimax_keyframes"]


class DefaultPromptTest(unittest.TestCase):
    """默认共用提示词：六段式齐全、前后端逐字一致、空白时兜底。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.src = _read(os.path.join("js", "digital_human.js"))
        cls.py = _read("nodes_digital_human.py")

    def test_prompt_has_all_six_sections(self):
        text = self.DH.DEFAULT_PROMPT
        for name in ("subject_definitions:", "summary:", "retention_analysis:",
                     "detailed_description:", "overall_soundscape:", "non_diegetic_music:"):
            self.assertIn(name, text, name)
        self.assertTrue(text.startswith("[SHOT_START]"))
        self.assertTrue(text.rstrip().endswith("[SHOT_END]"))
        self.assertIn("===H3_PROMPT===", text)

    def test_prompt_is_audio_driven_speech(self):
        """默认提示词必须写清「照音轨自然讲话 + 口型对齐 + 机位固定」，只用 <Picture 1> 的身份。"""
        text = self.DH.DEFAULT_PROMPT
        for needle in ("主讲人", "自然讲话", "口型", "音频", "<Picture 1>", "<Subject 1>",
                       "机位完全固定"):
            self.assertIn(needle, text, needle)
        # 面板窗口复用同一份提示词 → 不许写死镜头编号或时间码
        self.assertNotIn("[Shot 2]", text)
        self.assertIsNone(re.search(r"\d+:\d{2}", text))

    def test_prompt_buttons_on_node_surface(self):
        """提示词框右上角要有「默认文本」「复制文本」两个按钮（橙色边框，深色框里才看得见）。"""
        self.assertIn('mkPromptBtn("默认文本"', self.src)
        self.assertIn('mkPromptBtn("复制文本"', self.src)
        self.assertIn("promptHead.append(btnDefault, btnCopy);", self.src)
        self.assertIn("if (pw) setWidgetValue(pw, DH_DEFAULT_PROMPT);", self.src)
        self.assertIn("navigator.clipboard", self.src)
        # 细橙色描边 + 白色文字（橙色 = 面板勾选框同色 #f59e0b，1px 不厚重）
        self.assertIn("border:1px solid #f59e0b;", self.src)
        self.assertIn('color:var(--jz-text-strong, #f0f0f5);font-size:11px', self.src)
        self.assertNotIn("border:1.5px solid #f59e0b;", self.src)

    def test_js_default_prompt_matches_backend(self):
        """面板里显示的就是后端真正采样的那份 —— 两份必须逐字一致。"""
        m = re.search(r"const DH_DEFAULT_PROMPT = \[(.*?)\]\.join\(\"\\n\"\);", self.src, re.S)
        self.assertIsNotNone(m, "DH_DEFAULT_PROMPT 不见了")
        js_raw = re.sub(r'\s*\+\s*(?=")', "", m.group(1))   # 去掉续行用的 +
        js = re.sub(r"[\"\s,]", "", js_raw)
        py = re.sub(r"\s", "", self.DH.DEFAULT_PROMPT)
        self.assertEqual(js, py, "面板默认提示词与后端 DEFAULT_PROMPT 不一致")

    def test_widget_default_and_blank_fallback(self):
        """widget 默认值直接给这份提示词；老工作流存空串时前后端都要兜底。"""
        self.assertIn('default=DEFAULT_PROMPT, display_name="共用提示词"', self.py)
        self.assertIn('base_prompt = (prompt or "").strip() or DEFAULT_PROMPT', self.py)
        self.assertIn("if (pw && !String(pw.value ?? \"\").trim()) setWidgetValue(pw, DH_DEFAULT_PROMPT);",
                      self.src)


class SaveSegmentsTest(unittest.TestCase):
    """💾「保存分段视频」：默认关、勾上才额外落一份到 <保存目录>/<视频名称>_分段/。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.src = _read(os.path.join("js", "digital_human.js"))
        cls.py = _read("nodes_digital_human.py")
        cls.am = _read(os.path.join("js", "asset_manager.js"))

    def test_default_is_off(self):
        self.assertFalse(self.DH._DH_DEFAULTS["save"]["segments"])
        cfg = self.DH._parse_dh_settings("")
        self.assertIs(cfg["save"]["segments"], False)
        self.assertIn("segments: false", self.src)

    def test_parse_reads_checkbox(self):
        cfg = self.DH._parse_dh_settings('{"save": {"segments": true}}')
        self.assertIs(cfg["save"]["segments"], True)
        # 脏值 / 缺组 一律回退 false
        self.assertIs(self.DH._parse_dh_settings('{"save": "x"}')["save"]["segments"], False)
        self.assertIs(self.DH._parse_dh_settings('{"save": {}}')["save"]["segments"], False)

    def test_execute_copies_each_segment(self):
        """勾上时每段落盘后复制一份到 分段/ 子目录，且复制失败不影响成片。"""
        self.assertIn('seg_dir = os.path.join(out_dir, f"{story}_分段") if save_segments else None', self.py)
        self.assertIn("shutil.copy2(path, dst)", self.py)
        self.assertIn("分段副本保存失败", self.py)
        # 纯复制，不许为此再编码一次
        self.assertNotIn("_save_segment_mp4(\n                    image, audio_out, seg_dir", self.py)

    def test_panel_exposes_checkbox_via_shared_hook(self):
        """勾选项挂在共用「💾 生成视频管理」面板的附加位上（不复制整块面板）。"""
        self.assertIn("export function registerVideoManagerExtra", self.am)
        self.assertIn("VIDEO_MANAGER_EXTRAS.get(node?.type)", self.am)
        self.assertIn("registerVideoManagerExtra(NODE_TYPE", self.src)
        self.assertIn("保存分段视频", self.src)
        self.assertIn("settings.save || (settings.save = { segments: false })", self.src)
        # prune 必须保留 save 组，否则保存后勾选会丢
        self.assertIn("out.save[k] = !!s.save?.[k];", self.src)


class CrossSegModeTest(unittest.TestCase):
    """段间采样方式：默认「整片一次混合」，可选「逐段因果衔接」。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        if cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.src = _read(os.path.join("js", "digital_human.js"))
        cls.py = _read("nodes_digital_human.py")

    def test_default_is_one_shot_mix(self):
        self.assertEqual(self.DH.CROSS_MIX, "整片一次混合")
        self.assertEqual(self.DH.CROSS_SEQ, "逐段因果衔接")
        self.assertEqual(self.DH._DH_DEFAULTS["gen_params"]["cross_seg"], self.DH.CROSS_MIX)
        cfg = self.DH._parse_dh_settings("")
        self.assertEqual(cfg["gen_params"]["cross_seg"], self.DH.CROSS_MIX)
        self.assertIn("cross_seg: CROSS_MIX", self.src)

    def test_parse_reads_switch_and_rejects_junk(self):
        cfg = self.DH._parse_dh_settings('{"gen_params": {"cross_seg": "逐段因果衔接"}}')
        self.assertEqual(cfg["gen_params"]["cross_seg"], self.DH.CROSS_SEQ)
        cfg = self.DH._parse_dh_settings('{"gen_params": {"cross_seg": "瞎写的"}}')
        self.assertEqual(cfg["gen_params"]["cross_seg"], self.DH.CROSS_MIX)

    def test_mix_mode_keeps_whole_take_in_one_batch(self):
        """整片一次混合：30 秒必须只分 1 批（窗口在批内混合），不再逐段切。"""
        A = self.DH.align_frame_count
        total = A(30 * 24)
        cap = self.DH._long_take_cap_frames(
            480, 864, free_bytes=24 * 1024 ** 3, model_bytes=12 * 1024 ** 3)
        plan = self.DH._plan_batches(total, cap, self.DH.BATCH_OVERLAP)
        self.assertEqual(plan, [(0, total, 0, total)])

    def test_seq_mode_uses_one_window_per_batch(self):
        """逐段因果衔接：每批 = 一个窗口（分段时长）。"""
        py = self.py
        self.assertIn("if gp[\"cross_seg\"] == CROSS_SEQ:", py)
        self.assertIn("chunk = max(SEG_FRAMES_MIN, min(int(win_frames), int(long_cap)))", py)
        self.assertIn("chunk = int(long_cap)", py)
        self.assertIn("plan = _plan_batches(total, chunk, seam_overlap)", py)

    def test_panel_exposes_switch(self):
        self.assertIn("const CROSS_MODES = [", self.src)
        self.assertIn("c.append(field(\"采样衔接\", crossRow));", self.src)
        self.assertIn('makeSectionTitle("段间采样方式")', self.src)
        # 方案行要能看出当前用的是哪种
        self.assertIn('gp.cross_seg === CROSS_SEQ ? "逐段衔接" : "整片混合"', self.src)


if __name__ == "__main__":
    unittest.main()

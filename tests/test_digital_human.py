"""JZL 数字人节点（nodes_digital_human.py）的纯逻辑测试。

不跑采样：只验证「不接 GPU 也能错」的那些常量与纯函数 —— 画布计算、音频切片、
音频 latent 长度、以及「音频锁死 / 窗口混合」这两条关键约定没有被改坏。
"""

import importlib
import importlib.util
import json
import os
import re
import shutil
import sys
import types
import unittest

shutil_which = shutil.which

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
        """原生 <audio> 有 ~54px 最小高度，写死固定高度会只剩一截。"""
        self.assertIn('audioEl.style.cssText = "width:100%;display:block;flex:0 0 auto;min-height:32px;"', self.src)
        m = re.search(r"audioEl\.style\.cssText = \"([^\"]*)\"", self.src)
        self.assertIsNotNone(m)
        self.assertIsNone(re.search(r"(^|;)\s*height:", m.group(1)), "audio 不能写死 height")

    def test_panel_fills_node_with_one_growing_box(self):
        """面板撑满节点；只有「提示词框 / 分段框」flex:1 撑到下边栏，状态行固定高。"""
        self.assertIn('getHeight: () => "100%"', self.src)
        self.assertIn('"height:100%", "min-height:0"', self.src)
        self.assertEqual(self.src.count('"flex:1 1 auto;min-height:96px;overflow:hidden;"'), 2)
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
        self.assertIn('"grid-auto-rows:minmax(56px, max-content)"', self.src)
        self.assertIn('"flex:1 1 auto", "min-height:0", "max-height:100%",', self.src)
        self.assertIn('"overflow-y:auto", "overflow-x:hidden", "overscroll-behavior:contain"', self.src)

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

    def test_user_segment_is_never_stretched_or_padded(self):
        """用户只填第 1 段 5 秒：就只生成这一段，不偷偷补段，也不撑大。"""
        total = self.DH.align_frame_count(4325)
        plan = self.DH._normalize_segments([{"frames": 120, "prompt": "开场", "ref": 2}],
                                           total, self.DH.BATCH_OVERLAP, "共用", 1)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][3], 124)              # 5.17s，没被撑到 15 秒
        self.assertEqual(plan[0][4], "开场")
        self.assertEqual(plan[0][5], 2)
        self.assertLessEqual(sum(p[3] for p in plan), total)

    def test_oversized_segment_is_clamped_not_split(self):
        """单段填 60 秒（超模型上限）：只吸附到单段上限，不拆段（拆段=二次切割）。"""
        total = self.DH.align_frame_count(4325)
        plan = self.DH._normalize_segments(
            [{"frames": 1440, "prompt": "跳舞", "ref": 3}], total,
            self.DH.BATCH_OVERLAP, "共用", 1)
        self.assertEqual(len(plan), 1, "卡片时长不许被拆成多段")
        self.assertEqual(plan[0][3], self.DH._seg_out_limits(0, self.DH.BATCH_OVERLAP)[1])
        self.assertEqual(plan[0][4], "跳舞")
        self.assertEqual(plan[0][5], 3)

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

    def test_auto_segments_tile_the_whole_audio(self):
        """没有卡片（自动切）时：段与段首尾相接、不重不漏，正好铺满整条音频。"""
        A = self.DH.align_frame_count
        for total in [A(t) for t in (365, 725, 1445, 4340)]:
            plan = self.DH._normalize_segments([], total, self.DH.BATCH_OVERLAP, "base", 1)
            self.assertEqual(sum(p[3] for p in plan), total, total)
            pos = 0
            for p in plan:
                self.assertEqual(p[0], pos, total)
                self.assertEqual(p[1] % 17, 5, total)
                self.assertLessEqual(p[3], self.DH._seg_out_limits(len(plan) - 1, self.DH.BATCH_OVERLAP)[1] + 17)
                pos += p[3]

    def test_card_plan_is_contiguous_and_within_limits(self):
        """有卡片时：首尾相接、每段都不超单段上限、总长不超过音频。"""
        A = self.DH.align_frame_count
        for total in [A(t) for t in (365, 725, 1445, 4340)]:
            for sizes in ((300,), (300, 300), (500, 200, 200), (124, 124, 124), (17, 17, 17)):
                specs = [{"frames": f, "prompt": f"p{i}", "ref": 1} for i, f in enumerate(sizes)]
                plan = self.DH._normalize_segments(specs, total, self.DH.BATCH_OVERLAP, "base", 1)
                self.assertLessEqual(sum(p[3] for p in plan), total, (total, sizes))
                self.assertGreater(len(plan), 0, (total, sizes))
                pos = 0
                for i, p in enumerate(plan):
                    self.assertEqual(p[0], pos, (total, sizes))
                    self.assertEqual(p[1] % 17, 5, (total, sizes))
                    self.assertLessEqual(p[3], max(self.DH._seg_out_limits(i, self.DH.BATCH_OVERLAP)), (total, sizes))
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
        for needle in ("讲话或演唱", "口型", "音频", "<Picture 1>", "<Subject 1>",
                       "机位"):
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


class SegmentCloneTest(unittest.TestCase):
    """「数字人（分段）」= 「口播 / MV」的独立复刻版：改它不会影响正式节点。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.DH is None or cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.orig_py = _read("nodes_digital_human.py")
        cls.seg_py = _read("nodes_digital_human_segment.py")
        cls.orig_js = _read(os.path.join("js", "digital_human.js"))
        cls.seg_js = _read(os.path.join("js", "digital_human_segment.js"))
        cls.init_src = _read("__init__.py")

    def test_registered_as_its_own_node(self):
        self.assertIn('(".nodes_digital_human_segment", ("JZL_MiniMaxDigitalHumanSegment",))',
                      self.init_src)
        self.assertIn('("JZL_MiniMaxDigitalHumanSegment", "JZL - 🧑‍🎤 MiniMax-H3 数字人（分段）")',
                      self.init_src)
        # 原节点注册项必须原样保留
        self.assertIn('(".nodes_digital_human", ("JZL_MiniMaxDigitalHuman",))', self.init_src)

    def test_identity_is_distinct(self):
        self.assertEqual(self.SEG.TAG, "数字人分段")
        self.assertNotEqual(self.SEG.TAG, self.DH.TAG)
        self.assertNotEqual(self.SEG.DEFAULT_OUT_PREFIX, self.DH.DEFAULT_OUT_PREFIX)
        schema = self.SEG.JZL_MiniMaxDigitalHumanSegment.define_schema()
        self.assertEqual(schema.node_id, "JZL_MiniMaxDigitalHumanSegment")
        self.assertIn("（分段）", schema.display_name)
        # 原节点的类/前缀不能被改动
        self.assertEqual(self.DH.TAG, "数字人")
        self.assertEqual(self.DH.JZL_MiniMaxDigitalHuman.define_schema().node_id,
                         "JZL_MiniMaxDigitalHuman")

    def test_frontend_registers_separately(self):
        self.assertIn('const NODE_TYPE = "JZL_MiniMaxDigitalHumanSegment";', self.seg_js)
        self.assertIn('const PANEL_WIDGET = "jzl_dh_seg_panel";', self.seg_js)
        self.assertIn('name: "JZL.DigitalHumanSegment.Panel"', self.seg_js)
        # 原前端保持不变
        self.assertIn('const NODE_TYPE = "JZL_MiniMaxDigitalHuman";', self.orig_js)
        self.assertIn('name: "JZL.DigitalHuman.Panel"', self.orig_js)

    def test_clone_is_self_contained(self):
        """复刻版必须自带完整实现（提示词/默认配置/采样常量），不依赖原模块的符号。"""
        for name in ("DEFAULT_PROMPT", "_DH_DEFAULTS", "BATCH_OVERLAP",
                     "LONG_TAKE_FRAMES_MAX", "BATCH_FRAMES_MAX"):
            self.assertTrue(hasattr(self.SEG, name), name)
        self.assertIn("===H3_PROMPT===", self.SEG.DEFAULT_PROMPT)
        for needle in ("subject_definitions:", "summary:", "retention_analysis:",
                       "detailed_description:", "overall_soundscape:", "non_diegetic_music:"):
            self.assertIn(needle, self.SEG.DEFAULT_PROMPT, needle)
        # 前端同样自带一份默认提示词（可独立改动）
        self.assertIn("const DH_DEFAULT_PROMPT = [", self.seg_js)
        self.assertIn('makeSectionTitle("段间采样方式")', self.seg_js)

    def test_clone_does_not_import_the_original_module(self):
        """独立复刻：后端不许 import 原模块，否则改一个会牵连另一个。"""
        self.assertNotIn("nodes_digital_human import", self.seg_py)
        self.assertNotIn("from .nodes_digital_human", self.seg_py)


class SegmentCardTest(unittest.TestCase):
    """分段节点专属：卡片时长 4~20 秒、锚定图删除、首尾帧图、三段式提示词。"""

    @classmethod
    def setUpClass(cls):
        cls.DH = _load("nodes_digital_human")
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.DH is None or cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))
        cls.py = _read("nodes_digital_human_segment.py")

    def test_card_limits_are_4_to_20_seconds(self):
        """卡片时长恒在 4~20 秒（第 0 段 ≡5 mod 17，其余 ≡0 mod 17）。"""
        self.assertEqual(self.SEG.SEG_CARD_MIN_SECONDS, 4.0)
        self.assertEqual(self.SEG.SEG_CARD_MAX_SECONDS, 20.0)
        lo0, hi0 = self.SEG._seg_out_limits(0, 22)
        lo1, hi1 = self.SEG._seg_out_limits(1, 22)
        self.assertEqual((lo0 % 17, hi0 % 17), (5, 5))
        self.assertEqual((lo1 % 17, hi1 % 17), (0, 0))
        for lo in (lo0, lo1):
            self.assertGreaterEqual(lo / 24.0, 4.0, lo)
            self.assertLess(lo / 24.0, 4.0 + 1.0, lo)
        for hi in (hi0, hi1):
            self.assertLessEqual(hi / 24.0, 20.0, hi)
            self.assertGreater(hi / 24.0, 19.0, hi)

    def test_snap_out_clamps_into_range(self):
        lo0, hi0 = self.SEG._seg_out_limits(0, 22)
        lo1, hi1 = self.SEG._seg_out_limits(1, 22)
        self.assertEqual(self.SEG._snap_out(1, 0, 22), lo0)          # 1 帧 → 抬到下限
        self.assertEqual(self.SEG._snap_out(9999, 0, 22), hi0)       # 超长 → 压到上限
        self.assertEqual(self.SEG._snap_out(1, 1, 22), lo1)
        self.assertEqual(self.SEG._snap_out(9999, 1, 22), hi1)
        self.assertEqual(self.SEG._snap_out(124, 0, 22), 124)

    def test_js_has_matching_card_limits(self):
        self.assertIn("const CARD_MIN_SEC = 4;", self.js)
        self.assertIn("const CARD_MAX_SEC = 20;", self.js)
        self.assertIn("function cardLimits(index)", self.js)
        # 秒数显示两位小数
        self.assertIn("toFixed(2)", self.js)

    def test_anchor_removed_from_cards(self):
        """卡片编辑窗里不许再有「锚定图」下拉；图片槽位只剩一张「参考图」。"""
        self.assertNotIn("const rowRef = mkRow(\"锚定图\")", self.js)
        self.assertNotIn("selRef", self.js)
        self.assertIn("function refImageCard(path, onChanged)", self.js)
        self.assertIn('"参考图"', self.js)
        # 尾帧图已从界面移除
        self.assertNotIn('frameImageCard(node, "尾帧图"', self.js)
        self.assertNotIn('mkArea("尾帧图', self.js)

    def test_editor_has_autosave_and_zoom_rows(self):
        """卡片编辑窗底部要有自动保存 + 字号 A−/A+ + 界面 −/+（与设置弹窗同款）。"""
        self.assertIn("const autoRow = el(\"label\"", self.js)
        self.assertIn('el("span", "", "自动保存")', self.js)
        self.assertIn("const zoomRow = jzlBuildZoomRow(dialog);", self.js)
        self.assertIn("const uiRow = jzlBuildUIRow(dialog);", self.js)
        self.assertIn("jzlBindUIWheel(dialog);", self.js)
        # 共用控件必须是导出的
        am = _read(os.path.join("js", "asset_manager.js"))
        self.assertIn("export function jzlBuildZoomRow(", am)
        self.assertIn("export function jzlBuildUIRow(", am)

    def test_prompt_autosaves_immediately(self):
        """提示词改成自动保存：改动即写回 segment_settings（不再依赖点保存）。"""
        self.assertIn("function scheduleSave()", self.js)
        self.assertIn("if (!segAutoSaveOn()) return;", self.js)
        self.assertIn("saveTimer = setTimeout(commit, 350);", self.js)
        self.assertIn("flushSave()", self.js)

    def test_reference_image_survives_segment_rebuild(self):
        """ensureAutoSegments 重建段数组时必须保留参考图（否则一改音频图就丢）。"""
        self.assertIn('first: cur[i]?.first ?? "",', self.js)
        self.assertIn('last: cur[i]?.last ?? "",', self.js)

    def test_three_areas_fill_with_2_3_1(self):
        """三个提示词框铺满剩余高度，比例严格 2:3:1（标签做成框内角标，不占高度）。"""
        self.assertIn('mkArea("上框：subject_definitions', self.js)
        self.assertIn("sec0.top, 2)", self.js)
        self.assertIn("sec0.mid, 3)", self.js)
        self.assertIn("sec0.bottom, 1)", self.js)
        self.assertIn("position:relative;display:flex;", self.js)
        self.assertIn("padding:16px 8px 6px;", self.js)

    def test_seconds_show_two_decimals_and_match_frames(self):
        """时长框固定两位小数，且显示值 = 帧数换算值（步进 17/24=0.70833… 不能写成一长串）。"""
        self.assertIn("const normalizeView = () => {", self.js)
        self.assertIn("inSec.value = secTxt;", self.js)
        self.assertIn('const secTxt = (want / FPS).toFixed(2);', self.js)
        self.assertIn("for (const c of [secCtl.ctl, frameCtl.ctl]) c.addEventListener(\"change\", normalizeView);", self.js)

    def test_full_preview_uses_original_not_thumbnail(self):
        """点缩略图看大图必须走 /jzl/asset_full（原图）；/jzl/asset_preview 只是 256 缩略图。"""
        self.assertIn("function openImageFullView(path)", self.js)
        self.assertIn("/jzl/asset_full?path=", self.js)
        # 缩略图仍然只用 asset_preview
        self.assertIn("/jzl/asset_preview?path=", self.js)
        # 大图分支不能再指向 preview
        m = re.search(r"function openImageFullView\(path\) \{(.*?)\n\}", self.js, re.S)
        self.assertIsNotNone(m, "openImageFullView 不见了")
        self.assertIn("asset_full", m.group(1))
        self.assertNotIn("asset_preview", m.group(1))

    def test_top_row_is_square_image_plus_rows(self):
        """顶部：左边正方形参考图（恒 104×104），右边四行（时长 / 帧数 / 本段音频 / 四个按钮）。"""
        self.assertIn("const TOP_H = 104;", self.js)
        self.assertIn("`flex:0 0 auto;width:${TOP_H}px;height:${TOP_H}px;`", self.js)
        # 图片不许被右侧的长列拉高：顶部行 align-items:flex-start，右列自己往下长
        self.assertIn("display:flex;align-items:flex-start;gap:10px;flex:0 0 auto;", self.js)
        self.assertIn('"flex:1 1 auto;min-width:0;display:flex;flex-direction:column;gap:4px;"', self.js)
        # 音频行夹在「帧数」和「四个按钮」之间
        i_frame = self.js.index("rightCol.appendChild(rowFrame);")
        i_audio = self.js.index("rightCol.appendChild(audioRow);")
        i_btn = self.js.index("rightCol.append(btnRow);")
        self.assertLess(i_frame, i_audio)
        self.assertLess(i_audio, i_btn)

    def test_segments_carry_first_and_last_frames(self):
        segs = self.SEG._parse_segment_settings(
            '{"segments":[{"frames":243,"prompt":"p","ref":1,'
            '"first":"jzl/image/a.png","last":"jzl/image/b.png"}]}')
        self.assertEqual(segs[0]["first"], "jzl/image/a.png")
        self.assertEqual(segs[0]["last"], "jzl/image/b.png")
        plan = self.SEG._normalize_segments(segs, self.SEG.align_frame_count(20 * 24), 22, "共用", 1)
        self.assertEqual(len(plan[0]), 8)
        self.assertEqual(plan[0][6], "jzl/image/a.png")
        self.assertEqual(plan[0][7], "jzl/image/b.png")

    def test_overlong_card_is_clamped_not_split(self):
        """卡片填的帧数超过单段上限 → 只吸附到上限，绝不拆成多段（拆段=二次切割）。"""
        segs = [{"frames": 2000, "prompt": "p", "ref": 1,
                 "first": "a.png", "last": "b.png"}]
        plan = self.SEG._normalize_segments(segs, self.SEG.align_frame_count(2000), 22, "共用", 1)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][3], self.SEG._seg_out_limits(0, 22)[1])
        self.assertEqual(plan[0][6], "a.png")
        self.assertEqual(plan[0][7], "b.png")

    def test_prompt_is_split_into_three_boxes(self):
        """六段式 split 成 上(3段)/中(1段)/下(2段)，且能原样拼回。"""
        self.assertIn("function promptSections(full)", self.js)
        self.assertIn("function joinSections(sec)", self.js)
        self.assertIn('PROMPT_SPLIT_KEYS = ["detailed_description:", "overall_soundscape:"]', self.js)
        for label in ("上框：subject_definitions / summary / retention_analysis",
                      "中框：detailed_description（含 [Shot 1]）",
                      "下框：overall_soundscape / non_diegetic_music"):
            self.assertIn(label, self.js)
        for btn in ("添加口播文本", "添加剧情文本", "导入自定文本", "复制文本内容"):
            self.assertIn(btn, self.js)
        # 旧名字必须彻底消失（否则用户会以为还是「覆盖成默认」）
        self.assertNotIn("默认口播文本", self.js)
        self.assertNotIn("默认剧情文本", self.js)

    def test_window_cond_supports_last_frame_anchor(self):
        """尾帧图走 minimax_keyframes 的第二个 keyframe（窗口内索引）。"""
        self.assertIn("last_latent=None, last_index=0", self.py)
        self.assertIn('keyframes.append({"resolved_frame_index": int(last_index), "latent": last_latent})', self.py)
        self.assertIn("local = int(gen_len) - 1 - int(w.frame_start)", self.py)

    def test_cut_mode_prefers_frame_images_over_ref_anchor(self):
        """有首帧/尾帧图时不再钉参考图（锚定图功能在分镜模式下已删除）。"""
        self.assertIn("use_frames = (first_lat is not None) or (last_lat is not None)", self.py)
        self.assertIn('anchor_lat = None if (not anchor_allowed or use_frames) else _anchor_of(seg_ref, cw, ch)', self.py)
        self.assertIn("win_tail = None if win_first is not None else (tail if i == 0 else None)", self.py)

    def test_cut_mode_uses_card_image_as_picture_1(self):
        """分镜生成：每段用自己卡片的参考图当 <Picture 1>，不用节点端口的 ref_images。"""
        py = self.py
        # 参考块编码支持覆盖图片列表
        self.assertIn("def _encode_refs_at(cw, ch, length, imgs_override=None, prompt=None):", py)
        self.assertIn("ref_images=(imgs if imgs_override is None else imgs_override),", py)
        # 按段取参考块（带缓存 + 回退）
        self.assertIn("def _refs_for_seg(seg_img, cw, ch, length, prompt=None):", py)
        self.assertIn("if specs is None:", py)
        self.assertIn("got = (_encode_refs_at(cw, ch, length, imgs_override=[img], prompt=prompt),", py)
        self.assertIn('"端口图（卡片无图）"', py)
        # 段循环里用按段参考块
        self.assertIn("seg_ref_items, seg_ref_blocks = ref_items, ref_blocks", py)
        self.assertIn("(seg_ref_items, seg_ref_blocks), ref_src = _refs_for_seg(", py)
        self.assertIn("seg_first, width, height, gen_len, prompt=seg_prompt)", py)
        self.assertIn("gen_len, width, height, seg_ref_items, seg_ref_blocks, tag_b,", py)
        # 二采同样按段重编码
        self.assertIn("(ri2, rb2), _src2 = _refs_for_seg(", py)
        self.assertIn("seg_first, sec_w, sec_h, gen_len, prompt=seg_prompt)", py)

    def test_card_image_only_is_enough_in_cut_mode(self):
        """只给卡片图、不接端口图，分镜生成也不能因为「没有参考图」直接报错。"""
        py = self.py
        # 旧的「一进来就 raise」已去掉：画布改以「端口图 → 第一张卡片图」为准
        self.assertNotIn('        if not imgs:\n            raise ValueError("必须接至少 1 张参考图', py)
        self.assertIn('_canvas_ref = imgs[0] if imgs else _first_card_img', py)
        # 分镜生成且没端口图时跳过全局参考块编码
        self.assertIn("if imgs or not cut_mode:", py)
        # 没有端口图时锚定图安全返回 None
        self.assertIn("        def _anchor_of(idx, cw, ch):\n            if not imgs:\n                return None", py)

    def test_each_segment_reports_audio_alignment(self):
        """每段日志都要写出音频 token / 落盘时间，方便核对音画对齐。"""
        self.assertIn("音画对齐：音频 token", self.py)
        self.assertIn('_a0 = int(round((int(pos) - int(head)) * _win.AUDIO_PER_FRAME))', self.py)

    def test_card_subtitle_shows_reference_image(self):
        self.assertIn('const frameTxt = seg.first ? "参考图" : "⚠ 无参考图";', self.js)

    def test_card_editor_hints_about_supporting_role(self):
        """卡片编辑窗要提示：要用配角得把配角也放进这张参考图。"""
        self.assertIn("要用配角：请把配角也放进这张参考图", self.js)
        self.assertIn("并在提示词里保留 <Subject 2> 那一行", self.js)


if __name__ == "__main__":
    unittest.main()


class SegmentAutoCutTest(unittest.TestCase):
    """自动分段：静音切点必须落在模型帧网格上、段长落在给定范围、覆盖整片。"""

    @classmethod
    def setUpClass(cls):
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))
        cls.py = _read("nodes_digital_human_segment.py")
        cls.init = _read("__init__.py")

    def _cuts(self, seconds, min_sec=5.0, max_sec=12.0):
        import torch
        sr = 24000
        total = self.SEG.align_frame_count(int(round(seconds * 24)))
        n = total * (sr // 24)
        # 每 1.2 秒说话、0.4 秒静音交替
        t = torch.arange(n, dtype=torch.float32) / sr
        phase = torch.remainder(t, 1.6)
        wav = torch.where(phase < 1.2, torch.sin(t * 220.0) * 0.5,
                          torch.zeros_like(t)).unsqueeze(0).unsqueeze(0)
        return total, self.SEG.plan_auto_cuts(wav, sr, total, min_sec, max_sec)

    def test_cuts_cover_whole_timeline(self):
        total, cuts = self._cuts(41.0)
        self.assertEqual(cuts[0], 0)
        self.assertEqual(cuts[-1], total)
        self.assertEqual(cuts, sorted(cuts))
        self.assertGreater(len(cuts), 3)

    def test_cuts_snap_to_model_grid(self):
        """切点必须 ≡5 (mod 17)：否则每段落盘帧数对不上，音画会整体漂移。"""
        total, cuts = self._cuts(41.0)
        for c in cuts[1:-1]:
            self.assertEqual(c % 17, 5, c)

    def test_segment_lengths_respect_range(self):
        total, cuts = self._cuts(60.0, 5.0, 12.0)
        for a, b in zip(cuts, cuts[1:]):
            sec = (b - a) / 24.0
            self.assertGreaterEqual(sec, 4.0, (a, b))
            self.assertLessEqual(sec, 20.0, (a, b))

    def test_short_audio_is_single_segment(self):
        total, cuts = self._cuts(3.0)
        self.assertEqual(cuts, [0, total])

    def test_silence_midpoints_prefer_pauses(self):
        rms = [0.0] * 10 + [1.0] * 20 + [0.0] * 10 + [1.0] * 20
        mids = self.SEG._silence_midpoints(rms)
        self.assertTrue(any(15 <= m <= 35 for m in mids), mids)

    def test_settings_defaults_exist(self):
        d = self.SEG._DH_DEFAULTS["gen_params"]
        self.assertIn("auto_cut", d)
        self.assertFalse(d["auto_cut"])
        self.assertEqual((d["auto_cut_min"], d["auto_cut_max"]), (5.0, 12.0))
        self.assertIn("auto_cut: false,", self.js)
        self.assertIn("auto_cut_min: 5.0,", self.js)
        self.assertIn("auto_cut_max: 12.0,", self.js)

    def test_route_and_frontend_wiring(self):
        self.assertIn('@PromptServer.instance.routes.post("/jzl/dh_auto_cuts")', self.init)
        self.assertIn("def jzl_dh_auto_cuts(request):", self.init)
        self.assertIn("plan_auto_cuts(", self.init)
        self.assertIn('api.fetchApi("/jzl/dh_auto_cuts"', self.js)
        self.assertIn("function applyAutoCuts(node)", self.js)
        self.assertIn("function scheduleAutoCuts(node)", self.js)
        # 自动分段开启时不再按「每段时长」硬排卡片
        self.assertIn("if ((gp.mode || MODE_LONG) === MODE_CUT && gp.auto_cut) {", self.js)

    def test_execute_uses_plan_auto_cuts_in_cut_mode(self):
        self.assertIn("if gp[\"auto_cut\"]:", self.py)
        self.assertIn("cuts = plan_auto_cuts(wf, sr, total, _lo, _hi, overlap=seam_overlap)", self.py)
        self.assertIn("auto_specs.append({", self.py)


class SegmentStoryPromptTest(unittest.TestCase):
    """剧情版默认提示词：前端常量与后端常量必须逐字一致。"""

    @classmethod
    def setUpClass(cls):
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))

    def _js_const(self, name):
        head = "const %s = [" % name
        i = self.js.index(head)
        j = self.js.index('].join("\\n");', i)
        body = self.js[i + len(head):j]
        lines = [json.loads(m) for m in re.findall(r'^\s*(".*"),$', body, re.M)]
        self.assertTrue(lines, f"{name} 里没解析出任何行")
        return "\n".join(lines)

    def test_story_prompt_matches_backend(self):
        js_text = self._js_const("DH_DEFAULT_PROMPT_STORY")
        self.assertEqual(js_text, self.SEG.DEFAULT_PROMPT_STORY)

    def test_story_prompt_is_bgm_only(self):
        txt = self.SEG.DEFAULT_PROMPT_STORY
        self.assertIn("背景音乐", txt)
        self.assertIn("[SHOT_START]", txt)
        self.assertTrue(txt.rstrip().endswith("[SHOT_END]"))
        self.assertIn("===H3_PROMPT===", txt)
        # 六段式一个都不能少（少一段 UI 的上/中/下切分就会错位）
        for key in ("subject_definitions:", "summary:", "retention_analysis:",
                    "detailed_description:", "overall_soundscape:", "non_diegetic_music:"):
            self.assertIn(key, txt)
        # C 线规范：只有一套 [Shot 1]、无时间码、无负向表述
        self.assertEqual(txt.count("[Shot 1]"), 1)
        self.assertNotIn("[Shot 1] 在画面场景中", txt)      # 不许留残句的第二套 Shot
        for bad in ("不要", "禁止", "不能", "不得"):
            self.assertNotIn(bad, txt, bad)
        # 三个切分点各只出现一次
        lines = [ln.strip() for ln in txt.splitlines()]
        for key in ("detailed_description:", "overall_soundscape:"):
            self.assertEqual(sum(1 for ln in lines if ln.startswith(key)), 1, key)

    def test_story_prompt_is_a_fill_in_template(self):
        """前 3 段是通用骨架，剧情全部落在 detailed_description 的填空里。"""
        txt = self.SEG.DEFAULT_PROMPT_STORY
        head, _, tail = txt.partition("detailed_description:")
        body = tail.partition("overall_soundscape:")[0]
        # 填空都在 detailed_description 段里（subject_definitions 只留「描述/剧情」提示语）
        self.assertGreaterEqual(body.count("（填写"), 2)
        self.assertIn("（在此填写", body)
        self.assertIn("（填写主角剧情走向", body)
        self.assertIn("（填写配角剧情走向", body)
        # 主角 + 配角都来自同一张参考图；配角行必须写明「没有配角时删除」
        self.assertIn("<Subject 1>", txt)
        self.assertIn("<Subject 2>", txt)
        self.assertIn("没有配角时删除本行", txt)
        self.assertNotIn("<Picture 2>", txt)

    def test_talk_prompt_covers_speaking_and_singing(self):
        """口播模板同时覆盖「讲话」与「演唱」，且只锁一张参考图。"""
        txt = self.SEG.DEFAULT_PROMPT
        self.assertIn("讲话或演唱", txt)
        self.assertIn("<Picture 1>", txt)
        self.assertNotIn("<Picture 2>", txt)
        self.assertEqual(txt.count("[Shot 1]"), 1)
        self.assertNotIn("[Shot 2]", txt)
        for bad in ("不要", "禁止", "不能", "不得"):
            self.assertNotIn(bad, txt, bad)
        self.assertIn("non_diegetic_music: N/A", txt)

    def test_story_button_fills_story_prompt(self):
        self.assertIn("fillAll(DH_DEFAULT_PROMPT_STORY);", self.js)
        self.assertNotIn("暂时与口播文本相同", self.js)


class SegmentCardAudioTest(unittest.TestCase):
    """卡片里的「本段音频」：起点自动扣掉前面各段，时长步长跟帧数网格，可试听。"""

    @classmethod
    def setUpClass(cls):
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))

    def test_audio_row_is_built_by_its_own_builder(self):
        self.assertIn("function buildSegAudio(opts)", self.js)
        self.assertIn("function segAudioPeaks(name)", self.js)
        self.assertIn("const audioRow = buildSegAudio({", self.js)
        # 波形来自后端 peaks 接口，试听走 /view（input 目录里的源文件）
        self.assertIn('api.apiURL("/jzl/audio_waveform")', self.js)
        self.assertIn('new URLSearchParams({ filename: name, type: "input" })', self.js)

    def test_audio_start_deducts_previous_segments(self):
        """第 N 段起点 = 节点「开始时间」+ 前面各段帧数/24；不再单独给「开始时间」。"""
        self.assertIn("const startOfSeg = (i) => {", self.js)
        self.assertIn('let t = Math.max(0, Number((sw && readWidgetValue(sw)) || 0) || 0);', self.js)
        self.assertIn("t += (Number(list[j].frames) || 0) / FPS;", self.js)
        self.assertIn("const s0 = startOfSeg(index);", self.js)
        # 已扣除的部分要显示出来
        self.assertIn("已扣除前面", self.js)

    def test_audio_duration_step_follows_frame_grid(self):
        """音频时长不接受 0.01s 自由步长：步长 = 17/24，避免与 5+17k 网格打架报错。"""
        i0 = self.js.index("function buildSegAudio(opts) {")
        body = self.js[i0:self.js.index("\nfunction openSegmentEditor", i0)]
        self.assertIn("step: GROUP / FPS", body)
        self.assertNotIn("0.01", body)

    def test_audio_row_only_has_duration_and_play(self):
        """音频区只保留「音频时长」+ 试听；没有第二个「开始时间」输入。"""
        i0 = self.js.index("function buildSegAudio(opts) {")
        body = self.js[i0:self.js.index("\nfunction openSegmentEditor", i0)]
        # 只有一个输入（音频时长）；没有第二个「开始时间」控件
        self.assertEqual(body.count("stepperControl("), 1, "音频行只能有一个输入")
        self.assertNotIn('"开始时间"', body)
        self.assertIn('"▶ 试听"', body)

    def test_playback_stops_at_segment_end(self):
        self.assertIn("if (e > s && st.audio.currentTime >= e - 0.02) {", self.js)
        self.assertIn("st.audio.pause();", self.js)
        # 关窗必须停掉试听（音频元素不在 DOM 里，不主动停会一直响）
        self.assertIn("closeEditor._stop = () => { try { st.audio?.pause(); } catch (_) {} };", self.js)
        self.assertIn("try { closeEditor._stop?.(); } catch (_) {}", self.js)

    def test_three_fields_stay_in_sync(self):
        """时长 / 帧数 / 音频时长 共用一个读写入口，打开时先归一。"""
        self.assertIn("function applySec(v)", self.js)
        self.assertIn("function applyFrames(v)", self.js)
        self.assertIn("}, (v) => applySec(v));", self.js)
        self.assertIn("}, (v) => applyFrames(v));", self.js)
        self.assertIn("    normalizeView();", self.js)


class SegmentRefImageOptionalTest(unittest.TestCase):
    """「分镜生成」不用端口参考图 → ref_image_* 必须是可选输入，
    否则排队时就被「Required input is missing: ref_image_0」拦下来（校验早于 execute）。"""

    @classmethod
    def setUpClass(cls):
        cls.SEG = _load("nodes_digital_human_segment")
        cls.DH = _load("nodes_digital_human")
        if cls.SEG is None or cls.DH is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")

    @staticmethod
    def _template_min(cls):
        inputs = cls.define_schema().inputs
        items = inputs.values() if isinstance(inputs, dict) else inputs
        for inp in items:
            if getattr(inp, "id", "") == "ref_images":
                return inp.template.min
        raise AssertionError("ref_images 输入不见了")

    def test_segment_ref_images_are_optional(self):
        """min=0 → ref_image_0..N 全部 optional，不接端口图也能排队。"""
        self.assertEqual(self._template_min(self.SEG.JZL_MiniMaxDigitalHumanSegment), 0)

    def test_formal_node_matches_segment_node(self):
        """两个节点代码完全一致：正式节点的参考图同样全部可选。"""
        self.assertEqual(self._template_min(self.DH.JZL_MiniMaxDigitalHuman), 0)
        self.assertEqual(self._template_min(self.DH.JZL_MiniMaxDigitalHuman),
                         self._template_min(self.SEG.JZL_MiniMaxDigitalHumanSegment))

    def test_execute_tolerates_no_ref_images(self):
        py = _read("nodes_digital_human_segment.py")
        self.assertIn('duration_display="", ref_images=None) -> io.NodeOutput:', py)
        self.assertIn("imgs = _autogrow_list(ref_images)", py)

    def test_video_and_ref_audio_ports_removed(self):
        """分段节点不再有「参考视频帧 / 参考音频」端口（用不到 <Video N>/<Audio N>）。"""
        inputs = self.SEG.JZL_MiniMaxDigitalHumanSegment.define_schema().inputs
        ids = list(inputs.keys()) if isinstance(inputs, dict) else [i.id for i in inputs]
        self.assertIn("ref_images", ids)
        self.assertNotIn("ref_videos", ids)
        self.assertNotIn("ref_audios", ids)
        py = _read("nodes_digital_human_segment.py")
        self.assertNotIn('io.Autogrow.Input("ref_videos"', py)
        self.assertNotIn('io.Autogrow.Input("ref_audios"', py)
        self.assertNotIn("REF_VIDEO_MAX", py)
        self.assertNotIn("REF_AUDIO_MAX", py)

    def test_formal_node_has_no_video_or_audio_ports(self):
        """正式节点也和分段节点一样：只有 ref_images，没有参考视频 / 参考音频端口。"""
        inputs = self.DH.JZL_MiniMaxDigitalHuman.define_schema().inputs
        ids = list(inputs.keys()) if isinstance(inputs, dict) else [i.id for i in inputs]
        self.assertIn("ref_images", ids)
        self.assertNotIn("ref_videos", ids)
        self.assertNotIn("ref_audios", ids)
        seg_inputs = self.SEG.JZL_MiniMaxDigitalHumanSegment.define_schema().inputs
        seg_ids = list(seg_inputs.keys()) if isinstance(seg_inputs, dict) else [i.id for i in seg_inputs]
        self.assertEqual(ids, seg_ids, "两个节点的输入端口必须完全一致")


class SegmentRefSlotOrderTest(unittest.TestCase):
    """参考图端口必须排在 widget 型输入之前（否则会掉到节点最底下）。"""

    @classmethod
    def setUpClass(cls):
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))

    def test_helper_exists(self):
        self.assertIn("function ensureRefSlotOrder(node) {", self.js)
        self.assertIn("function scheduleRefSlotOrder(node) {", self.js)
        # 只按「是不是 widget 型输入」分区：真端口（含后端的 optional 端口）全部排在 widget 之前
        self.assertIn("const isWidget = (i) => !!(i && (i.widget || i.isWidgetInputSlot));", self.js)
        self.assertIn("const next = plain.concat(refRoot, refs, widgets);", self.js)
        # 挪完必须重排 slot 序号，并把连线的 target_slot 一起改，否则连线会错位
        self.assertIn("try { i.slot = k; } catch (_) {}", self.js)
        self.assertIn("try { l.target_slot = k; } catch (_) {}", self.js)

    def test_hooked_on_create_configure_and_connect(self):
        """autogrow 槽位是异步长出来的：创建/载入/连线三处都要重排。"""
        self.assertEqual(self.js.count("scheduleRefSlotOrder("), 4)  # 定义 1 + 三处调用
        self.assertIn("try { scheduleRefSlotOrder(this); } catch (_) {}", self.js)
        self.assertIn("nodeType.prototype.onConnectionsChange = function () {", self.js)

    def test_does_not_reorder_other_inputs(self):
        """只搬 ref_images.*，model/clip/vae/audio 等顺序必须原样。"""
        self.assertIn('const isRefChild = (i) => !!i && String(i.name || "").startsWith("ref_images.");', self.js)
        self.assertIn("const plain = ins.filter((i) => !isWidget(i) && !isRefRoot(i) && !isRefChild(i));", self.js)


class SegmentPanelHeightTest(unittest.TestCase):
    """节点太矮时面板不能溢出节点；卡片多了必须有内部滚动条。"""

    @classmethod
    def setUpClass(cls):
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))

    def test_panel_root_never_scrolls(self):
        """整块面板不许出滚动条：只允许提示词框 / 卡片区内部滚。"""
        m = re.search(r"function buildNodePanel\(node\) \{(.*?)\n    const grid = ", self.js, re.S)
        self.assertIsNotNone(m, "buildNodePanel 不见了")
        head = m.group(1)
        self.assertIn('"overflow:hidden",', head)
        self.assertNotIn("overflow-y:auto", head)

    def test_node_has_min_size(self):
        """节点最小 500 × 800：撑到这个尺寸面板才放得下，不需要整界面滚动。"""
        self.assertIn("const MIN_NODE_W = 500;", self.js)
        self.assertIn("const MIN_NODE_H = 800;", self.js)
        self.assertIn("function clampNodeSize(node) {", self.js)
        self.assertIn("const w = Math.max(MIN_NODE_W, Math.round(Number(cur[0]) || 0));", self.js)
        self.assertIn("const h = Math.max(MIN_NODE_H, Math.round(Number(cur[1]) || 0));", self.js)
        # 创建 / 拖动缩放 / 载入旧工作流 三处都要顶回下限
        self.assertIn("clampNodeSize(node);", self.js)
        self.assertIn("nodeType.prototype.onResize = function () {", self.js)
        self.assertIn("try { clampNodeSize(this); } catch (_) {}", self.js)

    def test_boxes_have_min_height(self):
        """提示词框 / 分段框都有最低高度 96px（一行卡片 + 标题）。"""
        self.assertEqual(self.js.count('+ "flex:1 1 auto;min-height:96px;overflow:hidden;";'), 2)

    def test_cards_rows_never_compress_below_card_height(self):
        """行高锁 56px：容器变矮只能滚动，不能让卡片互相叠在一起。"""
        self.assertIn('"grid-auto-rows:minmax(56px, max-content)"', self.js)
        self.assertNotIn('"grid-auto-rows:minmax(0, auto)"', self.js)
        self.assertIn('"min-height:56px", "box-sizing:border-box",', self.js)

    def test_cards_area_always_scrollable(self):
        self.assertIn('"flex:1 1 auto", "min-height:0", "max-height:100%",', self.js)
        self.assertIn('"overflow-y:auto", "overflow-x:hidden", "overscroll-behavior:contain",', self.js)

    def test_ancestors_are_clamped(self):
        """DOM widget 外层容器默认 min-height:auto，会被内容撑开 → 必须解掉并压缩网格行。"""
        self.assertIn("function clampPanelAncestors(container) {", self.js)
        self.assertIn('if (!cs || cs.display === "contents") continue;', self.js)
        self.assertIn('e.style.gridTemplateRows = "minmax(0, 1fr)";', self.js)
        self.assertIn("function schedulePanelClamp(container) {", self.js)
        self.assertIn("for (const ms of [0, 80, 300, 1200]) {", self.js)
        self.assertIn("try { schedulePanelClamp(container); } catch (_) {}", self.js)

    def test_audio_block_can_shrink(self):
        """节点矮的时候先压音频区（波形先缩），别把提示词/分段框顶出节点。"""
        self.assertIn('"flex:0 1 auto", "min-height:158px", "display:flex", "flex-direction:column", "gap:5px",', self.js)
        self.assertIn('+ "border-radius:4px;background:#111;cursor:pointer;touch-action:none;";', self.js)
        self.assertIn("flex:0 1 auto;min-height:26px;display:block;", self.js)
        # 「实际时长」行不许抢高度（否则会跟波形抢，波形被压到最低）
        self.assertIn('const durTag = el("div", "flex:0 0 auto;font-size:10px;color:#7fb0ff;text-align:right;"', self.js)


class SegmentCardDrivesLengthTest(unittest.TestCase):
    """分镜生成：段长完全由卡片决定，面板「每段时长」不参与、也不许二次切割。"""

    @classmethod
    def setUpClass(cls):
        cls.SEG = _load("nodes_digital_human_segment")
        if cls.SEG is None:
            raise unittest.SkipTest("需要 ComfyUI 环境（comfy / folder_paths）才能加载")
        cls.py = _read("nodes_digital_human_segment.py")

    def _plan(self, frames, total=736, overlap=22):
        segs = [{"frames": f, "prompt": f"p{i}"} for i, f in enumerate(frames)]
        return self.SEG._normalize_segments(segs, total, overlap, "共用", 1)

    def test_cards_keep_their_own_length(self):
        """三张卡片 238/306/170 → 三段，各段输出帧数就是卡片值（只做 5+17k 吸附）。"""
        plan = self._plan([238, 306, 170])
        self.assertEqual(len(plan), 3)
        self.assertEqual([p[3] for p in plan[:2]], [243, 306])
        self.assertEqual([p[4] for p in plan], ["p0", "p1", "p2"])
        self.assertEqual(sum(p[3] for p in plan), 736)

    def test_last_card_absorbs_audio_remainder(self):
        """卡片总和略短于音频 → 只把最后一张补到音频结尾，前面的卡片一格不动。"""
        plan = self._plan([238, 306, 170])      # 717 → 音频 736
        self.assertEqual([p[3] for p in plan[:2]], [243, 306])
        self.assertEqual(plan[-1][3], 187)
        self.assertEqual(sum(p[3] for p in plan), 736)

    def test_extra_cards_dropped_never_shrink_earlier(self):
        """卡片总长超过音频 → 后面的卡片整张丢弃，绝不回头缩短前面的卡片。"""
        plan = self._plan([238, 464, 464])
        self.assertEqual(len(plan), 2)
        self.assertEqual(plan[0][3], 243)          # 第一张原样
        self.assertLessEqual(sum(p[3] for p in plan), 736)

    def test_no_padding_when_cards_are_short(self):
        """只有两张卡片 → 就生成两段，不会偷偷补默认段。"""
        plan = self._plan([238, 306])
        self.assertEqual(len(plan), 2)
        self.assertEqual([p[4] for p in plan], ["p0", "p1"])

    def test_auto_mode_still_fills_whole_audio(self):
        """没有卡片（自动切）时仍然精确铺满音频。"""
        plan = self.SEG._normalize_segments([], 736, 22, "共用", 1)
        self.assertEqual(sum(p[3] for p in plan), 736)

    def test_window_length_is_the_card_length(self):
        """分镜生成时的窗口长度 = 该卡片段长（不再用面板「每段时长」）。"""
        py = self.py
        self.assertIn("if specs is not None:", py)
        self.assertIn("win_len = int(gen_len)", py)
        self.assertIn("windows_ = _win.plan_windows(int(gen_len), win_len, overlap)", py)
        # 一镜到底仍然用面板的分段时长
        self.assertIn("win_len = int(win_frames)", py)
        # 「每段时长」的日志在分镜生成下要明确写「不参与」
        self.assertIn("每段时长=卡片设置（面板「每段时长」不参与）", py)


class SegmentLinkStabilityTest(unittest.TestCase):
    """连线稳定性：端口重排必须同步 link.target_slot，否则刷新后「图片接口乱窜」。"""

    @classmethod
    def setUpClass(cls):
        cls.js = _read(os.path.join("js", "digital_human_segment.js"))
        cls.js2 = _read(os.path.join("js", "digital_human.js"))

    def test_both_nodes_have_the_same_repair_code(self):
        for needle in ("function ensureRefSlotOrder(",
                       "function saveInputLinkMap(",
                       "function restoreInputLinks(",
                       "function slotLinkMapOf(",
                       "function repairInputLinks(",
                       'const LINK_MAP_KEY = "__jzlLinkOf";'):
            self.assertIn(needle, self.js, needle)
            self.assertIn(needle, self.js2, needle)

    def test_reorder_remaps_target_slot(self):
        """重排端口时必须把 graph.links[*].target_slot 一起改（这才是乱窜的根因）。"""
        m = re.search(r"function ensureRefSlotOrder\(node\) \{(.*?)\n\}", self.js, re.S)
        self.assertIsNotNone(m, "ensureRefSlotOrder 不见了")
        body = m.group(1)
        self.assertIn("const slotLink = slotLinkMapOf(node);", body)   # 先按旧序号查好归属
        self.assertIn("l.target_slot = k", body)                       # 挪完写回
        # input.link 在 Nodes 2.0 上是派生只读值（读它可能抛），只能用 graph.links 反查
        self.assertNotIn("inp.link = ", body)
        self.assertIn("const slotLink = slotLinkMapOf(node);", body)
        # 链路查不到就不许动（宁可不排，也不能破坏连线）
        self.assertIn("if (lid != null && !slotLink.has(k)) return false;", body)

    def test_serialize_saves_link_map_and_load_restores_it(self):
        self.assertIn("try { saveInputLinkMap(this); } catch (_) {}", self.js)
        self.assertIn("nodeType.prototype.serialize = function () {", self.js)
        self.assertIn("loadedGraphNode(node) {", self.js)
        self.assertIn("repairInputLinks(node);", self.js)
        # 没有连线时不许覆盖已保存的映射（载入过程中前端会空跑一次 serialize）
        self.assertIn("if (Object.keys(map).length) node.properties[LINK_MAP_KEY] = map;", self.js)

    @unittest.skipUnless(shutil_which("node"), "需要 node 才能跑逻辑测试")
    def test_link_logic_for_real(self):
        """真跑一遍：重排后连线仍挂在原输入上、target_slot 同步、幂等。"""
        import subprocess
        import tempfile
        script = """
import fs from "node:fs";
const src = fs.readFileSync(%r, "utf8");
const a = src.indexOf("function ensureRefSlotOrder");
const b = src.indexOf("function scheduleRefSlotOrder");
globalThis.window = { app: { graph: { links: {} } } };
const H = new Function(src.slice(a, b) + "return { ensureRefSlotOrder, saveInputLinkMap, restoreInputLinks, LINK_MAP_KEY };")();
const links = { 9001: { id: 9001, target_id: 3, target_slot: 7, type: "IMAGE" } };
const specs = [
  ["model", false], ["clip", false], ["vae", false], ["audio_vae", false],
  ["audio_file", true], ["start_time", true],
  ["ref_images", false], ["ref_images.ref_image_0", false], ["audio", false],
];
const node = {
  id: 3,
  inputs: specs.map(([name, w], k) => ({
    name, slot: k, widget: w ? { name } : undefined,
    get link() { throw new TypeError("deprecated getter"); },   // Nodes 2.0 上读它会抛
  })),
  properties: {},
  graph: { links, setDirtyCanvas() {} },
  setDirtyCanvas() {},
};
const moved = H.ensureRefSlotOrder(node);
const names = node.inputs.map((i) => i.name);
const idx = names.indexOf("ref_images.ref_image_0");
const audioIdx = names.indexOf("audio");
const firstWidget = node.inputs.findIndex((i) => i.widget);
H.saveInputLinkMap(node);
const map = node.properties[H.LINK_MAP_KEY];
links[9001].target_slot = 0;                                   // 模拟刷新后连线挂错位置
const restored = H.restoreInputLinks(node);
const out = { moved, idx, audioIdx, firstWidget, slot: links[9001].target_slot,
              again: H.ensureRefSlotOrder(node), restored, map };
console.log(JSON.stringify(out));
""" % (os.path.join(_ROOT, "js", "digital_human_segment.js").replace("\\", "/"))
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        try:
            got = subprocess.run(["node", path], capture_output=True, text=True, timeout=60)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        self.assertEqual(got.returncode, 0, got.stderr)
        data = json.loads(got.stdout.strip().splitlines()[-1])
        self.assertTrue(data["moved"])
        self.assertGreaterEqual(data["audioIdx"], 0)
        self.assertLess(data["audioIdx"], data["firstWidget"])   # optional 端口被提到 widget 之前
        self.assertEqual(data["idx"], 6)                         # 参考图紧跟在 ref_images 容器后
        self.assertEqual(data["map"], {"ref_images.ref_image_0": 9001})
        self.assertTrue(data["restored"])
        self.assertEqual(data["slot"], data["idx"])              # 按名字还原回正确序号
        self.assertFalse(data["again"])                          # 幂等

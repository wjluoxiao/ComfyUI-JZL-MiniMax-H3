"""「JZL - 🤖 MiniMax-H3短剧创作」独立复刻完整性测试。

该节点要求 JS/PY 文件与原「短剧导演台」完全独立：
- nodes_short_drama_creator.py 不得 import nodes_asset_manager 的任何符号；
- js/short_drama_creator.js 不得 import asset_manager.js；
- 三处 node_id（类 schema / __init__.py 注册表 / 前端常量）必须一致；
- 运行时（有 ComfyUI 环境时）schema 与资产池必须与原节点等价但互不影响。
"""

import ast
import json
import os
import re
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

NODE_ID = "JZL_MiniMaxAssetManagerShortDramaCreator"
DISPLAY_NAME = "JZL - 🤖 MiniMax-H3短剧创作"
PY_FILE = os.path.join(_ROOT, "nodes_short_drama_creator.py")
JS_FILE = os.path.join(_ROOT, "js", "short_drama_creator.js")
ORIGINAL_NODE_ID = "JZL_MiniMaxAssetManagerShortDrama"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class FileIndependenceTest(unittest.TestCase):
    """静态检查：两份文件不依赖原实现。"""

    def test_python_has_no_manager_imports(self):
        tree = ast.parse(_read(PY_FILE))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotEqual(node.module, "nodes_asset_manager", node.lineno)
                self.assertIsNone(
                    next((a.name for a in node.names if "nodes_asset_manager" in a.name), None),
                    node.lineno)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    self.assertNotIn("nodes_asset_manager", a.name)

    def test_python_declares_own_node_only(self):
        tree = ast.parse(_read(PY_FILE))
        classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
        self.assertEqual(classes, ["_QuietModelLoad", "_JzlQuietSelfLift", NODE_ID])

    def test_js_imports_only_comfy_scripts(self):
        src = _read(JS_FILE)
        imports = re.findall(r'^import .*? from "([^"]+)";', src, re.M)
        self.assertEqual(imports, ["../../scripts/app.js", "../../scripts/api.js"])
        self.assertNotIn('from "./asset_manager.js"', src)
        self.assertNotIn('from "./character_swap.js"', src)

    def test_js_registers_single_extension_for_creator(self):
        src = _read(JS_FILE)
        self.assertEqual(src.count("app.registerExtension("), 1)
        self.assertIn(f'const CREATOR_NODE_TYPE = "{NODE_ID}";', src)
        self.assertIn('name: "JZL.MiniMaxShortDramaCreator"', src)
        # 只 patch 短剧创作：原导演台/Mini/Max/无限时长节点仍由 asset_manager.js 负责
        self.assertIn("if (nodeData?.name !== CREATOR_NODE_TYPE) return;", src)


class BatchVideoAndCustomSigmasTest(unittest.TestCase):
    """两处与「🎭 视频编辑」对齐的功能：批量视频输出、常规采样自定义 Sigmas。"""

    def test_batch_video_output_before_script(self):
        py = _read(PY_FILE)
        self.assertIn('io.Video.Output("videos", display_name="批量视频", is_output_list=True', py)
        self.assertLess(py.index('io.Video.Output("videos"'),
                        py.index('io.String.Output("script"'))
        # 返回值顺序与 schema 一致：videos 在前；「已处理剧本」任何模式都输出提示词文本
        self.assertIn("return io.NodeOutput(videos, _script_out, ui=_ui_out)", py)
        self.assertIn('_script_out = (prompt_input or "").strip() or _pv_txt', py)
        self.assertIn("from comfy_api.input_impl import VideoFromFile", py)

    def test_first_pass_custom_sigmas(self):
        py = _read(PY_FILE)
        self.assertIn('if str(_sd.get("sigmas_mode") or "scheduler") == "custom":', py)
        self.assertIn("return _sample_av_custom_sigmas(", py)
        self.assertIn('"sigmas_mode": "scheduler",', py)

    def test_ui_shows_first_pass_sigmas_mode(self):
        js = _read(JS_FILE)
        self.assertIn("const showFirstSigmas = isSwapPref || !!(node && node.type === CREATOR_NODE_TYPE);", js)
        # 三处（模式单选 / 自定义Sigmas 输入 / 显隐联动）都改用新开关
        self.assertEqual(js.count("if (showFirstSigmas) {"), 3)
        self.assertIn('sigmas_mode: "scheduler",', js)


class CreatorSkillDirTest(unittest.TestCase):
    """短剧创作使用独立的 skill 目录与独立 loader/风格表，不与其它节点混用。"""

    CREATOR_SKILLS = ("mode", "style")
    # 可选目录：删掉后由内置 Python 规则兜底，不报错（expand → story_expand_rules_creator；
    # style/en → resolve_style 回退中文原文）
    OPTIONAL_SKILL_DIRS = ("expand", os.path.join("style", "en"))

    def test_skill_dirs_exist_and_are_separate(self):
        creator = os.path.join(_ROOT, "skills", "jzl_creator")
        shared = os.path.join(_ROOT, "sheding", "skills")
        self.assertNotEqual(os.path.normcase(os.path.abspath(creator)),
                            os.path.normcase(os.path.abspath(shared)))
        for kind in self.CREATOR_SKILLS:
            self.assertTrue(os.path.isdir(os.path.join(creator, kind)), kind)

    def test_optional_skill_dirs_degrade_gracefully(self):
        """expand / style/en 允许被删除：expand 下拉为空、英文风格回退中文，均不抛异常。"""
        sys.path.insert(0, _ROOT)
        from sheding import skills_loader_creator as SL
        from sheding.story_styles_creator import resolve_style, STORY_STYLES, STORY_STYLES_EN

        creator = os.path.join(_ROOT, "skills", "jzl_creator")
        if not os.path.isdir(os.path.join(creator, "expand")):
            self.assertEqual(SL.list_skills("expand", include_user=False), [])
        if not os.path.isdir(os.path.join(creator, "style", "en")):
            self.assertEqual(STORY_STYLES_EN, {})
            # 英文请求回退中文原文，不能变成空
            self.assertEqual(resolve_style("热血战斗", "en"), STORY_STYLES["热血战斗"])

        # 无论 style/en 在不在，中文风格必须可用
        self.assertTrue(resolve_style("热血战斗"))
        self.assertIn("热血战斗", STORY_STYLES)

    def test_legacy_mode_skill_name_still_resolves(self):
        """改名前存进工作流的旧 skill 名（10-标准拆解）必须仍能命中现在的文件。"""
        sys.path.insert(0, _ROOT)
        from sheding import skills_loader_creator as SL

        fp = SL.skill_path("mode", "builtin:10-标准拆解")
        self.assertTrue(fp, "旧名 builtin:10-标准拆解 应能解析到 01-提示词生成-不带风格")
        self.assertIn("01-提示词生成-不带风格", fp)
        text = SL.read_skill("mode", "builtin:10-标准拆解")
        self.assertIn("JZL:TASK", text)

        # 去掉编号的短名也能命中同一个文件
        self.assertEqual(SL.skill_path("mode", "builtin:提示词生成-热血战斗"),
                         SL.skill_path("mode", "builtin:02-提示词生成-热血战斗"))
        self.assertIsNone(SL.skill_path("mode", "builtin:不存在的skill名"))

    def test_user_skill_roundtrip(self):
        """自定义 skill：导入 → 列表 → 读全文 → 说明取自「适合」行 → 删除，全链路可用。"""
        import shutil
        import tempfile
        sys.path.insert(0, _ROOT)
        from sheding import skills_loader_creator as SL

        old_root = SL.user_skills_root
        tmp = tempfile.mkdtemp(prefix="jzl_skill_test_")
        SL.user_skills_root = lambda: tmp
        try:
            body = ("# 我的规则\n\n> 适合 我自己的题材\n\n"
                    "<!-- JZL:TASK -->\n自定义任务\n\n<!-- JZL:RULES -->\n自定义规则\n")
            sid, err = SL.import_skill("mode", "我的规则.md", body)
            self.assertIsNone(err, err)
            self.assertTrue(sid.startswith("user:"))

            items = SL.list_skills("mode", include_builtin=False)
            self.assertEqual([i["id"] for i in items], [sid])
            self.assertEqual(items[0]["description"], "适合 我自己的题材")

            text = SL.read_skill("mode", sid)
            self.assertIn("自定义任务", text)
            task, rules = SL.parse_mode_skill(text)
            self.assertEqual(task, "自定义任务")
            self.assertEqual(rules, "自定义规则")

            self.assertIsNone(SL.delete_skill("mode", sid))
            self.assertEqual(SL.list_skills("mode", include_builtin=False), [])
        finally:
            SL.user_skills_root = old_root
            shutil.rmtree(tmp, ignore_errors=True)

    def test_retired_style_is_not_injected(self):
        """已退役的「禁用风格」（职责交给 skill 01-提示词生成-不带风格）不得再被注入。"""
        sys.path.insert(0, _ROOT)
        from sheding.story_styles_creator import (resolve_style, STORY_STYLES,
                                                  style_labels, RETIRED_STYLE_NAMES)

        self.assertIn("禁用风格", RETIRED_STYLE_NAMES)
        self.assertNotIn("禁用风格", STORY_STYLES)
        self.assertNotIn("禁用风格", style_labels())
        self.assertEqual(resolve_style("禁用风格"), "")
        # 空选择 = 不注入风格层（不能回退成「第一个风格」）
        self.assertEqual(resolve_style(""), "")
        self.assertEqual(resolve_style(None), "")
        # 目录里不存在的风格名：返回空串，绝不把名字当规则文本注入
        self.assertEqual(resolve_style("这个风格文件已经被删了"), "")

    def test_passthrough_never_processes_prompt(self):
        """主界面文本模式：提示词必须原样使用，编译层只能在非 passthrough 分支调用。"""
        py = _read(PY_FILE)
        i = py.index("if passthrough:\n            _at_refs")
        j = py.index("_compile_script_refs(prompt_input", i)
        seg = py[i:j]
        self.assertIn("else:", seg, "编译调用必须放在 else 分支（passthrough 零处理）")
        self.assertNotIn("_save_last_script", seg)   # 主界面文本也不写回剧本缓存

    def test_style_labels_are_file_driven(self):
        """风格下拉备注只来自 md 的「> 适合 …」行，代码里没有写死清单。"""
        sys.path.insert(0, _ROOT)
        from sheding.story_styles_creator import STORY_STYLES, style_label, style_labels

        self.assertTrue(STORY_STYLES, "至少要能扫到风格 md")
        for name in STORY_STYLES:
            label = style_label(name)
            self.assertTrue(label.startswith(name), (name, label))
            # 有「> 适合」行就必须带上括号备注
            self.assertIn("（适合 ", label, (name, label))
        self.assertEqual(set(style_labels()), set(STORY_STYLES))

    def test_creator_python_uses_creator_loader(self):
        py = _read(PY_FILE)
        self.assertIn("from .sheding.skills_loader_creator import read_skill", py)
        self.assertIn("from .sheding.skills_loader_creator import parse_mode_skill", py)
        self.assertIn("from .sheding.story_styles_creator import STORY_STYLES", py)
        self.assertIn("from .sheding.story_styles_creator import resolve_style as _rs", py)
        self.assertNotIn("from .sheding.skills_loader import", py)
        self.assertNotIn("from .sheding.story_styles import", py)

    def test_creator_loader_points_at_creator_dirs(self):
        sys.path.insert(0, _ROOT)
        import sheding.skills_loader_creator as skc  # noqa: E402
        root = skc.plugin_skills_root()
        self.assertTrue(root.replace("\\", "/").endswith("skills/jzl_creator"), root)
        kinds = {item["id"] for item in skc.list_skills("mode")}
        self.assertTrue(kinds, "skills/jzl_creator/mode 下应有内置 skill")
        # 自定义目录也必须是专属的（user/jzl_skills_creator，不是共享的 user/jzl_skills）
        user_root = skc.user_skills_root().replace("\\", "/")
        self.assertTrue(user_root.endswith("jzl_skills_creator"), user_root)
        for item in skc.list_skills("mode"):
            p = (item.get("path") or "").replace("\\", "/")
            if item["source"] == "builtin":
                self.assertIn("skills/jzl_creator/", p, p)
            else:
                # 用户导入的 skill 必须落在专属目录，不能跑到共享的 user/jzl_skills/
                self.assertIn("jzl_skills_creator/", p, p)
                self.assertNotIn("jzl_skills/", p, p)

    def test_ui_never_shows_shared_skill_dirs(self):
        """前端提示的目录只能是「短剧创作」专属目录。"""
        js = _read(JS_FILE)
        # 共享目录写法（user/jzl_skills/ 或 skills/jzl/）不得出现在前端提示中
        self.assertNotIn('"ComfyUI/user/jzl_skills/"', js)
        self.assertNotIn("ComfyUI/user/jzl_skills/", js)
        self.assertIn("ComfyUI/user/jzl_skills_creator", js)
        self.assertIn("skills/jzl_creator", js)
        self.assertIn("const CREATOR_USER_SKILL_ROOT", js)

    def test_frontend_requests_creator_scope(self):
        js = _read(JS_FILE)
        for needle in (
            "kind=${encodeURIComponent(kind)}&scope=creator",
            'fd.append("scope", "creator")',
            "/jzl/skills/read?kind=${encodeURIComponent(kind)}&id=${encodeURIComponent(id)}&scope=creator",
        ):
            self.assertIn(needle, js)


class GenModeAndPromptPresetTest(unittest.TestCase):
    """生成模式（已取消切换，恒全自动）、提示词来源、LLM 三后端、视频保存目录。"""

    def test_only_two_gen_modes(self):
        py = _read(PY_FILE)
        self.assertIn('RUN_MODE_PLAIN = ["全自动生成", "审查后生成"]', py)
        self.assertIn('RUN_MODE_EMOJI = ["🤖 全自动生成", "🧐 审查后生成"]', py)
        # 旧四模式 → 新两模式（旧工作流兼容）
        self.assertIn('"仅提示词输出": "审查后生成"', py)
        self.assertIn('"穿透生成模式": "全自动生成"', py)

    def test_run_mode_forced_full_auto(self):
        """界面已取消「生成模式」：后端恒按全自动执行，审查分支已删除。"""
        py = _read(PY_FILE)
        self.assertIn('gen_mode = "全自动生成"', py)
        self.assertIn("已取消「生成模式」切换", py)
        self.assertNotIn("review_only", py)
        self.assertNotIn('block_execution="🧐 审查后生成', py)
        # 旧值仍可解析（仅用于打印忽略提示），不影响执行
        self.assertIn('"仅提示词输出": "审查后生成"', py)

    def test_prompt_source_drives_passthrough(self):
        py = _read(PY_FILE)
        self.assertIn('prompt_source = _skill_cfg(manager)["prompt_source"]', py)
        self.assertIn('passthrough = prompt_source == "主界面文本"', py)
        self.assertIn('"prompt_source": "内置skill"', py)
        # 严格对齐 / 自由模式由用户在「使用主界面文本」下选择；后端只在重拍分支强制 free
        _rt = py.index("_retake_rel")
        self.assertLess(_rt, py.index('manager["skills"]["passthrough_mode"] = "free"'))
        self.assertNotIn('["passthrough_mode"] = "free"', py.split("_retake_rel")[0])
        js = _read(JS_FILE)
        self.assertIn('mk("strict", "严格对齐")', js)
        self.assertIn('mk("free", "自由模式")', js)
        self.assertIn('sk.passthrough_mode = val;', js)

    def test_llm_three_backends(self):
        py = _read(PY_FILE)
        self.assertIn('if "clip" in v:', py)
        self.assertIn('return {"api": "在线API", "clip": "本地CLIP", "llm": "本地LLM"}', py)
        self.assertIn("def _llm_clip_generate(", py)
        self.assertIn("comfy_extras.nodes_textgen import TextGenerateV2", py)
        js = _read(JS_FILE)
        for label in ('mkBackendCb("llm", "本地LLM")', 'mkBackendCb("clip", "本地CLIP")',
                      'mkBackendCb("online", "在线API")'):
            self.assertIn(label, js)

    def test_save_dir_from_story_name(self):
        py = _read(PY_FILE)
        self.assertIn('DEFAULT_SAVE_DIR = "视频/MiniMax短剧"', py)
        self.assertIn("def _creator_save_dir(raw):", py)
        js = _read(JS_FILE)
        self.assertIn('const DEF_DIR = "视频/MiniMax短剧";', js)
        self.assertIn('c.append(field("视频保存目录", dirInp));', js)

    def test_prompt_preset_panel_wiring(self):
        js = _read(JS_FILE)
        self.assertIn('prompt_preset: { label: "📝 提示词预设" }', js)
        self.assertIn('case "prompt_preset": renderPromptPresetPanel(panelBox, settings, node, d); break;', js)
        panel = js[js.index("function renderPromptPresetPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        for needle in ('makeSectionTitle("提示词来源")',
                       'mkSrc("主界面文本", "使用主界面文本")',
                       'mkSrc("内置skill", "内置skill 生成")',
                       'mkSrc("定义skill", "自定义skill 生成")',
                       'makeSectionTitle("其他参数预设")',
                       'try { renderPreferenceSettingsPanel(c, s); } catch (_) {}'):
            self.assertIn(needle, panel, needle)
        # 「故事扩写设置」已整体删除
        self.assertNotIn('makeSectionTitle("故事扩写设置")', panel)
        # 其他参数预设始终展开（不是 <details> 折叠）
        self.assertNotIn("createElement(\"details\")", panel)
        # 提示词增强已删除
        self.assertNotIn('makeSectionTitle("提示词增强")', panel)
        self.assertNotIn('field("拆解后增强"', panel)

    def test_gen_mode_chips_removed(self):
        """原「全自动/审查后」两个可选 chip 已整体移除。"""
        js = _read(JS_FILE)
        vp = js[js.index("function renderVideoParamsPanel"):]
        vp = vp[:vp.index("\n}\n")]
        self.assertNotIn("jzlChoiceChip", vp)

    def test_preference_settings_use_dropdowns(self):
        """其他参数预设：8 个分类各一行「分类名 + 下拉菜单」+ 自定义镜头语言多行输入。"""
        js = _read(JS_FILE)
        pref = js[js.index("function renderPreferenceSettingsPanel"):]
        pref = pref[:pref.index("\n}\n")]
        self.assertNotIn("bigBoxGrid(", pref)
        self.assertIn('field(label, selectControl(options, cur, v => { p[key] = v; }))', pref)
        # 六组镜头参数 + 创作要求 + 详细描述字数
        for key in ("shot_size", "angle_view", "camera_move", "cut_rhythm",
                    "transition", "music_style", "creative_req", "detail_length"):
            self.assertIn(f'"{key}"', pref, key)
        # 自定义镜头语言走多行输入框（textarea），写回 p.custom
        self.assertIn('el("textarea"', pref)
        self.assertIn("p.custom = ta.value.trim();", pref)

    def test_skill_picker_replicates_video_edit_ui(self):
        """提示词来源的 skill 选择器：下拉 + 📋复制skill内容 + 🔄刷新 + 📥导入Skill文件 + 说明/文档路径。"""
        js = _read(JS_FILE)
        panel = js[js.index("function renderPromptPresetPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        for needle in ('"📋 复制skill内容"', '"🔄 刷新"', '"📥 导入Skill文件"',
                       '`文档路径：${',
                       'fixedDesc: "当前为自定义skill！"', 'mkSkillPicker({ label: "内置 skill"',
                       'mkSkillPicker({ label: "自定义 skill"'):
            self.assertIn(needle, panel, needle)
        # 说明只保留「文档路径」一行，不再有操作指引长文案
        self.assertNotIn("直接把 .md / .txt 丢进这个文件夹", panel)
        self.assertNotIn("无需重启", panel)
        # 内置 skill 选择会真正传给后端（builtin:<文件名>）
        py = _read(PY_FILE)
        self.assertIn('print(f"[JZL-{tag}] 🎯 使用', py)
        # 未选文件时必须用专属默认 skill（不回落到共享目录）
        self.assertIn('_sid = default_skill_id("mode")', py)

    def test_prompt_source_has_no_story_style(self):
        """提示词来源：内置/自定义 skill 区块不再带「故事风格」选项。"""
        js = _read(JS_FILE)
        panel = js[js.index("function renderPromptPresetPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        self.assertNotIn('"故事风格"', panel)
        self.assertNotIn("故事风格 skill（可选", panel)
        self.assertNotIn('skillSelector("style"', panel)

    def test_gen_mode_selector_removed(self):
        """🎨 视频参数设置 不再有「生成模式」切换（恒为全自动）。"""
        js = _read(JS_FILE)
        vp = js[js.index("function renderVideoParamsPanel"):]
        vp = vp[:vp.index("\n}\n")]
        self.assertNotIn('makeSectionTitle("生成模式")', vp)
        self.assertNotIn('field("生成模式"', vp)
        self.assertNotIn("RUN_MODE_TIPS", js)
        # 语义修正仍留在视频参数设置
        self.assertIn("renderSemanticSection(c, s, d);", vp)
        # 原「运行参数设置」面板已删除
        self.assertNotIn("renderGenSettingsPanel", js)
        self.assertNotIn('gen_settings: { label:', js)
        # 语义修正实现里仍保留开关与适配器
        sem = js[js.index("function renderSemanticSection"):]
        sem = sem[:sem.index("\n}\n")]
        self.assertIn('makeSectionTitle("语义修正")', sem)

    def test_llm_config_panel_removed_items(self):
        js = _read(JS_FILE)
        lp = js[js.index("function renderPromptPanel"):]
        lp = lp[:lp.index("\n}\n")]
        for gone in ('makeSectionTitle("输出语言")', 'makeSectionTitle("提示词增强")',
                     'makeSectionTitle("故事扩写设置")'):
            self.assertNotIn(gone, lp, gone)

    def test_text_output_toggle_and_preview_panel(self):
        """「文本输出 / 仅提示词生成」勾选项 + 「预览提示词」在 📝 提示词预设（其他参数预设之前）。"""
        js = _read(JS_FILE)
        pres = js[js.index("function renderPromptPresetPanel"):]
        pres = pres[:pres.index("\nfunction ")]
        self.assertIn('makeSectionTitle("文本输出")', pres)
        self.assertIn('jzlChoiceChip("仅提示词生成"', pres)
        self.assertIn('s.text_only = !!on;', pres)
        # 勾选后立刻变橙（同「分段重新生成」选中态），不能等面板重绘
        self.assertIn("{ compact: true }", pres)
        chip = js[js.index("function jzlChoiceChip"):]
        chip = chip[:chip.index("\n}\n")]
        self.assertIn("_boxPaint(chip, cb.checked);", chip)
        self.assertIn("node?.__jzlSetTextOnly?.(!!on)", pres)
        self.assertIn('makeSectionTitle("预览提示词")', pres)
        self.assertIn("previewBox.readOnly = true;", pres)
        # 正常出片也要能显示：① onExecuted 推 ui ② 直听 executed 事件 ③ 面板打开/队列结束时从后端补拉
        self.assertIn("api.addEventListener(\"executed\"", js)
        self.assertIn("api.addEventListener(\"executing\"", js)
        self.assertIn('api.fetchApi("/jzl/creator_last_prompt")', pres)
        self.assertIn("node.__jzlPullPreview = pullLastPreview;", pres)
        py = _read(PY_FILE)
        self.assertIn('_ui_out["jzl_creator_prompt"] = [_pv_txt]', py)
        self.assertIn("_save_preview_text(_pv_txt)", py)
        self.assertIn("def _load_preview_text():", py)
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.get("/jzl/creator_last_prompt")', init)

    def test_preview_pushed_when_prompt_enters_encoder(self):
        """提示词在「送进编码」的那一刻就实时推给预览窗（send_sync），不等整条片子跑完。"""
        py = _read(PY_FILE)
        self.assertIn('ps.send_sync("jzl_creator_ui", payload)', py)
        self.assertIn("def _emit_preview_ui(text, stage=\"\"):", py)
        # ① LLM 写完脚本、逐段编码前先推整份 ② 每段送入编码前再推一次（带分段号）
        self.assertIn('_emit_preview_ui(prompt_input, stage="准备编码")', py)
        self.assertIn('_emit_preview_ui(_pv_now, stage=f"分段 {i + 1}/{count}")', py)
        # 推送必须发生在 _encode_refs 之前（同一段里编码调用还在它后面）
        seg = py[py.index("_emit_preview_ui(_pv_now, stage=f"):]
        seg = seg[:seg.index("_encode_refs(")]
        self.assertNotIn("_sample_first_pass(", seg)
        js = _read(JS_FILE)
        self.assertIn('api.addEventListener("jzl_creator_ui"', js)

    def test_prompt_preset_panel_order_and_removed_bits(self):
        """预览提示词面板顺序 + 已移除的旧「测试大语言模型」等内容。"""
        js = _read(JS_FILE)
        pres = js[js.index("function renderPromptPresetPanel"):]
        pres = pres[:pres.index("\nfunction ")]
        # 顺序：文本输出 → 预览提示词 → 其他参数预设
        order = ['makeSectionTitle("文本输出")',
                 'makeSectionTitle("预览提示词")', 'makeSectionTitle("其他参数预设")']
        idx = [pres.index(x) for x in order]
        self.assertEqual(idx, sorted(idx), idx)
        # 旧的「测试大语言模型」名称与固定测试文案已移除
        self.assertNotIn("测试大语言模型", pres)
        self.assertNotIn("帮我生成一段200字", pres)
        self.assertIn("jzl_creator_prompt", js)
        self.assertIn("const apiCfg = p.api || (p.api = {});", js)
        self.assertNotIn("const api = p.api", js)
        # 大语言模型配置里不再有这些块
        lp = js[js.index("function renderPromptPanel"):]
        lp = lp[:lp.index("\nfunction ")]
        for gone in ('makeSectionTitle("文本输出")', 'makeSectionTitle("预览提示词")',
                     '"/jzl/creator_prompt_generate"'):
            self.assertNotIn(gone, lp, gone)

    def test_panel_argument_order_matches_signature(self):
        """面板调用实参顺序必须与函数签名一致（曾把 prompt_preset 传成 (c,s,d,node) → node 拿错、mute 失效）。"""
        import re
        js = _read(JS_FILE)
        for m in re.finditer(r"function (render\w+)\(([^)]*)\)", js):
            name, params = m.group(1), [p.strip() for p in m.group(2).split(",") if p.strip()]
            if len(params) < 3:
                continue
            call = re.search(r"case \"[a-z_]+\": %s\(([^)]*)\);" % re.escape(name), js)
            if not call:
                continue
            args = [a.strip() for a in call.group(1).split(",")]
            self.assertEqual(len(params), len(args), f"{name}: {params} vs {args}")
            # 形参名可能与实参名不同（c↔panelBox 等），但 node / d / settings 的位置必须一一对应
            for token in ("node", "d", "settings"):
                if token in params:
                    self.assertEqual(params.index(token), args.index(token),
                                     f"{name}: 形参 {params} 与调用 {args} 顺序不一致")

    def test_text_only_backend_and_mute(self):
        """勾选「仅提示词生成」→ 后端只产出提示词并推回预览；前端静音上下游（同导演台）。"""
        py = _read(PY_FILE)
        self.assertIn("text_only", py)
        self.assertIn('if bool(manager.get("text_only")):', py)
        self.assertIn("仅提示词生成：提示词已生成", py)
        # 只有勾选分支在采样循环之前返回
        self.assertLess(py.index('if bool(manager.get("text_only")):'),
                        py.index("for i in range(count):"))
        # 运行中也把「实际送入编码的提示词」推回预览（逐段）
        self.assertIn('_enc_prompts.append(', py)
        self.assertIn('"\\n\\n".join(_enc_prompts)', py)
        js = _read(JS_FILE)
        self.assertIn("self.__jzlSetTextOnly = (on) => {", js)
        self.assertIn("jzlSetPurePromptMute(self, !!on);", js)
        self.assertIn("self.__jzlSetTextOnly?.(!!(data?.settings && data.settings.text_only));", js)

    def test_prompt_generate_uses_skill(self):
        """后端「提示词生成」预览接口仍按「提示词来源」走 skill（主界面文本 = 原样返回）。"""
        py = _read(PY_FILE)
        self.assertIn("def _preview_generate_prompt(", py)
        self.assertIn('if source == "主界面文本":', py)
        self.assertIn("_resolve_mode_skill(manager, tag=\"提示词生成\"", py)
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.post("/jzl/creator_prompt_generate")', init)
        self.assertIn("_preview_generate_prompt(cfg, prompt_text, story_style, duration, prompt_lang)", init)
        # UI 上不再放这个按钮（改为「仅提示词生成」勾选项）
        js = _read(JS_FILE)
        self.assertNotIn('"提示词生成"', js)

    def test_seed_and_inference_inside_local_llm(self):
        """随机种子 / 指令推理 属于「本地 LLM 模型」区块（本地CLIP / 在线API 不显示）。"""
        js = _read(JS_FILE)
        lp = js[js.index("function renderPromptPanel"):]
        lp = lp[:lp.index("\nfunction ")]
        lb = lp.index("const localBox = el(")
        clip = lp.index("const clipBox = el(")
        seg = lp[lb:clip]
        self.assertIn('localBox.append(makeSectionTitle("随机种子"));', seg)
        self.assertIn("localBox.append(seedControlRow(p));", seg)
        self.assertIn('localBox.append(makeSectionTitle("指令推理"));', seg)
        self.assertIn('localBox.append(field("推理模式"', seg)
        # 不能再挂在 c 上（否则切到本地CLIP/在线API也会显示）
        after = lp[clip:]
        self.assertNotIn('c.append(makeSectionTitle("随机种子"))', after)
        self.assertNotIn('c.append(makeSectionTitle("指令推理"))', after)

    def test_local_llm_params_collapsed_clip_flat(self):
        """本地LLM（n_ctx…mirostat）折叠；本地CLIP 的采样参数保持平铺（不折叠）。"""
        js = _read(JS_FILE)
        lp = js[js.index("function renderPromptPanel"):]
        lp = lp[:lp.index("\nfunction ")]
        # 本地 LLM：折叠区间 = 推理后端之后 / GPU 设备之前
        a = lp.index('field("推理后端"')
        b = lp.index('const detLLM = document.createElement("details");')
        c = lp.index('field("GPU 设备（本地 LLM）"')
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertIn('sumLLM.textContent = "⚙️ 高级参数', lp[b:c])
        self.assertNotIn('localBox.append(field("上下文长度 n_ctx"', lp)
        self.assertIn('advLLM.append(field("上下文长度 n_ctx"', lp)
        # 本地 CLIP：不折叠（直接挂在 clipBox 上，没有任何 details 容器）
        clip_seg = lp[c:]
        self.assertIn('clipBox.append(field("temperature"', clip_seg)
        self.assertIn('clipBox.append(field("seed"', clip_seg)
        for gone in ("advCLIP", "detCLIP", "sumCLIP"):
            self.assertNotIn(gone, clip_seg, gone)

    def test_llm_backend_normalized_for_script_processor(self):
        """共享 ScriptProcessor 只认 local/api 关键字，本节点存「本地LLM [llm]」→ 必须归一化后再传。"""
        py = _read(PY_FILE)
        self.assertIn('llm_backend=("在线API [api]" if is_api else "本地模型 [local]")', py)
        self.assertNotIn('llm_backend=enhance.get("llm_backend")', py)

    def test_local_clip_uses_same_skeleton_as_llm(self):
        """本地CLIP 必须与 llama/API 用同一套系统提示词骨架（否则六段格式/调度全缺）。"""
        py = _read(PY_FILE)
        i = py.index("def _clip_script_processor(")
        seg = py[i:py.index("\ndef ", i + 10)]
        self.assertIn("from .presets.script_creator import build_shot_prompt", seg)
        self.assertIn("system_prompt = build_shot_prompt(", seg)
        for needle in ("ref_image_intro=", "enable_scene=", "skill_task=task", "skill_rules=rules",
                       "seam_runway=", "segment_count_label=", "preference=_build_preference("):
            self.assertIn(needle, seg, needle)
        # 调用方把这些上下文一起传下去
        caller = py[py.index("def _run_script_processor("):]
        caller = caller[:caller.index("\ndef ")]
        self.assertIn("segment_count_label=_seg_label0", caller)
        self.assertIn("mode=mode, seam_runway=seam_runway", caller)
        self.assertIn("ref_image_intro=ref_image_intro", caller)

    def test_local_clip_raises_max_length_and_sanitizes(self):
        """CLIP 拆解要一次写 N 段六段提示词：max_length 按段数放大，输出还要去围栏并做完整性诊断。"""
        py = _read(PY_FILE)
        i = py.index("def _clip_script_processor(")
        seg = py[i:py.index("\ndef ", i + 10)]
        self.assertIn("1200 * int(_need_seg) + 800", seg)
        self.assertIn('_llm_cfg["max_length"] = max(_old_max, _want_max)', seg)
        self.assertIn('if _txt.startswith("```"):', seg)
        self.assertIn('if "[SHOT_START]" not in _txt or "[SHOT_END]" not in _txt:', seg)

    def test_ui_terminology_and_polish(self):
        """术语统一 / 二次采样折叠 / 自动保存按钮语义 / 只读解码项去输入框化。"""
        js = _read(JS_FILE)
        # ① 采样解码设置 = 🎛️（不再用 🎭）
        self.assertIn("🎛️ 采样解码设置", js)
        self.assertNotIn("🎭 采样解码设置", js)
        # ② 术语统一：参考素材 / 参考素材显示窗（不再出现「资产显示窗」「引用资产设置」）
        self.assertNotIn("资产显示窗", js)
        self.assertNotIn("引用资产设置", js)
        self.assertIn("📁 参考素材显示窗（点击插入）", js)
        self.assertIn("「📁 参考素材管理」添加", js)
        # ③ 子菜单头那句「根据本地环境配置参数…」已删
        self.assertNotIn("根据本地环境配置参数", js)
        # ④ 自动保存勾选时只留一个「完成」（取消会误导）
        self.assertIn("const syncFooterBtns = () => {", js)
        self.assertIn('saveBtn.textContent = auto ? "✅ 完成" : "💾 保存";', js)
        self.assertIn('cancelBtn.style.display = auto ? "none" : "";', js)
        self.assertIn("const ok = await doSave(auto, panelId === \"assets\");", js)
        # ⑤ 未启用二次采样时参数整块收起
        self.assertIn("const secBox = el(\"div\", \"\");", js)
        self.assertIn("const syncSecBox = () => { secBox.style.display = sec.enabled ? \"\" : \"none\"; };", js)
        self.assertIn("v => { sec.enabled = !!v; syncSecBox(); }", js)
        # 开关必须排在参数容器之前（否则勾选后开关被挤到最底下）
        self.assertLess(js.index('normalBox.append(field("启用二次采样"'), js.index("normalBox.append(secBox);"))
        self.assertIn('secBox.append(field("运行设备"', js)
        self.assertIn("secBox.append(field(\"K采样器\", selectControl(OPTIONS.samplers, sec.sampler", js)
        # ⑥ 视频解码 / 音频解码 = 无边框只读文字
        self.assertIn('field("视频解码", el("div", "font-size:13px;color:var(--descrip-text,var(--jz-text-dim));padding:2px 0;border:none;background:transparent;"', js)
        self.assertIn('field("音频解码", el("div", "font-size:13px;color:var(--descrip-text,var(--jz-text-dim));padding:2px 0;border:none;background:transparent;"', js)

    def test_hidden_inputs_sockets_removed_in_js(self):
        """隐藏 widget 必须同时删掉它的输入圆点（schema socketless 在老前端不生效）。

        否则圆点仍可连线、类型显示为 combo/number、悬停还弹 tooltip（用户接错线的元凶）。
        """
        for name in ("short_drama_creator.js", "asset_manager.js"):
            js = _read(os.path.join(_ROOT, "js", name))
            self.assertIn("const _dropNames = new Set([...hiddenNames]", js, name)
            self.assertIn("self.removeInput(k)", js, name)
            # 只删隐藏名单里的，绝不删 model/clip/vae/audio_vae
            seg = js[js.index("const _dropNames = new Set([...hiddenNames]"):]
            seg = seg[:seg.index("} catch (_) {}", 400)]
            self.assertNotIn('"model"', seg, name)
            self.assertNotIn('"clip"', seg, name)

    def test_hidden_inputs_are_socketless(self):
        """JS 隐藏的原生 widget 必须 socketless：否则残留输入圆点（鼠标悬停冒出一串 tooltip）→ 用户接错线。

        覆盖「短剧创作」与「短剧导演台」两个节点：run_mode / 画幅 / MP / 时长 / 放大 / 段数 / 风格 / 保存目录
        都由面板控制、界面上不显示，绝不能再留可连线的输入口。
        """
        import re
        hidden = ["run_mode", "aspect_ratio", "megapixels", "duration",
                  "scale_factor", "upscale_scale", "video_count", "story_style", "story_name"]
        for path, lo, hi in ((PY_FILE, "class JZL_MiniMaxAssetManagerShortDramaCreator", None),
                             (os.path.join(_ROOT, "nodes_asset_manager.py"),
                              "class JZL_MiniMaxAssetManagerShortDrama(", None)):
            src = _read(path)
            cls = src[src.index(lo):]
            blk = cls[cls.index("inputs=["):]
            blk = blk[:blk.index("outputs=[")]
            for nm in hidden:
                m = re.search(r'io\.\w+\.Input\("%s"' % nm, blk)
                self.assertIsNotNone(m, f"{path}:{nm}")
                seg = blk[m.start():m.start() + 600]
                seg = seg[:seg.index('),\n') + 3] if '),\n' in seg else seg
                self.assertIn("socketless=True", seg, f"{path}:{nm} 缺少 socketless")

    def test_load_manager_keeps_lists_payload(self):
        """loadManager 必须把 loadLists() 的列表一起返回（漏掉 → 面板拿不到模型列表，下拉全变「未找到」）。

        历史坑：`return { settings, ...lists }` 里的 `...lists` 被当成无用变量清掉过 → loadManager 抛
        ReferenceError（lists is not defined）→ 大语言模型配置的「本地LLM / 本地CLIP」模型下拉全空。
        """
        js = _read(JS_FILE)
        self.assertIn("const lists = await loadLists();", js)
        self.assertIn("return { settings, ...lists };", js)

    def test_prompt_save_dir_setting(self):
        """「文本输出」里的提示词保存位置：写法同视频保存目录（文件夹/文件名），批次号+编号递增。"""
        py = _read(PY_FILE)
        self.assertIn('DEFAULT_PROMPT_DIR = "jzl/提示词/MiniMax短剧制作"', py)
        self.assertIn('"prompt_dir": "jzl/提示词/MiniMax短剧制作"', py)
        self.assertIn("def _prompt_save_dir(manager, story_name):", py)
        self.assertIn("def _save_generated_prompt(text, manager, story_name):", py)
        # 命名与分段视频同一套：{名称}_{N}次生成提示词_{编号}.txt
        self.assertIn('f"{_name}_{_batch}次生成提示词_{_counter:05d}.txt"', py)
        self.assertIn(", ext=\".txt\")", py)
        self.assertIn("_save_generated_prompt(prompt_input, manager, story_name)", py)
        # 目录不存在要自动递归创建（提示词目录 / 视频保存目录都在保存前 makedirs）
        seg = py[py.index("def _save_generated_prompt("):]
        seg = seg[:seg.index("\ndef ")]
        self.assertIn("os.makedirs(_dir, exist_ok=True)", seg)
        self.assertIn("os.makedirs(out_video_dir, exist_ok=True)", py)
        js = _read(JS_FILE)
        pres = js[js.index("function renderPromptPresetPanel"):]
        pres = pres[:pres.index("\nfunction ")]
        self.assertIn('field("提示词保存位置", pdirInp)', pres)
        self.assertIn('"jzl/提示词/MiniMax短剧制作"', pres)

    def test_logs_are_trimmed(self):
        """日志精简：横幅一行（运行模式/分段/后端/提示词来源），不再刷 skill/编码器/✔ 冗余行。"""
        py = _read(PY_FILE)
        self.assertIn('f" | 提示词来源={_src_txt}"', py)
        self.assertNotIn("使用内置拆解 skill（专属默认）", py)
        self.assertNotIn("结果已推送到", py)
        # 落盘编码器只在真正出片时打印
        self.assertIn('if not bool(manager.get("text_only")):', py)
        # 勾选「仅提示词生成」时横幅显示运行模式=仅提示词生成（不再是全自动生成）
        self.assertIn('_banner_mode = "仅提示词生成" if bool(manager.get("text_only")) else gen_mode', py)
        self.assertIn('_run_banner("短剧创作", _banner_mode,', py)

    def test_node_surface_summary_rows(self):
        """节点表面三行只读摘要：生成参数 / 采样参数 / skill说明（风格·保存目录不再占位）。"""
        js = _read(JS_FILE)
        self.assertIn("self.__jzlParamRow = paramRow;", js)
        self.assertIn("self.__jzlSampleRow = sampleRow;", js)
        self.assertIn("self.__jzlSkillRow = skillRow;", js)
        self.assertNotIn("self.__jzlGenRow", js)
        self.assertNotIn("self.__jzlDetailRow", js)
        # 三行按顺序创建（生成参数 → 采样参数 → skill说明）
        order = [js.index("container.appendChild(paramRow)"),
                 js.index("container.appendChild(sampleRow)"),
                 js.index("container.appendChild(skillRow)")]
        self.assertEqual(order, sorted(order))
        # 生成参数行内容（每段时长按秒、LLM 模式 LLM/CLIP/API、语义修正）
        self.assertIn("生成参数：分辨率：", js)
        self.assertIn("每段时长：", js)
        self.assertIn("生成段数：", js)
        self.assertIn('"CLIP" : (/api/i.test(_raw) ? "API" : "LLM")', js)
        self.assertIn("语义修正：", js)
        # 采样参数行内容
        self.assertIn("采样参数：采样模式：", js)
        self.assertIn("二采功能：", js)
        # skill说明行：提示词来源 + skill 文件名（未选文件时按第一个内置 skill 显示）
        self.assertIn("skill说明：提示词来源=", js)
        self.assertIn("skill文件：", js)
        self.assertIn('jzlFetchSkills("mode").then(', js)
        # 显示名统一为「自定义skill」（存值仍是「定义skill」，兼容旧工作流）
        self.assertIn('srcTxt = isUser ? "自定义skill" : "内置skill";', js)
        self.assertNotIn('srcTxt = isUser ? "定义skill"', js)
        self.assertIn('_src_txt = "自定义skill" if _src_txt == "定义skill" else _src_txt', _read(PY_FILE))

    def test_custom_sigmas_steps_displayed(self):
        """常规采样 + Sigmas模式=自定义：节点表面的采样步数 = 序列长度 - 1（与后端一致）。"""
        js = _read(JS_FILE)
        self.assertIn('const _isCustSig = !_isSL && String(sd.sigmas_mode || "scheduler") === "custom";', js)
        self.assertIn('String(sd.custom_sigmas || "").split(/[,\\s]+/).filter((x) => x !== "").length', js)
        self.assertIn("(_isCustSig ? Math.max(1, _custSigN - 1) : (sd.steps ?? 4))", js)
        # 后端同规则：一采 custom 走 _sample_av_custom_sigmas（步数 = 序列长度 - 1）
        py = _read(PY_FILE)
        self.assertIn('if str(_sd.get("sigmas_mode") or "scheduler") == "custom":', py)
        self.assertIn("_sample_av_custom_sigmas(", py)

    def test_llm_test_endpoint_and_prompt_ui(self):
        py = _read(PY_FILE)
        self.assertIn('_ui_out["jzl_creator_prompt"] = [_pv_txt]', py)
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.post("/jzl/creator_llm_test")', init)
        self.assertIn("帮我生成一段200字的提示词，展示大写字母JZL悬浮在空中闪着金色光芒。", init)
        self.assertIn("from .nodes_short_drama_creator import _llm_chat, _llm_backend_label, _parse_node_manager_settings", init)
        self.assertIn("run_in_executor(None, _run)", init)

    def test_video_manager_lists_save_dir_directly(self):
        """🎬 生成视频管理：没有「📥 加载视频」目录浏览，直接列出「视频保存目录」里的视频。"""
        js = _read(JS_FILE)
        self.assertNotIn('"📥 加载视频"', js)
        self.assertNotIn('"⬆ 上一层"', js)
        self.assertNotIn('"📂 进入"', js)
        self.assertIn("/jzl/creator_videos?dir=", js)
        # 目录 = 保存目录的文件夹部分，按文件名前缀过滤
        self.assertIn("const shown = jzlSplitOutPrefix(String(readWidgetValue(dirW) ?? \"\") || DEF_DIR);", js)
        self.assertIn('String(v.name || "").startsWith(pre)', js)
        # 宫格：3 列 + 正方形预览（宽度是原 6 列的两倍）；长边填满、短边补黑
        self.assertIn("grid-template-columns:repeat(3,minmax(0,1fr))", js)
        self.assertIn("aspect-ratio:1/1", js)
        self.assertIn("object-fit:contain;display:block;background:#000;", js)
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.get("/jzl/creator_videos")', init)

    def test_swap_nodes_list_save_dir_directly(self):
        """🎭 人物替换 / 视频编辑 的「🎬 生成视频管理」同样直接列出保存目录（无目录浏览）。"""
        am = _read(os.path.join(_ROOT, "js", "asset_manager.js"))
        self.assertIn("function renderOutputVideoBrowser(c, startRel, namePrefix)", am)
        self.assertIn("/jzl/output_videos?dir=", am)
        line = [ln for ln in am.splitlines() if "function renderOutputVideoBrowser" in ln][0]
        seg = am[am.index(line):]
        seg = seg[:seg.index("\n}\n")]
        self.assertNotIn('"⬆ 上一层"', seg)
        self.assertNotIn('"📂 进入"', seg)
        self.assertNotIn('"📥 加载视频"', seg)
        self.assertIn("return loadDir;", seg)
        # 人物替换分支：调用浏览器并把刷新函数接上，然后提前 return（不再用「故事下拉」）
        start = am.index("function renderVideoManagerPanel")
        call = am[start:am.index("// ── 保存模式", start)]
        self.assertIn("refresh = renderOutputVideoBrowser(c, shown.dir, shown.name);", call)
        self.assertIn("return;", call)
        # 后端同时注册两个路径（同一实现）
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.get("/jzl/output_videos")', init)

    def test_sample_mode_chips_inline_without_notes(self):
        """采样解码设置：常规采样 / SelfLift采样 同一排，且不再带后缀说明。"""
        js = _read(JS_FILE)
        panel = js[js.index("function renderPrefPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        self.assertIn('mkModeCb("常规采样", "常规采样");', panel)
        self.assertIn('mkModeCb("SelfLift采样", "SelfLift采样");', panel)
        self.assertIn("flex-wrap:nowrap;", panel)
        self.assertNotIn("常规采样：K采样器", panel)
        self.assertNotIn("SelfLift采样：低分辨率前缀", panel)

    def test_video_manager_has_no_save_mode_options(self):
        """🎬 生成视频管理：不再有「保存模式」选项（恒为分段保存）。"""
        js = _read(JS_FILE)
        panel = js[js.index("function renderVideoManagerPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        for gone in ('"保存模式"', "拼接保存后删除分段视频", "const save = settings.save;"):
            self.assertNotIn(gone, panel, gone)

    def test_reshoot_removed_from_node_surface(self):
        """主界面「🔄 重拍模式」已删除（整套折叠区/运行拦截/锁定逻辑一并移除）。"""
        js = _read(JS_FILE)
        for gone in ("createReshootSection", "openReshootShotEditor", "extractShots",
                     "__reshootState", "__reshootBuildRunPatch", "jzlApplyShotBodies"):
            self.assertNotIn(gone, js, gone)

    def test_no_missing_helpers_after_reshoot_removal(self):
        """前端不得引用未定义函数（删除重拍板块时曾误删 loadManager/loadLists/archiveAssets）。"""
        import re

        def defs(src):
            d = set(re.findall(r"^(?:export )?(?:async )?function (\w+)", src, re.M))
            d |= set(re.findall(r"^(?:export )?(?:const|let|var) (\w+)\s*=", src, re.M))
            return d

        cr = _read(JS_FILE)
        am = _read(os.path.join(_ROOT, "js", "asset_manager.js"))
        missing_used = [n for n in (defs(am) - defs(cr)) if re.search(r"\b%s\s*\(" % re.escape(n), cr)]
        allowed = {"createReshootSection", "openReshootShotEditor", "extractShots",
                   "jzlApplyShotBodies", "renderGenSettingsPanel", "renderOutputVideoBrowser",
                   "RESHOOT_ENDPOINT", "RUN_MODE_TIPS"}
        self.assertEqual([n for n in missing_used if n not in allowed], [])
        for needed in ("loadManager", "loadLists", "archiveAssets", "settingsHookOf"):
            self.assertIn(needed, defs(cr), needed)

    def test_retake_mode_in_video_manager(self):
        """🎬 生成视频管理 → 四个等宽按钮：刷新目录 / 分段重新生成 / 修改提示词 / 重新生成本段。"""
        js = _read(JS_FILE)
        panel = js[js.index("function renderVideoManagerPanel"):]
        panel = panel[:panel.index("\nfunction ")]
        for needle in ('"分段重新生成"', "/jzl/creator_segment_prompt",
                       'cfg.skills.prompt_source = "主界面文本";',
                       'cfg.skills.passthrough_mode = "free";',
                       'setWidgetValue(wTarget, video.rel);'):
            self.assertIn(needle, panel, needle)
        # 四个按钮同排等宽铺满、高度 30px
        self.assertIn('const btnRow = el("div", "display:flex;align-items:stretch;gap:8px;', panel)
        self.assertIn("flex:1 1 0;min-width:0;height:30px;", panel)
        self.assertIn("btnRow.append(btnRefreshDir, btnRetakeMode, btnEditPrompt, btnRetakeSeg);", panel)
        # 刷新目录 / 修改提示词 / 重新生成本段 带表情
        self.assertIn('"🔄 刷新目录"', panel)
        self.assertIn('"📝 修改提示词"', panel)
        self.assertIn('"🔁 重新生成本段"', panel)
        self.assertIn('btnRetakeMode.append(modeCb, el("span", "", "分段重新生成"));', panel)
        # 选中后「修改提示词 / 重新生成本段」与「刷新目录」同款 primary 蓝色；未选中置灰
        self.assertIn('b.style.background = enabled ? "var(--jz-btn-primary)"', panel)
        self.assertIn("paintAction(btnEditPrompt, !!one);", panel)
        self.assertIn("paintAction(btnRetakeSeg, !!one);", panel)
        # 勾选后勾选框变黑（避免橙底橙框）
        self.assertIn('modeCb.style.accentColor = retakeOn ? "#111111" : "#f59e0b";', panel)
        # 未选中视频时「修改提示词 / 重新生成本段」置灰
        self.assertIn("paintAction(btnEditPrompt, !!one);", panel)
        self.assertIn("paintAction(btnRetakeSeg, !!one);", panel)
        # 一次只能选一个分段：选中前先清空
        self.assertIn("picked.clear();          // 分段重新生成模式下一次只能选一个分段", panel)
        self.assertIn('card.setAttribute("data-jzl-rel", v.rel);', panel)
        py = _read(PY_FILE)
        # 每段落盘后写同名 .txt
        self.assertIn("_write_segment_prompt_txt(_sp, raw or h3)", py)
        self.assertIn("def _write_segment_prompt_txt(", py)
        self.assertIn("def _next_retake_filename(", py)
        # 重拍参数 + 执行分支
        self.assertIn('io.String.Input("retake_target"', py)
        self.assertIn('retake_target="",', py)
        self.assertIn("_retake_rel = str(retake_target or \"\")", py)
        self.assertIn("if _retake_rel:", py)
        init = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn('@PromptServer.instance.routes.get("/jzl/creator_segment_prompt")', init)
        self.assertIn('@PromptServer.instance.routes.post("/jzl/creator_segment_prompt")', init)
        self.assertIn('"txt": os.path.isfile(txt)', init)

class PromptActionButtonsTest(unittest.TestCase):
    """删除「常用提示词元素 / 节点使用说明」，把「参考元素切换」变成提示词行的文字小按钮。"""

    def test_prompt_box_uses_text_cursor(self):
        """提示词输入框必须是文本光标（不能被节点容器的小手覆盖）。"""
        js = _read(JS_FILE)
        self.assertIn("cursor:text;", js)
        self.assertIn('promptBox.classList.add("jzl-prompt-box");', js)
        self.assertIn('editor.classList.add("jzl-prompt-box");', js)
        self.assertIn('".jzl-prompt-box,.jzl-prompt-box *{cursor:text !important;}"', js)

    def test_button_bar_no_longer_has_removed_buttons(self):
        js = _read(JS_FILE)
        start = js.index("// 🎬 短剧创作：第一排 2 个")
        block = js[start:js.index(".filter(Boolean)", start)]
        for gone in ("btn_elements", "btn_help", "btn_align", "btn_preference", "btn_gen_settings"):
            self.assertNotIn(gone, block, gone)
        for kept in ("btn_video_params", "btn_prompt_preset", "btn_assets", "btn_prompt",
                     "btn_pref", "btn_video_manager"):
            self.assertIn(kept, block, kept)
        # 第一排 = 视频参数设置 + 参考素材管理（各占半排）；第二排 = 大语言模型配置 / 提示词预设 / 采样解码设置 / 生成视频管理
        self.assertLess(block.index("btn_video_params"), block.index("btn_assets"))
        self.assertLess(block.index("btn_assets"), block.index("btn_prompt"))
        self.assertLess(block.index("btn_prompt"), block.index("btn_prompt_preset"))
        self.assertLess(block.index("btn_prompt_preset"), block.index("btn_pref"))
        self.assertLess(block.index("btn_pref"), block.index("btn_video_manager"))

    def test_prompt_row_has_three_text_buttons(self):
        js = _read(JS_FILE)
        self.assertIn('mkPromptBtn("显示切换"', js)
        self.assertIn('mkPromptBtn("复制文本"', js)
        self.assertIn('mkPromptBtn("放大编辑"', js)
        self.assertIn("pActions.append(pAlign, pCopy, pZoom);", js)
        self.assertIn("pAlign.addEventListener(\"click\", (e) => { e.stopPropagation(); toggleAlignPrompt(self); });", js)
        self.assertIn("self.__btnAlign = pAlign;", js)


class RegistrationTest(unittest.TestCase):
    """node_id 在三处一致，且中英文 locale 都有条目。"""

    def test_node_id_matches_everywhere(self):
        py_src = _read(PY_FILE)
        self.assertIn(f'node_id="{NODE_ID}"', py_src)
        self.assertIn(f'display_name="{DISPLAY_NAME}"', py_src)
        self.assertIn(f'class {NODE_ID}(io.ComfyNode):', py_src)

        init_src = _read(os.path.join(_ROOT, "__init__.py"))
        self.assertIn(f'(".nodes_short_drama_creator", ("{NODE_ID}",))', init_src)
        self.assertIn(f'("{NODE_ID}", "{DISPLAY_NAME}")', init_src)

    def test_locales_have_entry(self):
        for lang in ("zh", "en"):
            path = os.path.join(_ROOT, "locales", lang, "nodeDefs.json")
            data = json.loads(_read(path))
            self.assertIn(NODE_ID, data, lang)
        zh = json.loads(_read(os.path.join(_ROOT, "locales", "zh", "nodeDefs.json")))
        self.assertEqual(zh[NODE_ID]["display_name"], DISPLAY_NAME)


# ── 运行时校验（需要 ComfyUI 环境，没有则跳过，与其它测试一致）────────────────
def _load_mods():
    try:
        sys.path.insert(0, r"Z:\AI_work\ComfyUI")
        import folder_paths  # noqa: F401
    except Exception:
        return None, None
    import importlib
    import types
    if "jzlcreator" not in sys.modules:
        pkg = types.ModuleType("jzlcreator")
        pkg.__path__ = [_ROOT]
        sys.modules["jzlcreator"] = pkg
    try:
        new_mod = importlib.import_module("jzlcreator.nodes_short_drama_creator")
        old_mod = importlib.import_module("jzlcreator.nodes_asset_manager")
        return new_mod, old_mod
    except Exception:
        return None, None


_NEW, _OLD = _load_mods()


def _fld(obj, key):
    """schema 字段兼容读取：老版 ComfyUI 返回 dict，新版返回 io.Schema 对象。"""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _names(items):
    """输入/输出端口名：dict 用 name，io.Input/io.Output 用 id。"""
    out = []
    for it in (items or []):
        if isinstance(it, dict):
            out.append(it.get("name") or it.get("id"))
        else:
            out.append(getattr(it, "id", None) or getattr(it, "name", None))
    return out


@unittest.skipIf(_NEW is None or _OLD is None, "需要 ComfyUI 环境才能加载节点模块")
class SchemaAndPoolTest(unittest.TestCase):
    """schema 与原节点等价；资产池/配置文件与原节点隔离。"""

    def test_schema_matches_original(self):
        new_schema = _NEW.JZL_MiniMaxAssetManagerShortDramaCreator.define_schema()
        old_schema = _OLD.JZL_MiniMaxAssetManagerShortDrama.define_schema()
        # 新版 ComfyUI 的 define_schema 返回 io.Schema 对象（老版本返回 dict）→ 两种都兼容
        self.assertEqual(_fld(new_schema, "node_id"), NODE_ID)
        self.assertEqual(_fld(new_schema, "display_name"), DISPLAY_NAME)
        self.assertEqual(_fld(old_schema, "node_id"), ORIGINAL_NODE_ID)
        # 端口基线一致；短剧创作额外支持「入队重拍」（retake_target），导演台没有
        new_inputs = _names(_fld(new_schema, "inputs"))
        old_inputs = _names(_fld(old_schema, "inputs"))
        self.assertEqual([n for n in new_inputs if n not in old_inputs], ["retake_target"])
        self.assertEqual([n for n in old_inputs if n not in new_inputs], [])
        # 输出有意不同：短剧创作多一个「批量视频」（放在「已处理剧本」上面）
        self.assertEqual(_names(_fld(new_schema, "outputs")), ["videos", "script"])
        self.assertEqual(_names(_fld(old_schema, "outputs")), ["script"])
        self.assertTrue(_fld(_fld(new_schema, "outputs")[0], "is_output_list"))
        self.assertEqual(bool(_fld(new_schema, "is_output_node")),
                         bool(_fld(old_schema, "is_output_node")))

    def test_asset_pool_is_isolated(self):
        self.assertIsNot(_NEW.JZL_ASSET_POOL, _OLD.JZL_ASSET_POOL)
        _NEW.JZL_ASSET_POOL["图片1角色兔子"] = {"kind": "image", "data": "new"}
        self.addCleanup(_NEW.JZL_ASSET_POOL.pop, "图片1角色兔子", None)
        self.assertEqual(_NEW._get_from_pool("图片1角色兔子", kind="image"), "new")
        self.assertIsNone(_OLD.JZL_ASSET_POOL.get("图片1角色兔子"))

    def test_manager_config_file_is_separate(self):
        self.assertNotEqual(_NEW._manager_settings_file(), _OLD._manager_settings_file())


# ── 「设定 / skill 独立」的防回退锁 ───────────────────────────────
# 短剧创作的提示词设定必须用自己的 *_creator 版本；共享版是导演台的文件，改它就会修 A 坏 B。
SHARED_SETTING_MODULES = (
    "presets.script", "presets.prompt_texts_en",
    "sheding.h3_shot_rules", "sheding.skills_loader", "sheding.story_styles",
    "sheding.story_expand_rules", "sheding.prompt_enhancer_rules",
    "sheding.mode_instructions", "sheding.decompose_rules",
)


class SettingsIsolationTest(unittest.TestCase):
    """短剧创作只用自己的设定文件，且 ScriptProcessor 必须真的调用注入的 builder。"""

    def test_no_import_of_shared_setting_modules(self):
        for node in ast.walk(ast.parse(_read(PY_FILE))):
            mods = []
            if isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            for m in mods:
                self.assertNotIn(m, SHARED_SETTING_MODULES,
                                 f"{os.path.basename(PY_FILE)}:{getattr(node, 'lineno', '?')} "
                                 f"不得 import 共享设定 {m}（应用对应的 *_creator 版本）")

    def test_uses_own_setting_files(self):
        src = _read(PY_FILE)
        self.assertIn("from .presets.script_creator import build_shot_prompt", src)
        self.assertIn("from .sheding.skills_loader_creator import", src)
        self.assertIn("from .sheding.story_styles_creator import", src)

    def test_enhancer_gets_own_rules_module(self):
        """润色节点本身可复用（节点逻辑），但它的「润色设定」必须由短剧创作注入自己的模块。"""
        src = _read(PY_FILE)
        self.assertIn("prompt_enhancer_rules_creator as _enh_rules", src)
        self.assertIn("rules_mod=_enh_rules", src)
        enh = _read(os.path.join(_ROOT, "nodes_prompt_enhancer.py"))
        self.assertIn("rules_mod=None", enh)
        self.assertNotIn("system_prompt = build_enhancer_prompt(", enh)

    def test_script_processor_calls_injected_builder(self):
        """历史 bug：import 改成了别名 prompt_builder，调用处还写 build_shot_prompt → NameError。"""
        src = _read(os.path.join(_ROOT, "nodes_llama.py"))
        self.assertIn("prompt_builder=None", src)
        self.assertIn("build_shot_prompt as prompt_builder", src)
        self.assertIn("system_prompt = prompt_builder(", src)
        self.assertNotIn("system_prompt = build_shot_prompt(", src)


class TextOnlyOutputTest(unittest.TestCase):
    """「仅提示词生成」必须正常向下游输出文本（不能用 block_execution，否则下游收不到）。"""

    def test_text_only_does_not_block_execution(self):
        py = _read(PY_FILE)
        i = py.index('if bool(manager.get("text_only")):')
        seg = py[i:i + 900]
        code = "\n".join(ln for ln in seg.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("block_execution", code,
                         "仅提示词生成不能用 block_execution —— 会中断整条工作流，下游拿不到「已处理剧本」")
        self.assertIn("return io.NodeOutput([], _pv", code)

    def test_text_only_ships_prompt_text(self):
        py = _read(PY_FILE)
        i = py.index('if bool(manager.get("text_only")):')
        seg = py[i:i + 700]
        self.assertIn('"jzl_creator_prompt": [_pv]', seg)


if __name__ == "__main__":
    unittest.main()

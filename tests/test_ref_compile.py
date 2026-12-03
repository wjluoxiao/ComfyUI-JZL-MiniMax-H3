# -*- coding: utf-8 -*-
"""@引用编译层（sheding/ref_compile.py）单元测试。

覆盖：编号/排序/配额/回写/未知引用/老剧本透传/音频去重。
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)


def _load():
    """优先按包导入（ComfyUI 环境）；否则退化成直接按文件加载（纯函数，无 comfy 依赖）。"""
    try:
        sys.path.insert(0, r"Z:\AI_work\ComfyUI")
        import folder_paths  # noqa: F401
        import importlib
        import types
        if "jzlswap" not in sys.modules:
            pkg = types.ModuleType("jzlswap")
            pkg.__path__ = [_ROOT]
            sys.modules["jzlswap"] = pkg
        return importlib.import_module("jzlswap.sheding.ref_compile")
    except Exception:
        pass
    try:
        import importlib.util
        path = os.path.join(_ROOT, "sheding", "ref_compile.py")
        spec = importlib.util.spec_from_file_location("ref_compile", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_RC = _load()


def _meta(**over):
    base = {
        "场景A": {"kind": "image", "name": "月夜竹林"},
        "角色A": {"kind": "image", "name": "张伟"},
        "角色B": {"kind": "image", "name": "小雨"},
        "道具A": {"kind": "image", "name": "青铜剑"},
        "构A": {"kind": "image", "name": "机位参考"},
        "视频A": {"kind": "video", "name": "拔剑动作"},
        "视频B": {"kind": "video", "name": "跟拍"},
        "音色A": {"kind": "audio", "name": "张伟音色"},
        "音色B": {"kind": "audio", "name": "小雨音色"},
    }
    base.update(over)
    return base


BLOCK = """[SHOT_START]
### Video_001
**角色**: @角色A、@角色B
**场景**: @场景A
**道具**: @道具A

===H3_PROMPT===
subject_definitions:
<Subject 1> 是 @场景A 中的月夜竹林。
<Subject 2> 是 @角色A 中的张伟。
<Subject 3> 是 @角色B 中的小雨。
@音色A 是 <Subject 2> 的音色参考。

retention_analysis:
<Subject 1> (出现在 [Shot 1]): fully_preserved - 竹林。

detailed_description:
[Shot 1] <Subject 2> 拔剑指向 <Subject 3>，动作参考 @视频A。

overall_soundscape: 夜风。

non_diegetic_music: N/A
[SHOT_END]"""


@unittest.skipIf(_RC is None, "需要 ref_compile 模块")
class RefCompileTest(unittest.TestCase):

    def test_basic_compile_numbers_and_slots(self):
        out, reports, errs = _RC.compile_script(BLOCK, _meta())
        self.assertEqual(errs, [])
        self.assertEqual(len(reports), 1)
        # 分段信息头 → 素材名
        self.assertIn("**角色**: 张伟、小雨", out)
        self.assertIn("**场景**: 月夜竹林", out)
        # 正文 → 官方标签
        self.assertIn("<Picture 1>", out)
        self.assertNotIn("@角色A", out)
        self.assertNotIn("@场景A", out)
        # 三个 INSTRUCTION 块由代码生成
        self.assertIn('"场景:场景A"', out)
        self.assertIn('"角色:角色A"', out)
        self.assertIn('"视频:视频A"', out)
        self.assertIn('"音频:音色A"', out)
        self.assertEqual(out.count("===SCENE_INSTRUCTION==="), 1)
        self.assertEqual(out.count("===VIDEO_INSTRUCTION==="), 1)
        self.assertEqual(out.count("===AUDIO_INSTRUCTION==="), 1)
        self.assertTrue(out.rstrip().endswith("[SHOT_END]"))

    def test_slots_follow_material_type_order(self):
        """排序铁律：按素材类型（角色 → 场景 → 道具 → 分镜 → 其他），与节点 _SLOT_TYPE_ORDER 一致。"""
        _out, reports, _ = _RC.compile_script(BLOCK, _meta())
        slots = reports[0]["slots"]["image"]
        self.assertEqual(slots[:2], ["角色A", "角色B"], slots)
        self.assertIn("场景A", slots)

    def test_picture_number_matches_slot_index(self):
        """<Picture N> 必须 = slots 下标 + 1（本次编译的核心保证）。"""
        out, reports, _ = _RC.compile_script(BLOCK, _meta())
        idx = reports[0]["slots"]["image"].index("角色A") + 1
        self.assertIn(f"<Picture {idx}>", out)
        self.assertIn("<Subject 2> 是 <Picture %d> 中的张伟" % idx, out)

    def test_over_limit_images_aborts(self):
        meta = _meta()
        names = []
        for i, L in enumerate("ABCDEFGHIJKL"):
            meta[f"角色{L}"] = {"kind": "image", "name": f"角色{L}名"}
            names.append("@" + f"角色{L}")
        blk = ("[SHOT_START]\n### Video_001\n**角色**: " + "、".join(names)
               + "\n===H3_PROMPT===\nsubject_definitions:\n"
               + "".join(f"<Subject {i+1}> 是 @角色{L}。\n" for i, L in enumerate("ABCDEFGHIJKL"))
               + "[SHOT_END]")
        _out, _rep, errs = _RC.compile_script(blk, meta)
        self.assertTrue(errs, "超过 9 张图必须报错")
        self.assertIn("超过官方编码上限 9", errs[0])
        self.assertIn("@角色L", errs[0])
        msg = _RC.format_errors(errs)
        self.assertIn("已中止", msg)
        self.assertIn("处置建议", msg)

    def test_over_limit_videos_and_audios_abort(self):
        meta = _meta()
        for L in "BCD":
            meta[f"视频{L}"] = {"kind": "video", "name": f"v{L}"}
            meta[f"音色{L}"] = {"kind": "audio", "name": f"a{L}"}
        blk = ("[SHOT_START]\n### Video_001\n**视频**: @视频A、@视频B、@视频C、@视频D\n"
               "**音频**: @音色A、@音色B、@音色C、@音色D\n"
               "===H3_PROMPT===\ndetailed_description:\n[Shot 1] x\n[SHOT_END]")
        _out, _rep, errs = _RC.compile_script(blk, meta)
        joined = "\n".join(errs)
        self.assertIn("视频 4 条，超过官方编码上限 3", joined)
        self.assertIn("音频 4 条，超过官方编码上限 3", joined)

    def test_unknown_slot_is_dropped_not_aborted(self):
        """LLM 幻觉出的槽位（库里根本没有）→ 丢弃并记进 dropped，绝不中止出片。

        超配额才硬报错中止；「这个槽位不存在」只是模型多写了一个，不该让整片跑不出来。
        """
        blk = BLOCK.replace("@角色A", "@角色Z")
        out, reports, errs = _RC.compile_script(blk, _meta())
        self.assertEqual(errs, [])
        self.assertIn("@角色Z", (reports[0].get("dropped") or []))
        self.assertNotIn("@角色Z", out)

    def test_material_name_gets_resolved_to_slot(self):
        """LLM 偶尔写 @孙悟空 而不是 @角色A —— 素材名唯一时自动纠正。"""
        blk = BLOCK.replace("@角色A", "@张伟")
        out, _rep, errs = _RC.compile_script(blk, _meta())
        self.assertEqual(errs, [])
        self.assertIn("<Picture", out)

    def test_compiled_script_passes_through(self):
        """已编译剧本（没有 @引用）原样返回，不报错 —— 兼容老剧本与手工编辑。"""
        src = "[SHOT_START]\n### Video_001\n<Picture 1> 已编译\n[SHOT_END]"
        out, reports, errs = _RC.compile_script(src, _meta())
        self.assertEqual(errs, [])
        self.assertEqual(reports, [])
        self.assertIn("<Picture 1>", out)

    def test_audio_duplicate_label_collapsed(self):
        blk = BLOCK.replace("@音色A 是 <Subject 2> 的音色参考。",
                            "<Audio 1> 是 <Subject 2> 的音色参考，取自 @音色A。")
        out, _rep, _err = _RC.compile_script(blk, _meta())
        self.assertNotIn("取自 <Audio 1>", out)

    def test_old_instruction_blocks_are_replaced(self):
        blk = BLOCK.replace("[SHOT_END]",
                            '===SCENE_INSTRUCTION===\n{"slots":["角色:角色B"]}\n[SHOT_END]')
        out, reports, _ = _RC.compile_script(blk, _meta())
        self.assertEqual(out.count("===SCENE_INSTRUCTION==="), 1)
        # 以 @引用 为准（按素材类型排序 → 角色在最前），不是旧 slots 里写的 角色B
        self.assertEqual(reports[0]["slots"]["image"][:2], ["角色A", "角色B"])

    def test_fullwidth_at_sign_normalized(self):
        blk = BLOCK.replace("@角色A", "＠角色A")
        out, _rep, errs = _RC.compile_script(blk, _meta())
        self.assertEqual(errs, [])
        self.assertNotIn("＠", out)

    def test_report_lines_are_compact(self):
        _out, reports, _ = _RC.compile_script(BLOCK, _meta())
        lines = _RC.format_report(reports)
        self.assertEqual(len(lines), 1)
        self.assertIn("图 ", lines[0])
        self.assertIn("音频 ", lines[0])


class StoryGroundingTest(unittest.TestCase):
    """所见即所得：故事没写到的素材不许被引用；同一句台词只该出现一次。"""

    STORY = "小兔子和土拨鼠在菜园晒太阳，小兔子说：“天气真好啊！”土拨鼠摸摸头说：“是啊，真舒服！”"
    META = {
        "角色A": {"kind": "image", "name": "小兔子"},
        "角色B": {"kind": "image", "name": "土拨鼠"},
        "场景A": {"kind": "image", "name": "菜园"},
        "道具A": {"kind": "image", "name": "玩具刀"},
    }
    BLOCK = """[SHOT_START]
### Video_001
**角色**: @角色A、@角色B
**场景**: @场景A
**道具**: @道具A

===H3_PROMPT===
subject_definitions:
<Subject 1> 是 @场景A 中的菜园。
<Subject 2> 是 @角色A 中的小兔子。
<Subject 3> 是 @角色B 中的土拨鼠。

detailed_description:
[Shot 1] @角色A 右手横握 @道具A 指向远方，@角色B 摸摸头。
<d>[中文] 天气真好啊！</d>
[Shot 2] @角色B 继续摸头。
<d>[中文] 是啊，真舒服！</d>
[Shot 3] @角色B 站着。
<d>[中文] 是啊，真舒服！</d>

overall_soundscape: 风声。
[SHOT_END]"""

    def test_story_mentions(self):
        self.assertTrue(_RC.story_mentions("菜园", self.STORY))
        self.assertTrue(_RC.story_mentions("小兔子", self.STORY))
        self.assertTrue(_RC.story_mentions("玩具刀", ""))          # 无故事文本 → 不判定
        self.assertFalse(_RC.story_mentions("玩具刀", self.STORY))  # 故事里一个字都没有
        self.assertFalse(_RC.story_mentions("玩具刀", "土拨鼠在菜园晒太阳"))

    def test_irrelevant_material_is_dropped(self):
        """故事没写到的道具必须被剔除，且不影响正文与调度指令的一致性。"""
        out, reports, errs = _RC.compile_script(self.BLOCK, self.META, story=self.STORY)
        self.assertEqual(errs, [])
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["slots"]["image"], ["角色A", "角色B", "场景A"])
        self.assertTrue(reports[0].get("irrelevant"))
        self.assertNotIn("道具A", out)
        self.assertIn('"slots":["角色:角色A","角色:角色B","场景:场景A"]', out)
        # 故事里确实用到的素材不能被误删
        self.assertIn("角色A", reports[0]["slots"]["image"])
        self.assertIn("场景A", reports[0]["slots"]["image"])

    def test_repeated_dialogue_detected(self):
        out, _reports, _errs = _RC.compile_script(self.BLOCK, self.META, story=self.STORY)
        dup = _RC.find_repeated_dialogue(out)
        self.assertEqual(dup, {"[中文] 是啊，真舒服！": 2})
        self.assertEqual(_RC.find_repeated_dialogue("<d>只出现一次</d>"), {})


if __name__ == "__main__":
    unittest.main()

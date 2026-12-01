# -*- coding: utf-8 -*-
"""「短剧创作」内置拆解 skill 的结构与内容契约（防矛盾/防重复回归）。

背景：该 skill 只负责强化层（怎么分情节/分镜/把文字变画面），输出格式与强制层规范
由系统骨架（presets/script.py + sheding/h3_shot_rules.py）负责。历史上出现过：
  1) 前面写「[Shot N] 是润色阶段的事」、后面又要求「拆解阶段就要算切镜预算」；
  2) 段级「相邻分段不能同景别」与「同场景保持一致」互相打架；
  3) 「禁止超过 2 个角色」与纯拆解铁律（严禁删改角色）打架；
  4) 把强制层规则整段抄进来，导致双份维护 + CRITICAL 泛滥。
"""
import os
import re
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(_ROOT, "skills", "jzl_creator", "mode", "10-标准拆解.md")


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _zh(text):
    i = text.index("<!-- JZL:LANG:ZH -->")
    j = text.index("<!-- JZL:LANG:EN -->")
    return text[i:j]


def _en(text):
    return text[text.index("<!-- JZL:LANG:EN -->"):]


class DecomposeSkillContentTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(SKILL)
        self.zh = _zh(self.text)
        self.en = _en(self.text)

    def test_markers_intact(self):
        self.assertEqual(self.text.count("<!-- JZL:LANG:ZH -->"), 1)
        self.assertEqual(self.text.count("<!-- JZL:LANG:EN -->"), 1)
        self.assertEqual(self.text.count("<!-- JZL:TASK -->"), 2)
        self.assertEqual(self.text.count("<!-- JZL:RULES -->"), 2)
        # TASK 必须在 RULES 之前（TASK 注入【任务】，RULES 注入执行清单）
        for seg in (self.zh, self.en):
            self.assertLess(seg.index("<!-- JZL:TASK -->"), seg.index("<!-- JZL:RULES -->"))

    def test_no_shot_stage_contradiction(self):
        """[Shot N] 归拆解阶段：不得再出现「润色阶段」这套旧说法。"""
        self.assertNotIn("润色阶段", self.text)
        self.assertNotIn("polish stage", self.en.lower())
        self.assertIn("分段分的是情节", self.zh)
        self.assertIn("[Shot N] 分的是镜头", self.zh)
        self.assertIn("Segments split the plot", self.en)
        self.assertIn("[Shot N] split the camera", self.en)

    def test_no_hardcoded_section_numbers(self):
        """禁止硬编码外部章节号（§2.5 已不存在；锚点表格式一律交给系统）。"""
        self.assertNotIn("§2.5", self.text)
        self.assertNotIn("§4.0", self.text)
        self.assertNotIn("§4.0b", self.text)
        # 也不再依赖后端注入的 {Seam_*} 占位符（内置/自定义 skill 必须等价）
        self.assertNotIn("{Seam_", self.text)

    def test_two_character_rule_is_shot_level(self):
        """多人同镜：降级为单镜构图建议，且严禁因此删角色。"""
        self.assertIn("不超过 2 人", self.zh)
        self.assertIn("严禁为了这条删减原文角色", self.zh)
        self.assertNotIn("禁止超过2个角色同时出现在同一段中", self.text)
        self.assertNotIn("禁止超过 2 个角色同时出现在同一段中", self.text)
        self.assertIn("never drop source characters", self.en)

    def test_shot_size_rule_is_shot_level(self):
        """景别递进改成镜头级（防跳切），不再要求「相邻分段不同景别」这种段级硬约束。"""
        self.assertIn("相邻 [Shot N]", self.zh)
        self.assertIn("避免同机位同景别硬切", self.zh)
        self.assertNotIn("相邻分段不能使用相同景别", self.text)
        self.assertIn("Adjacent [Shot N]", self.en)
        # 一镜到底/单镜分段豁免（否则与「一镜到底」偏好死锁）
        self.assertIn("单镜分段 / 一镜到底例外", self.zh)
        self.assertIn("Single-shot / one-take exception", self.en)
        self.assertNotIn("至少 2 种景别", self.text)
        self.assertNotIn("at least 2 sizes", self.text)

    def test_action_field_and_density_are_not_in_conflict(self):
        """「1~3 句」只约束动作描述字段；单镜内的复杂动作允许空行分拍。"""
        self.assertIn("**动作描述**字段", self.zh)
        self.assertIn("the **Action** field", self.en)
        self.assertIn("要么切镜，要么在镜内用空行分拍", self.zh)
        self.assertIn("either gets a cut or is written as blank-line-separated beats", self.en)
        # 旧的“禁 2 秒复杂动作 / 只切一次”死锁写法已移除
        self.assertNotIn("禁止一个镜头里塞两秒以上的连续复杂动作", self.text)
        self.assertNotIn("同一个动作只切一次", self.text)

    def test_state_wording_is_precise(self):
        """状态：不是笼统“只增不减”（特效会散、道具会易手），而是“严禁无因变化”。"""
        self.assertIn("状态严禁无因变化", self.zh)
        self.assertIn("State never changes without cause", self.en)
        self.assertNotIn("状态只增不减", self.text)
        self.assertNotIn("State only accumulates", self.text)

    def test_fact_density_is_graded(self):
        self.assertIn("按节奏分级", self.zh)
        self.assertIn("0.5~1 个/秒", self.zh)
        self.assertIn("Fact density scales with rhythm", self.en)
        self.assertIn("0.5~1 per second", self.en)
        self.assertIn("0.5~1 per second", self.en)

    def test_ratio_is_reference_only(self):
        self.assertIn("参考比例", self.zh)
        self.assertIn("优先保证每个情节段落完整", self.zh)
        self.assertIn("Reference ratio", self.en)

    def test_first_second_dialogue_fallback(self):
        self.assertIn("严禁删改、吞掉或压缩原文台词", self.zh)
        self.assertIn("原文自带的对白", self.zh)
        self.assertIn("never delete, swallow or compress source dialogue", self.en)

    def test_slim_and_low_emphasis(self):
        """瘦身：正文明显变短；CRITICAL / 铁律 不再泛滥。"""
        self.assertLessEqual(len(self.zh), 6200, len(self.zh))
        self.assertLessEqual(len(self.text), 13500, len(self.text))
        self.assertLessEqual(self.text.count("CRITICAL"), 6, self.text.count("CRITICAL"))
        self.assertLessEqual(self.text.count("违反即"), 2, self.text.count("违反即"))
        self.assertIn("纯拆解红线（P0", self.zh)
        self.assertIn("Pure-decomposition red lines (P0", self.en)

    def test_loader_splits_task_and_rules(self):
        """按语言切段后，parse_mode_skill 必须给出非空 task + rules（且无残留占位符）。"""
        import sys
        sys.path.insert(0, _ROOT)
        from sheding import skills_loader_creator as skc

        for lang in ("zh", "en"):
            raw = skc.read_skill("mode", skc.default_skill_id("mode"), lang=lang)
            task, rules = skc.parse_mode_skill(raw)
            self.assertTrue(task.strip(), lang)
            self.assertTrue(rules.strip(), lang)
            self.assertNotIn("{Seam_", task + rules)
            self.assertIn("{Segment_Count}", task, lang)


    def test_forced_layer_shot_size_has_one_take_exception(self):
        """强制层审查项也必须承认单镜/一镜到底例外，否则与 skill 豁免互相抵消。"""
        script = _read(os.path.join(_ROOT, "presets", "script.py"))
        self.assertIn("单镜分段 / 一镜到底例外", script)
        en = _read(os.path.join(_ROOT, "presets", "prompt_texts_en.py"))
        self.assertIn("single-shot / one-take exception", en)


class SkillBoundaryTest(unittest.TestCase):
    """边界：「短剧创作」只用自己的专属 skill 目录，绝不读共享 skill。"""

    def _py(self, *parts):
        return _read(os.path.join(_ROOT, *parts))

    def test_creator_only_uses_own_skill_loader(self):
        py = self._py("nodes_short_drama_creator.py")
        self.assertIn("from .sheding.skills_loader_creator import", py)
        for shared in ("sheding.skills_loader import", "from .sheding import skills_loader",
                       "from .sheding.skills_loader_creator import *"):
            self.assertNotIn(shared, py, shared)

    def test_default_skill_is_own_builtin_even_when_unselected(self):
        """面板下拉没手动选文件时，也必须用专属默认 skill（不能返回空 → 落到共享目录旧版）。"""
        py = self._py("nodes_short_drama_creator.py")
        seg = py[py.index("def _resolve_mode_skill("):]
        seg = seg[:seg.index("\ndef ")]
        self.assertIn('_sid = default_skill_id("mode")', seg)
        self.assertIn("read_skill(\"mode\", _sid, lang=lang)", seg)
        # 不允许「mode_skill 为空 → 直接返回空」这种回落共享目录的写法
        self.assertNotIn('if not cfg["mode_skill"]:\n        return ("", "")', seg)

    def test_forced_layer_still_owns_format_and_density(self):
        script = self._py("presets", "script.py")
        for needle in ("固定 ref2va（无首帧/尾帧锚定）", "三段复述一致", "声音两字段",
                       "视觉锚点表", "状态账本", "无因变化四禁"):
            self.assertIn(needle, script, needle)
        rules = self._py("sheding", "h3_shot_rules.py")
        for needle in ("### 4.0 视觉锚点表", "### 4.0b 状态账本", "### 4.2 H3 提示词"):
            self.assertIn(needle, rules, needle)


if __name__ == "__main__":
    unittest.main()

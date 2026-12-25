"""「JZL - 🎆 MiniMax H3 特效触发」测试。

覆盖新行为：
1. 严格复刻 ComfyUI 的 embedding 解析规则（embedding: 前要空白、名字只剥逗号不剥句号）；
2. 句号坑能被识别出来（否则会静默失效）；
3. 自动识别 embeddings 目录里头部含 qwen3vl_32b 的 safetensors，并排除非 MiniMax 文件；
4. 备注名持久化；
5. 节点注册一致性（__init__.py 的表 / 前端常量 / 节点类）。
"""

import importlib.util
import json
import os
import re
import struct
import tempfile
import unittest


def _load_module():
    module_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "nodes_minimax_effects.py")
    spec = importlib.util.spec_from_file_location("jzl_nodes_minimax_effects", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = _load_module()


def _write_fake_safetensors(path, keys):
    header = {k: {"dtype": "BF16", "shape": [1, 4], "data_offsets": [0, 0]} for k in keys}
    raw = json.dumps(header).encode("utf-8")
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(raw)))
        f.write(raw)


class TestEmbeddingParsing(unittest.TestCase):
    def test_start_of_string_is_recognized(self):
        self.assertEqual(M.extract_embedding_refs("embedding:foo bar"), ["foo"])

    def test_preceded_by_space_is_recognized(self):
        self.assertEqual(M.extract_embedding_refs("a shot, embedding:foo and text"), ["foo"])

    def test_no_whitespace_before_is_not_recognized(self):
        # ComfyUI 的正则是 (?<=\s)embedding: —— 前面没空白就不算
        self.assertEqual(M.extract_embedding_refs("burst,embedding:foo"), [])

    def test_period_is_kept_in_name(self):
        # 名字只到空白为止：句号会被并进名字（这是官方模板的坑）
        self.assertEqual(M.extract_embedding_refs("a, embedding:foo. More text"), ["foo."])

    def test_comma_is_kept_in_raw_token(self):
        self.assertEqual(M.extract_embedding_refs("a, embedding:foo, more"), ["foo,"])

    def test_multiple_refs(self):
        text = "x embedding:aa y embedding:bb, end"
        self.assertEqual(M.extract_embedding_refs(text), ["aa", "bb,"])


class TestAnalyzePrompt(unittest.TestCase):
    def test_comma_reference_is_ok(self):
        report = M.analyze_prompt_embeddings("x embedding:foo, y", {"foo"})
        self.assertEqual(report["ok"], ["foo"])
        self.assertEqual(report["unknown"], [])
        self.assertEqual(report["period_trap"], [])

    def test_period_reference_is_flagged_as_trap(self):
        report = M.analyze_prompt_embeddings("x embedding:foo. y", {"foo"})
        self.assertEqual(report["ok"], [])
        self.assertEqual(len(report["period_trap"]), 1)
        self.assertEqual(report["period_trap"][0]["raw"], "foo.")
        self.assertEqual(report["period_trap"][0]["suggestion"], "foo")

    def test_unknown_reference(self):
        report = M.analyze_prompt_embeddings("x embedding:missing, y", {"foo"})
        self.assertEqual(report["unknown"], ["missing"])
        self.assertEqual(report["period_trap"], [])


class TestScanAndNotes(unittest.TestCase):
    def test_official_list_has_ten(self):
        self.assertEqual(len(M.OFFICIAL_EFFECTS), 10)
        self.assertEqual(len(M.OFFICIAL_EXAMPLES), 10)
        self.assertIn("minimaxh3_art_is_explosion", M.OFFICIAL_EFFECTS)
        self.assertIn("minimaxh3_truman_show", M.OFFICIAL_EFFECTS)
        self.assertIn("minimaxh3_art_is_explosion", M.OFFICIAL_EXAMPLES)
        self.assertIn("minimaxh3_truman_show", M.OFFICIAL_EXAMPLES)
        for name, prompt in M.OFFICIAL_EXAMPLES.items():
            self.assertIn(f"embedding:{name}", prompt)
            self.assertRegex(prompt, rf"embedding:{re.escape(name)},")
            self.assertIn("Hollywood", prompt)
            self.assertIn("color grade", prompt)
            self.assertIn("atmosphere", prompt)
            self.assertTrue("camera" in prompt.lower() or "lens" in prompt.lower())

    def test_scan_filters_to_minimax_embeddings(self):
        with tempfile.TemporaryDirectory() as tmp:
            nested = os.path.join(tmp, "MiniMax-H3", "MiniMax-H3")
            os.makedirs(nested)
            _write_fake_safetensors(os.path.join(nested, "my_effect.safetensors"), ["qwen3vl_32b"])
            _write_fake_safetensors(os.path.join(tmp, "sd_embed.safetensors"), ["clip_l"])

            orig_dirs, orig_file = M._embeddings_dirs, M._notes_file
            try:
                M._embeddings_dirs = lambda: [tmp]
                M._notes_file = lambda: os.path.join(tmp, "notes.json")
                effects = M.list_minimax_effects()
            finally:
                M._embeddings_dirs, M._notes_file = orig_dirs, orig_file

            names = [e["name"] for e in effects]
            self.assertIn("my_effect", names)
            self.assertNotIn("sd_embed", names)

    def test_note_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = M._notes_file
            try:
                M._notes_file = lambda: os.path.join(tmp, "notes.json")
                result = M.save_effect_note("my_effect", "我的自定义特效")
                self.assertTrue(result["ok"])
                self.assertEqual(M._read_notes().get("my_effect"), "我的自定义特效")
                # 空备注 = 清除
                M.save_effect_note("my_effect", "")
                self.assertNotIn("my_effect", M._read_notes())
            finally:
                M._notes_file = orig


class TestRegistrationConsistency(unittest.TestCase):
    def test_init_registers_node_and_js_exists(self):
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, "__init__.py"), encoding="utf-8") as f:
            init_src = f.read()
        self.assertIn("JZL_MiniMaxH3EffectInjector", init_src)
        self.assertIn('".nodes_minimax_effects"', init_src)
        js_path = os.path.join(root, "js", "minimax_effects.js")
        self.assertTrue(os.path.isfile(js_path))
        with open(js_path, encoding="utf-8") as f:
            js_src = f.read()
        self.assertIn('const NODE_TYPE = "JZL_MiniMaxH3EffectInjector"', js_src)
        self.assertIn('const TEXT_WIDGET = "prompt_text"', js_src)
        self.assertIn('if (eff.example)', js_src)
        self.assertIn('el("button", CSS_BTN + "flex:0 0 auto;", "示例")', js_src)


if __name__ == "__main__":
    unittest.main()

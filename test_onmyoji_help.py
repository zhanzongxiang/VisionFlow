# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox

from onmyoji_forms import SchemaEditor
from onmyoji_help import choice_label, field_help, field_label
from onmyoji_node_ui import OnmyojiNodeEditor, TaskOptionsDialog
from onmyoji_nodes import task_node
from onmyoji_schema import catalog, task_rows


def schema_nodes(schema, node=None, path=()):
    node = schema if node is None else node
    if "$ref" in node:
        node = {**schema["$defs"][node["$ref"].split("/")[-1]],
                **{key: value for key, value in node.items() if key != "$ref"}}
    if path:
        yield path, node
    for key, definition in node.get("properties", {}).items():
        yield from schema_nodes(schema, definition, (*path, key))


class HelpTextTests(unittest.TestCase):
    def test_every_task_and_shared_field_has_readable_chinese_help(self):
        count = 0
        for name, row in {**task_rows(), **catalog()["shared"]}.items():
            for path, definition in schema_nodes(row["schema"]):
                with self.subTest(context=name, path=path):
                    self.assertRegex(field_label(path[-1]), r"[\u4e00-\u9fff]")
                    if definition.get("type") == "object":
                        continue
                    count += 1
                    text = field_help(path, definition, context=name)
                    self.assertRegex(text, r"[\u4e00-\u9fff]")
                    self.assertGreater(len(text), 8)
                    self.assertNotRegex(text, r"_help\b|<[a-zA-Z][^>]*>")
                    for value in definition.get("enum", []):
                        self.assertNotRegex(choice_label(path[-1], value),
                                            r"costume_|green_left|ATTACK_|_help\b")
        self.assertGreater(count, 1000)

    def test_dungeon_units_and_context_are_not_confused(self):
        text = field_help(("orochi_config", "limit_time"), {}, context="Orochi")
        self.assertIn("30 分钟", text)
        self.assertIn("先到者", text)
        self.assertIn("0 不代表无限", field_help(("orochi_config", "limit_count"), {}))
        self.assertIn("觉醒材料", field_help(("evo_zone_config", "soul_buff_enable"), {},
                                       context="EvoZone"))
        self.assertIn("御魂掉落", field_help(("orochi_config", "soul_buff_enable"), {},
                                       context="Orochi"))
        self.assertIn("暂未实现", field_help(("evo_zone_config", "user_status"), {},
                                       context="EvoZone"))
        self.assertIn("间隔", field_help(("scheduler", "server_update"), {}))
        self.assertIn("毫秒", field_help(("debug_config", "hya_interval"), {}))

    def test_adapter_help_does_not_promise_unimplemented_host_controls(self):
        for path in (("device", "serial"), ("device", "control_method"),
                     ("optimization", "queue_mode"), ("anti_ban", "sleep_start"),
                     ("desktop", "enable")):
            with self.subTest(path=path):
                text = field_help(path, {}, context="script")
                self.assertRegex(text, "当前|暂不支持")
        self.assertIn("未接管", field_help(("team_flow", "broker"), {}, context="global_game"))
        self.assertIn("FP32", field_help(("hyakkiyakou_models", "model_precision"), {}))
        self.assertIn("不能留空", field_help(("scheduler", "next_run"), {}))


class HelpUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_help_follows_controls_and_is_never_saved_as_configuration(self):
        row = task_rows()["Sougenbi"]
        editor = SchemaEditor(row["schema"], row["defaults"], context="Sougenbi")
        self.addCleanup(editor.deleteLater)
        editor.resize(480, 600)
        editor.show()
        self.qt.processEvents()
        self.assertEqual(editor.value(), row["defaults"])
        self.assertEqual(set(dict(editor.fields)), set(editor.help_labels))
        for path, control in editor.fields:
            note = editor.help_labels[path]
            self.assertEqual(control.accessibleDescription(), note.text())
            self.assertTrue(note.wordWrap())
            self.assertEqual(note.textFormat(), Qt.PlainText)
            if control.isVisible():
                self.assertGreaterEqual(note.y(), control.y() + control.height())
        toggle = dict(editor.fields)[("sougenbi_config", "buff_gold_50_click")]
        self.assertIsInstance(toggle, QCheckBox)
        self.assertNotIn("次数", toggle.accessibleName())
        toggle.setChecked(True)
        self.assertTrue(editor.value()["sougenbi_config"]["buff_gold_50_click"])
        self.assertTrue(any(not section.button.isChecked() for section in editor.sections))
        collapsed = next(section for section in editor.sections if not section.button.isChecked())
        collapsed.button.click()
        self.qt.processEvents()
        self.assertTrue(collapsed.body.isVisible())
        self.assertTrue(editor.value()["sougenbi_config"]["buff_gold_50_click"])

    def test_task_and_related_forms_get_the_correct_help_context(self):
        dialog = TaskOptionsDialog("Orochi", task_node()["options"])
        self.addCleanup(dialog.deleteLater)
        related = dialog.editor.related_box
        related.setCurrentIndex(related.findData("EvoZone"))
        editor = dialog.editor.related_editor
        note = editor.help_labels[("evo_zone_config", "soul_buff_enable")]
        self.assertIn("觉醒材料", note.text())
        original = dialog.editor.editors["config"]
        self.assertIn("御魂掉落", original.help_labels[("orochi_config", "soul_buff_enable")].text())
        dialog.accept()
        self.assertEqual(dialog.options["config"], task_node()["options"]["config"])

    def test_compact_inspector_explains_account_preview_and_input_budget(self):
        editor = OnmyojiNodeEditor()
        self.addCleanup(editor.deleteLater)
        editor.resize(242, 1100)
        editor.show()
        self.qt.processEvents()
        self.assertEqual(len(editor.help_labels), 6)
        self.assertIn("不会自动登录", editor.help_labels["account"].text())
        self.assertIn("不发送操作", editor.help_labels["mode"].text())
        self.assertIn("多次输入", editor.help_labels["max_clicks"].text())
        for note in editor.help_labels.values():
            self.assertLessEqual(note.width(), editor.width())
            self.assertGreaterEqual(note.height(), note.heightForWidth(note.width()))
        self.assertEqual(editor.value()["options"], task_node()["options"])


if __name__ == "__main__":
    unittest.main()

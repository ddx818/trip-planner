"""JSON 解析三层 fallback 逻辑测试"""
import pytest

from app.agents.trip_planner_agent import _parse_json_response


class TestParseJsonResponse:
    """_parse_json_response 纯函数单元测试"""

    # ── 数组解析 ──

    def test_array_json_code_block(self):
        """带 ```json``` 标记的 JSON 数组"""
        text = '```json\n[{"name": "故宫", "address": "北京"}]\n```'
        result = _parse_json_response(text, expect_array=True)
        assert result == [{"name": "故宫", "address": "北京"}]

    def test_array_backtick_block(self):
        """带 ``` 标记 (无 json 标注) 的数组"""
        text = '```\n[{"name": "天坛"}]\n```'
        result = _parse_json_response(text, expect_array=True)
        assert result == [{"name": "天坛"}]

    def test_array_bare_json(self):
        """裸 JSON 数组 (无代码块标记)"""
        text = '[{"name": "颐和园"}]'
        result = _parse_json_response(text, expect_array=True)
        assert result == [{"name": "颐和园"}]

    def test_empty_array(self):
        """空数组"""
        text = '[]'
        result = _parse_json_response(text, expect_array=True)
        assert result == []

    def test_array_with_nested_location(self):
        """包含嵌套 location 对象的数组"""
        text = '''```json
[{"name": "故宫", "location": {"longitude": 116.397, "latitude": 39.918}}]
```'''
        result = _parse_json_response(text, expect_array=True)
        assert result[0]["location"]["longitude"] == 116.397

    # ── 对象解析 ──

    def test_object_json_code_block(self):
        """带 ```json``` 标记的 JSON 对象"""
        text = '```json\n{"city": "北京", "days": []}\n```'
        result = _parse_json_response(text, expect_array=False)
        assert result == {"city": "北京", "days": []}

    def test_object_bare(self):
        """裸 JSON 对象"""
        text = '{"status": "ok"}'
        result = _parse_json_response(text, expect_array=False)
        assert result == {"status": "ok"}

    # ── 嵌套代码块 ──

    def test_multiple_code_blocks_extracts_first(self):
        """多个代码块时提取第一个 (使用 text.find 查找第一个 ```json)"""
        text = '```json\n[{"a": 1}]\n```\n一些文字\n```json\n[{"b": 2}]\n```'
        result = _parse_json_response(text, expect_array=True)
        assert result == [{"a": 1}]

    def test_markdown_embedded(self):
        """嵌入在 Markdown 文本中的 JSON"""
        text = '以下是结果:\n\n```json\n{"plan": {"city": "上海"}}\n```\n\n以上是行程。'
        result = _parse_json_response(text, expect_array=False)
        assert result == {"plan": {"city": "上海"}}


@pytest.mark.unit
def test_parse_json_empty_text_raises():
    """空文本应抛出 ValueError"""
    with pytest.raises(ValueError):
        _parse_json_response("", expect_array=False)

"""命令验证和安全检查测试"""
import pytest

from app.agents.tools import _validate_command, safe_mttravel_command


class TestValidateCommand:
    """命令白名单验证测试"""

    def test_valid_mttravel_command(self):
        """mttravel 命令应通过验证"""
        cmd = 'mttravel 北京 "故宫附近的酒店"'
        result = _validate_command(cmd)
        assert result == cmd

    def test_empty_command_raises(self):
        """空命令应抛出 ValueError"""
        with pytest.raises(ValueError, match="命令为空"):
            _validate_command("")

    def test_disallowed_command_raises(self):
        """不在白名单的命令应抛出 ValueError"""
        with pytest.raises(ValueError, match="不在允许列表中"):
            _validate_command("rm -rf /")

    def test_whitespace_only_raises(self):
        """纯空白命令应抛出"""
        with pytest.raises(ValueError):
            _validate_command("   ")


class TestSafeMttravelCommand:
    """safe_mttravel_command 构建测试"""

    def test_args_no_shell(self):
        """返回 list[str] 而非字符串，避免 shell=True"""
        result = safe_mttravel_command("北京", "故宫")
        assert isinstance(result, list)
        assert result[0] == "mttravel"

    def test_chinese_city_allowed(self):
        """中文城市名应通过"""
        result = safe_mttravel_command("北京", "故宫附近的酒店")
        assert result == ["mttravel", "北京", "故宫附近的酒店"]

    def test_english_city_allowed(self):
        """英文城市名应通过"""
        result = safe_mttravel_command("Beijing", "hotel")
        assert result == ["mttravel", "Beijing", "hotel"]

    def test_invalid_characters_raises(self):
        """含有非法字符的城市名应抛出"""
        with pytest.raises(ValueError, match="非法字符"):
            safe_mttravel_command("北京; rm -rf", "query")

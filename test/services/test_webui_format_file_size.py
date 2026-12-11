"""设置页缓存容量在进位边界应显示为下一单位，而不是 1024 KB。"""

from webui.settings.system import format_file_size


def test_format_file_size_steps_up_when_rounding_reaches_1024():
    assert format_file_size(0) == "0 B"
    assert format_file_size(1023) == "1023 B"
    assert format_file_size(1024) == "1 KB"
    assert format_file_size(1024 * 1024 - 1) == "1.00 MB"
    assert format_file_size(1024 * 1024) == "1.00 MB"
    assert format_file_size(1024**3 - 1) == "1.00 GB"
    assert format_file_size(1024**3) == "1.00 GB"


def test_format_file_size_keeps_ordinary_values_in_the_current_unit():
    assert format_file_size(512) == "512 B"
    assert format_file_size(1536) == "2 KB"
    assert format_file_size(2.5 * 1024 * 1024) == "2.50 MB"

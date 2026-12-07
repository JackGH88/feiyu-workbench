import pytest

from app.writing_agent_task import build_draft_agent_prompt
from app.writing_assets import builtin_hooks, builtin_structures


def prompt_for(**creation):
    return build_draft_agent_prompt(
        creation=creation, profile={}, memory={}, descriptor_path="",
    )


@pytest.mark.parametrize("hook", builtin_hooks(), ids=lambda item: item["id"])
def test_builtin_hook_example_appears_once(hook):
    prompt = prompt_for(hook=hook)
    example = hook["example"].removeprefix("例：")
    assert prompt.count(example) == 1
    assert hook["content"] in prompt


@pytest.mark.parametrize("structure", builtin_structures(), ids=lambda item: item["id"])
def test_builtin_structure_sequence_appears_once(structure):
    prompt = prompt_for(structure=structure)
    assert prompt.count(structure["content"]) == 1


def test_custom_selection_retains_distinct_example_and_steps():
    prompt = prompt_for(
        hook={"name": "自定义钩子", "content": "用数字开场。", "example": "例：只需3步。", "note": "真实数据"},
        structure={"name": "自定义结构", "content": "先展示真实经历，再讲方法。", "steps": ["开场", "经历", "方法"]},
    )
    for expected in ["用数字开场。", "只需3步。", "真实数据", "先展示真实经历，再讲方法。", "开场 → 经历 → 方法"]:
        assert prompt.count(expected) == 1


@pytest.mark.parametrize("prefix", ["", "例：", "例:", "示例：", "参考示例："])
def test_custom_embedded_example_appears_once(prefix):
    prompt = prompt_for(hook={"name": "自定义", "content": "要求：用数字。示例：只需3步。", "example": prefix + "只需3步。"})
    assert prompt.count("只需3步。") == 1


def test_three_field_asset_description_is_not_repeated():
    prompt = prompt_for(ending={"name": "行动建议", "content": "请观众实践一次", "note": "请观众实践一次", "example": "今天整理一个文件夹。"})
    assert prompt.count("请观众实践一次") == 1
    assert prompt.count("今天整理一个文件夹。") == 1

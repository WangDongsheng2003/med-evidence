"""Select a bounded set of image tools. The model only sees a text instruction."""
import json
import re

from . import qa

_TASKS = {
    "分割": ["segment"],
    "测量": ["measure"],
    "特征": ["features"],
    "测量和特征": ["measure", "features"],
    "仅查文献": [],
    "不支持": [],
}
_EXAMPLES = [
    ("帮忙勾画候选轮廓", "分割", False),
    ("测一下这个区域的长短径和面积", "测量", False),
    ("看一下灰度分布和亮点", "特征", False),
    ("只检索垂直位的指南定义", "仅查文献", True),
    ("测量大小并提取影像特征", "测量和特征", False),
    ("能确诊吗", "不支持", False),
    ("分割目标，量一下大小，提取特征，查相关指南", "测量和特征", True),
]


def plan_tools(instruction, complete):
    text = re.sub(r"\s+", "", instruction)
    negative = r"(?:不需要|不用|不要|无需|不必|别|不)"
    existing = bool(re.search(negative + r"(?:再|重新|自动)?分割|仅用现有掩膜", text))
    skip_search = bool(re.search(negative + r"(?:再)?(?:查|搜|检索|参考|找)", text))
    lookup = not skip_search and re.search(r"查找|查阅|搜|检索|指南|文献|依据", text)
    only_lookup = re.search(r"(?:只|仅)(?:需|要)?(?:查|搜|检索|找)", text)
    if only_lookup or (lookup and not re.search(
            r"分割|勾画|测量|量一下|测一下|提取|统计|看下|分析|大小|面积|灰度|特征", text)):
        return dict(tools=["search"], selected_by="rule", requires_mask=False)
    explicit = []
    if re.search(r"测量|大小|长短径|面积", text) and not re.search(negative + r"测", text):
        explicit.append("measure")
    if re.search(r"特征|灰度|亮点", text) and not re.search(negative + r"(?:提取|分析|统计)", text):
        explicit.append("features")
    by_rule = existing or (skip_search and bool(explicit))
    tools = explicit if by_rule else select_tools(instruction, complete)
    if skip_search and "search" in tools:
        tools.remove("search")
    if lookup and "search" not in tools:
        tools.append("search")
    if not tools:
        raise ValueError("没有可用的工具，请调整任务。")
    return dict(tools=tools, selected_by="rule" if by_rule else "model", requires_mask=existing)


def select_tools(instruction, complete):
    schema = {
        "type": "object", "required": ["影像任务", "查文献"], "additionalProperties": False,
        "properties": {"影像任务": {"enum": list(_TASKS)}, "查文献": {"type": "boolean"}},
    }
    messages = [{"role": "system", "content": (
        "选择超声处理工具，按示例输出JSON。测量和特征均自带分割。仅明确要求查指南、文献或依据时查文献。"
        "不接受诊断、治疗、自动分级或无关任务。"
    )}]
    for task, image, search in _EXAMPLES:
        messages.append({"role": "user", "content": task})
        messages.append({"role": "assistant", "content": json.dumps(
            {"影像任务": image, "查文献": search}, ensure_ascii=False)})
    messages.append({"role": "user", "content": instruction.replace("<", "＜").replace(">", "＞")})
    raw = complete(messages, schema)
    try:
        plan = json.loads(raw, object_pairs_hook=qa._unique_object)
    except (TypeError, ValueError, RecursionError):
        plan = None
    if (not isinstance(plan, dict) or set(plan) != {"影像任务", "查文献"}
            or not isinstance(plan["影像任务"], str) or plan["影像任务"] not in _TASKS
            or type(plan["查文献"]) is not bool):
        raise ValueError("模型未给出有效计划，请调整指令或手动选工具。")
    name = plan["影像任务"]
    if name == "不支持":
        raise ValueError("仅支持分割、测量、特征提取和文献检索，请修改任务。")
    return _TASKS[name] + (["search"] if plan["查文献"] or name == "仅查文献" else [])

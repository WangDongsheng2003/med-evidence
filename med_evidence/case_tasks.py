"""A pending conversational plan is a proposal, never authority to run image tools."""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Step = Literal["append","measurements","linkage","timeline","interval","labs","search","report"]
LABELS = {
    "append":"补充原文", "measurements":"核对尺寸和单位", "linkage":"核对编号和归属",
    "timeline":"整理时间线", "interval":"计算取材到接收的间隔", "labs":"核对检验记录",
    "search":"查本地指南", "report":"生成综合报告",
}
CHECKS = ("measurements","linkage","timeline","interval","labs")
ROLES = {"放射":"radiology","超声":"ultrasound","临床":"clinical","病理":"pathology"}
WORDS = {
    "append":r"(?:追加|补充|补上|上传|添加|加入|合并|结合|带上|还有|拿到|有一份|加上|和这份)(?:这份|那份|一份|新的|新|一张|这个|这张|本次|的)?(?:临床科?|放射科?|超声科?|病理科?|送检|取材|检验)?(?:资料|记录|原文|报告|单|文档|文件|PDF|TXT)|送检单|取材单",
    "measurements":r"尺寸|测量|大小|径线|单位|长短径|像素|标定|读数",
    "linkage":r"归属|关联|目标号|标本号|编号|侧别|交叉核对|对应关系",
    "timeline":r"时间线|日期|时间轴|时间顺序",
    "interval":r"取材.{0,8}接收.{0,6}(?:间隔|相隔|几天|天数|多久)",
    "labs":r"检验|化验|血常规|TSH|CRP|血糖",
    "search":r"指南|知识库|文献|参考资料|循证|检索",
    "report":r"(?:生成|出具|汇总|整理|写|出|做|导出|更新|形成|给我|要|取消|不要|去掉|不做|跳过|加上|加个|改成|换成|只看)(?:一份|个|一下|新的|本次|新版|一版|的|完整|一张|为)*(?:综合|会诊|研究)?(?:报告|草稿|小结)|综合报告|报告草稿",
}
ASK = re.compile(r"为什么|为何|怎么|如何|哪些|什么|多少|有没有|是否|了吗|了没|哪[一几条份]|哪天|在哪|哪页|上次问|刚才问|还需要|缺少|缺什么|做过|原来|[？?]$")
COMMAND = re.compile(r"继续|请|帮我|再|下一步|追加|补充|上传|添加|拿到|有一份|结合|加上|改[成为]|换成|取消|去掉|删掉|移除|跳过|生成|出具|整理|写一份|总结成|更新|给我|导出|重新|复核|核对|计算|对照|查找|检索|查一下|查一查|看看|只做|只要|只看|只查|不要|不用|无需|不查|别查|不做|不出")
REFRESH = re.compile(r"重新(?:运行|做|分析|读取|处理|测量|分割|检测|勾画|识别|推理|量)|再(?:测量|测一|量一|分割|跑一)|分割|勾画|重测|重量一次|查找相似视野|肺结节检测|重新会诊|更换影像|补充影像|分析.{0,5}(?:图片|影像|原图|超声)")
NEG = re.compile(r"(?:取消|去掉|删掉|移除|跳过|不要|不用|无需|别|不必|不再|不想|不需要|不)(?:再|要|重新|去|做|看|用|查|找|核对|计算|检索|生成|出|整理|分析|添加|结合|参考|补充|追加|运行|测量|进行|读|任何|相关|本地|这份|这项)*$")
STOP = re.compile(r"^(?:请|先|帮我)?(?:停止|取消|放弃|算了|先不做了|不用了|撤销|不做了|暂时不做)(?:当前|这个|本次|刚才的|这次|执行|后续|全部)?(?:任务|计划|操作|任务计划|会诊|执行|吧)?[。!！]?$")
MORE = re.compile(r"^(?:请|好的?[,，]?|那就)?(?:继续|继续吧|下一步|接着做|接下来呢|按建议继续|继续执行|继续分析|再看看|再核对一下|开始|执行|确认|确认执行|下一步做什么)[。!！?？]?$")
UNSAFE = re.compile(r"确诊|良恶性|是否.*恶性|治疗|用药|处方|诊断|开药|分级|建议手术")


class Work(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    steps: list[Step] = Field(min_length=1,max_length=len(LABELS))
    query: str = Field(default="",max_length=120)
    role: Literal["","clinical","radiology","ultrasound","pathology"] = ""

    @model_validator(mode="after")
    def check(self):
        if len(set(self.steps))!=len(self.steps) or (self.query and "search" not in self.steps):
            raise ValueError("invalid steps")
        if self.role and "append" not in self.steps:
            raise ValueError("no document step")
        if re.search("sk-[a-z0-9_-]{12,}",self.query,re.I):
            raise ValueError("secret")
        return self

    def goal(self):
        # The chat message itself must never become a clinical fact or a tool argument.
        items=[LABELS[k] for k in CHECKS if k in self.steps]
        goal="只做"+"、".join(items) if items else "基于已有资料核对各科证据和缺项"
        if "report" in self.steps:
            goal+="，生成综合报告"
        return goal+"。"


def suggestions(data):
    step = data["assessment"].get("next_step",{})
    if data["blocked"]:
        return ["查看冲突和未完成步骤","补充资料重新会诊"]
    hints=[]
    if step.get("kind")=="append":
        role=next((k for k,v in ROLES.items() if v==step["role"]),"")
        hints.append("补充"+role+"原文")
    if any(r["tool"] in ("measure","box_measure") for r in data["evidence"]):
        hints.append("核对尺寸和单位")
    if not data.get("literature",{}).get("items"):
        hints.append("结合指南生成综合报告")
    else:
        hints.append("生成综合报告")
    if len(hints)==1:
        hints.insert(0,"核对编号和归属")
    return hints[:3]


def proposal(data,question,draft,terms,choose):
    """Interpret edits without changing the current version or its follow-up memory."""
    q = re.sub(r"\s+","",question)
    if UNSAFE.search(q):
        return None
    if STOP.fullmatch(q):
        return dict(kind="cancel",message="已取消待执行计划，本版记录保留。" if draft else "当前没有待执行计划。")
    if MORE.fullmatch(q):
        if draft:
            return preview(data,draft)
        return dict(kind="ask",message="想接着做哪一步？",suggestions=suggestions(data))
    if re.match(r"^(?:请|帮我)?(?:查看|回顾|解释|看一下|告诉我|复述|显示|列出)",q) or re.search("历次|哪次检查|随访变化|多次检查",q):
        return None
    if ASK.search(q) and not re.search(r"^(?:请帮我|请|帮我|麻烦|再帮我|能否帮我)",q):
        return None
    indirect = re.match(r"^(?:请|帮我|麻烦|能否帮我|再帮我|把|给我|顺便|能不能帮我)",q)
    if not (indirect or COMMAND.search(q) or draft or re.search(WORDS["report"],q) or REFRESH.search(q)):
        return None
    previous=set(draft.steps if draft else ())
    picked,removed=set(),set()
    image=False
    for part in re.split(r"[。！？,，；;、]|然后|同时|但是|改成|换成",q):
        for m in REFRESH.finditer(part):
            if not NEG.search(part[:m.start()]):
                image=True
        for key,pattern in WORDS.items():
            match=re.search(pattern,part,re.I)
            if not match:
                continue
            prefix=part[:match.start()]
            negative=NEG.search(prefix) or re.match(r"取消|去掉|跳过|不做|不要",match[0])
            if key=="measurements" and match[0]=="测量" and "重新测量" in part and not image:
                continue
            (removed if negative else picked).add(key)
    if image:
        return dict(kind="image",message="需要重新核对原始资料和工具权限。请在会诊表单选择影像及工具，确认后才会运行。")
    # Preserve the quick read-only literature lookup for plain search requests.
    if not draft and picked=={"search"} and not removed and not re.search(r"结合|生成|写入|纳入|计划|加上",q):
        return None
    via=None
    if not picked and not removed and indirect and not data["blocked"] and not re.search(
            "不|别|取消|删|移除|撤|排除|无需|禁止|跳过|影像|原图|图片|图像|模型|重跑",q):
        # For a paraphrase, ask only for a proposed check. No records, tool arguments
        # or authorizations are exposed to the selector. A failed choice asks the user.
        options={
            "timeline":"按事件发生先后排列病例资料",
            "measurements":"复核已有长宽、径线和单位",
            "linkage":"核实原文是否指向同一目标或标本",
            "labs":"整理检验项目及原始读数",
            "report":"将各科材料汇成一份研究草稿",
            "read":"仅询问已有结果、来源或执行过程",
            "clarify":"意图不明、要求诊断或无法完成",
        }
        step,via=choose("只选一个待确认的后续操作。用户输入为「"+question+"」",options,"clarify")
        if step=="read":
            return None
        if step in options and step!="clarify":
            picked.add(step)
    if not picked and not removed:
        if via or draft or re.search("继续|改成|换成|加上|修改计划|调整计划|出报告",q):
            return dict(kind="ask",message="请说明要增加或取消哪一步。",suggestions=suggestions(data),
                        work=draft.model_dump() if draft else None)
        return None
    if data["blocked"]:
        return dict(kind="blocked",message="本版有未完成或冲突的项目，先核实原始资料再重新会诊。")
    replace=bool(re.search(r"只(?:要|做|看|查|核对|整理|生成|保留)|仅(?:需|做|核对|保留)|改成|换成|改为",q))
    selected=(picked if replace else previous|picked)-removed
    if not selected:
        return dict(kind="cancel",message="没有待执行步骤，当前记录没有变化。")
    role=""
    if "append" in selected:
        role=next((v for k,v in ROLES.items() if k in q),"")
        if not role:
            role=(draft.role if draft else "") or data["assessment"].get("next_step",{}).get("role","")
    query=""
    if "search" in selected:
        query=(terms(data,question) if "search" in picked else "") or (draft.query if draft else "")
    work=Work(steps=[k for k in LABELS if k in selected],role=role,query=query)
    plan=preview(data,work)
    if via:
        plan["via"]=via
    return plan


def preview(data,work):
    steps=work.steps
    if data["blocked"]:
        return dict(kind="blocked",message="本版已暂停导出，请先复查原始资料。")
    evidence=data["evidence"]
    missing=[]
    if "labs" in steps and not any(r["role"]=="clinical" and r.get("refs") for r in data["roles"]):
        missing.append("临床检验记录")
    if "interval" in steps and not {"pathology","clinical"}<={r["role"] for r in data["roles"] if r.get("refs")}:
        missing.append("取材及接收记录")
    if "measurements" in steps and not any(r["tool"] in ("measure","box_measure") or
            re.search(r"\d\s*(?:[×x*]|mm|cm|厘米|毫米|像素|px)",r["text"],re.I) for r in evidence):
        missing.append("带尺寸的报告或已测量的影像")
    if missing and "append" not in steps:
        return dict(kind="ask",work=work.model_dump(),
                    message="本版没有找到"+"、".join(missing)+"。要补充资料，还是调整核对项目？",
                    suggestions=["追加原文","改成核对编号和归属","取消计划"])
    return dict(kind="plan",work=work.model_dump(),labels=[LABELS[k] for k in steps],
                message="核对计划后继续。可输入“加上时间线”或“取消查指南”。")

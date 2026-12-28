"""Conservative facts read from originals, before excerpt selection or model calls."""
from datetime import date
import re
import unicodedata


DATES = re.compile(
    r"(检查|采样|取材|采集|接收|收样|送检|报告|入院|检验|穿刺)(?:时间|日期)?\s*[:：为]?\s*"
    r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})(?!\d)日?")
NATURAL_DAY = re.compile(
    r"(?:^|[，,。\s])(?:患者)?(?:于)?(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})(?!\d)日?"
    r"\s*(?:患者)?(?:行|进行|复查|接受|完成)?(?:甲状腺|颈部|乳腺|胸部|腹部)?(?:彩超|超声|CT|MRI|磁共振|复查|检查)",re.I)
STATES = (
    ("取消", r"取消|作废|撤销|终止|未遂"),
    ("未完成", r"(?:尚未|并未|没有|未|暂不|不再)(?:进行|实施|实际|行|完成|能|予)?(?:取材|送检|采样|穿刺|采集|收样|接收|检查|检验|入院)|未完成"),
    ("待确认", r"待确认|待核|不详|可能|存疑|未确定|待定|[?？]"),
    ("计划", r"(?<!模)拟|计划|预定|预约|预计|择期|将于|准备|待(?:取材|采样|送检|收样|接收|穿刺|检查|检验)"),
)
NEGATED_SITE = re.compile(r"未见|未探及|未发现|未检出|未显示|未及|无明显|无异常|正常|未提示|否认")


def normalized(text):
    # Keep case, digits, punctuation and ID separators significant.
    return "".join(unicodedata.normalize("NFKC",text).split())


def status(text):
    return next((value for value,pattern in STATES if re.search(pattern,text)), "已记录")


def events(row):
    """Unqualified dated entries are recorded events. Do not promote tentative dates."""
    for sentence in re.split(r"[。；;\n]",row["text"]):
        for match in NATURAL_DAY.finditer(sentence):
            if re.search(r"检查(?:日期|时间)?\s*[:：为]?\s*$",sentence[:match.start()]):
                continue
            try:
                day=date(*map(int,match.groups())).isoformat()
            except ValueError:
                yield "检查",match[0],"日期无效"
                continue
            state=status(sentence)
            if state=="已记录":
                state=row.get("uncertain",{}).get("检查",state)
            yield "检查",day,state
    for match in DATES.finditer(row["text"]):
        try:
            value = date(*map(int,match.groups()[1:])).isoformat()
        except ValueError:
            yield match[1],match[0],"日期无效"
            continue
        left = re.split(r"[。；;\n，,]",row["text"][:match.start()])[-1]
        tail = row["text"][match.end():]
        right = re.split(r"[。；;\n，,]",tail)[0]
        if qualifier := re.match(r"[，,]\s*(?:待确认|待核|存疑|已取消|已作废|未完成)",tail):
            right += qualifier[0]
        state = status(left+match[0]+right)
        if state=="已记录" and not re.search("实际|已完成",left):
            state = row.get("uncertain",{}).get(match[1],state)
        yield match[1],value,state


def annotate(rows, text):
    """Carry status across the excerpt boundary without borrowing a date from another file."""
    uncertain = {}
    for clause in re.split(r"[。；;\n，,]",text):
        state = status(clause)
        if state in ("取消","未完成") or (state=="计划" and not DATES.search(clause)):
            for name in re.findall(r"取材|送检|接收|收样|采样|采集|穿刺|检查|检验|入院|报告",clause):
                uncertain[name] = state
    for row in rows:
        if uncertain:
            row["uncertain"] = uncertain


def active_sites(sentence):
    """Separate normal/negative descriptions without moving a dimension to another site."""
    site = r"[左右](?:侧|叶|乳|肺|肾|颈|腺叶)"
    parts = [sentence] if len(re.findall(site,sentence))<=1 else re.split(r"[，,](?=[^，,]{0,8}"+site+")",sentence)
    for part in parts:
        location = next((c for c in re.split("[，,]",part) if re.search(site,c)),part)
        if not NEGATED_SITE.search(location):
            yield part


def mark_sources(body, sources):
    groups = {}
    for index,source in enumerate(body.sources,1):
        prefix = f"E{index}."
        rows = [r for r in sources[source.role] if r["id"].startswith(prefix)]
        if source.tool in {"document","note","previous"}:
            annotate(rows,source.text)
            key = ("text",normalized(source.text))
        elif source.figure:
            key = ("image",source.figure)
        else:
            continue
        groups.setdefault(key,[]).append((source.role,rows))
    for (kind,_),copies in groups.items():
        if len(copies)<2 or (kind=="image" and len({role for role,_ in copies})==1):
            continue
        origin = copies[0][1][0]["id"]
        for _,rows in copies:
            for row in rows:
                row["origin"] = origin
                if rows is not copies[0][1]:
                    row["duplicate_of"] = origin


def shared(rows):
    return [dict(ref=r["id"],origin=r["origin"]) for r in rows
            if "origin" in r and r["id"].endswith(".1")]

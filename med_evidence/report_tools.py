"""Local, non-diagnostic extraction from Chinese thyroid ultrasound report text."""
import json
import re
import unicodedata
from decimal import Decimal

from . import qa

MAX_TEXT = 24000
_UNIT = r"(?:mm|cm|毫米|厘米)"
_NUMBER = r"(?:\d{1,4}(?:\.\d{1,4})?|\.\d{1,4})"
_DIMENSION = re.compile(
    rf"(?<![\d.\-]){_NUMBER}\s*(?:{_UNIT})?"
    rf"(?:\s*[x×*✕]\s*{_NUMBER}\s*(?:{_UNIT})?){{1,2}}(?![\d.])", re.I)
_SINGLE = re.compile(rf"(?:最大径|长径|直径|大小|径|约|为|结节|[,:])\s*(?:约为?|为)?\s*"
                     rf"({_NUMBER}\s*{_UNIT})(?![a-z])", re.I)
_SITE = re.compile(r"(?:左|右)(?:侧)?(?:腺叶|叶|侧)|峡部")
_LEVEL = re.compile(r"[上中下](?:极|部|段|份)|近峡部")
_TARGET = re.compile(r"结节|占位|囊肿|团块|肿物|包块|[低高等混]回声(?:区|灶)|无回声(?:区|灶)|混合回声(?:区|灶)")
_NEGATIVE = re.compile(r"无$|(?:未见|未发现|未探及|未显示|未检出|未及|无明显|无明确|不伴)[^,;。！？\n]{0,14}$")
_GRADE = re.compile(r"(?:(?:ACR|C|EU|K)[ -]?)?TI[ -]?RADS\s*[:：]?\s*(?:分级|分类)?\s*(?:TR)?\s*([0-6][abc]?)(?!\d)|\bTR\s*([1-5])(?!\d)", re.I)
_FEATURES = {
    "composition": r"囊实性|实囊性|混合性|实性|囊性|海绵状",
    "echo": r"极低回声|明显低回声|低回声|等回声|高回声|无回声|混合回声",
    "margin": r"(?:边界|边缘)(?:尚清晰|清晰|欠清晰|不清晰|不规则|规则|欠清|不清|清楚|光整|模糊|清)",
    "shape": r"形态(?:不规则|欠规则|规则)|纵横比[><≤≥=]+\s*1(?![.\d])|水平位|垂直位",
}
_FIELDS = dict(site="侧别", dimensions_mm="尺寸", composition="成分", echo="回声", margin="边界", shape="形态")
_TOOLS = {
    "extract_nodules": "整理结节位置、尺寸和描述",
    "check_report": "核对字段缺项及尺寸歧义",
    "compare_reports": "对照两次报告的最大径",
}


def read_document(raw):
    if raw.startswith(b"%PDF-"):
        import pymupdf
        try:
            with pymupdf.open(stream=raw, filetype="pdf") as pdf:
                if pdf.needs_pass or not 1 <= len(pdf) <= 12:
                    raise ValueError
                pages = [page.get_text("text", sort=True).strip() for page in pdf]
        except Exception as exc:
            raise ValueError("请使用可打开、未加密且不超过 12 页的 PDF。") from exc
        if not all(pages):
            raise ValueError("有页面未提取到文字。请在会诊或报告工具中使用「从扫描件识别文字」，核对后再加入。")
        text = "\n\n".join(pages)
    else:
        try:
            text = raw.decode("utf-8-sig").strip()
        except UnicodeError as exc:
            raise ValueError("请选择文字版 PDF 或 UTF-8 文本。") from exc
    if not text or len(text) > MAX_TEXT or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
        raise ValueError("请使用非空的文字版报告，最多 24000 个字符。")
    return text


def _size(text):
    """Only propagate a trailing unit across a dimension list."""
    if re.search(r"\d\s*(?:-|~|至|–|—)\s*\d", text):
        return [], "存在数值区间，请确认单次测量值"
    matches = list(_DIMENSION.finditer(text))
    if len(matches) > 1:
        return [], "同段有多组尺寸，请按结节分行或拆开历史值"
    if not matches:
        singles = _SINGLE.findall(text)
        if len(singles) != 1 or len(re.findall(rf"{_NUMBER}\s*{_UNIT}", text, re.I)) != 1:
            return [], "未找到唯一带单位的尺寸"
        raw = singles[0]
    else:
        m = matches[0]
        raw = m.group()
        if re.search(r"[\dx×*✕]\s*$", text[:m.start()], re.I) or re.match(r"\s*[x×*✕]", text[m.end():], re.I):
            return [], "尺寸格式不明确"
        if re.search(rf"{_NUMBER}\s*{_UNIT}", text[:m.start()] + " " + text[m.end():], re.I):
            return [], "同段有多组尺寸，请拆分后核对"
    fields = re.findall(rf"({_NUMBER})\s*({_UNIT})?", raw, re.I)
    if not fields[-1][1]:
        return [], "末尾缺少单位，请补充 mm 或 cm"
    units = [u.lower() for _, u in fields]
    if "" in units and len({u for u in units if u}) > 1:
        return [], "尺寸单位不明确"
    values = [Decimal(n) * (10 if (u or units[-1]) in ("cm", "厘米") else 1)
              for (n, _), u in zip(fields, units)]
    if min(values) <= 0:
        return [], "尺寸应为正数"
    return [float(n) for n in values], ""


def extract_nodules(text):
    """Keep the source line for every candidate. Do not infer a side across lines."""
    rows, alerts = [], []
    for number, original in enumerate(text.splitlines(), 1):
        for part in re.split(r"[;；。]", original):
            raw = part.strip()
            if not raw:
                continue
            line = " ".join(unicodedata.normalize("NFKC", raw).split())
            line = re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", line)
            target = _TARGET.search(line)
            if not target:
                if _DIMENSION.search(line) or _GRADE.search(line):
                    alerts.append(f"第 {number} 行有未关联的尺寸或分级，请核对原文")
                continue
            if _NEGATIVE.search(line[:target.start()]) or "淋巴结" in line:
                if _DIMENSION.search(line) or _SINGLE.search(line):
                    alerts.append(f"第 {number} 行含否定描述或淋巴结，请分开核对")
                continue
            sites = set(_SITE.findall(line))
            levels = set(_LEVEL.findall(line))
            site = next(iter(sites)) if len(sites) == 1 else ""
            values, warning = _size(line)
            warnings = [warning] if warning else []
            if len(sites) > 1 or len(levels) > 1 or re.search(r"双叶|双侧|两叶|多发|数个|多个|另见", line):
                warnings.append("可能包含多个位置或结节，请每行只保留一个")
                values = []
            if re.search(r"(?:腺叶|左叶|右叶|峡部)(?:大小|厚度|厚|前后径|长径|宽径)", line[:target.start()]) and values:
                warnings.append("可能是腺体尺寸，请核实结节对应的数值")
                values = []
            if re.search(r"(?:原为|原约|上次|前次|既往|较前|原大小)[^,]{0,10}\d", line):
                warnings.append("可能为既往尺寸，请将两次记录分开填写")
                values = []
            features = {}
            for key, pattern in _FEATURES.items():
                feature_line = re.sub(r"[上中下]极", "  ", line) if key == "echo" else line
                hits = {m.group() for m in re.finditer(pattern, feature_line)
                        if not _NEGATIVE.search(line[max(0, m.start()-22):m.start()])}
                features[key] = "、".join(sorted(hits))
            grades = list(dict.fromkeys(m.group() for m in _GRADE.finditer(line)))
            rows.append(dict(id=len(rows)+1, line=number, quote=raw, site=site,
                             level=next(iter(levels)) if len(levels) == 1 else "",
                             dimensions_mm=values, maximum_mm=max(values, default=None),
                             recorded_grade="、".join(grades), warnings=warnings, **features))
            if len(rows) > 60:
                raise ValueError("单份报告最多处理 60 条描述，请分批整理。")
    if not rows:
        alerts.append("未提取到结节描述。请检查是否为文字报告，或将位置、结节和尺寸放在同一行。")
    return dict(rows=rows, alerts=list(dict.fromkeys(alerts)))


def check_report(rows):
    return [dict(id=r["id"], missing=[label for key, label in _FIELDS.items() if not r[key]])
            for r in rows]


def compare_reports(current, previous, pairs):
    """Use explicitly selected one-to-one pairs only. No clinical interpretation."""
    out = []
    used_now, used_old = set(), set()
    for i, j in pairs:
        if not 1 <= i <= len(current) or not 1 <= j <= len(previous) or i in used_now or j in used_old:
            raise ValueError("请为每条记录选择唯一且有效的对应项。")
        a, b = current[i-1], previous[j-1]
        if not a["site"] or not b["site"] or a["site"][0] != b["site"][0]:
            raise ValueError("侧别缺失或不一致，无法对比。请先核对报告。")
        if a["maximum_mm"] is None or b["maximum_mm"] is None:
            raise ValueError("尺寸不明确，无法对比。请先核对单位和数值。")
        delta = Decimal(str(a["maximum_mm"])) - Decimal(str(b["maximum_mm"]))
        out.append(dict(current=i, previous=j, delta_mm=float(delta)))
        used_now.add(i)
        used_old.add(j)
    return out


def select_tool(instruction, complete):
    # Keep both reports out of the model context. Pairing always requires the user.
    schema = {"type": "object", "properties": {"tool": {"enum": list(_TOOLS)}},
              "required": ["tool"], "additionalProperties": False}
    messages = [{"role": "system", "content": "将请求分类成工具名，只输出 JSON。"}]
    examples = [
        ("帮忙整理报告中的结节信息", "extract_nodules"),
        ("想知道两份报告中大小有何变化", "compare_reports"),
        ("检查缺少了什么信息", "check_report"),
        ("复查对比上次", "compare_reports"),
        ("帮我抽取报告位置与尺寸数据", "extract_nodules"),
        ("核对遗漏字段", "check_report"),
    ]
    for task, name in examples:
        messages.append({"role": "user", "content": task})
        messages.append({"role": "assistant", "content": json.dumps({"tool": name})})
    messages.append({"role": "user", "content": instruction.replace("<", "＜").replace(">", "＞")})
    raw = complete(messages, schema)
    try:
        call = json.loads(raw, object_pairs_hook=qa._unique_object)
    except (ValueError, TypeError, RecursionError):
        call = None
    if (not isinstance(call, dict) or set(call) != {"tool"}
            or not isinstance(call["tool"], str) or call["tool"] not in _TOOLS):
        raise ValueError("模型未选出有效工具，请手动选择。")
    return call["tool"]


def run(current, previous, tool, pairs=()):
    if tool not in _TOOLS:
        raise ValueError("未知工具。")
    if tool == "compare_reports" and not previous:
        raise ValueError("对比需要上次报告，请先补充。")
    if pairs and tool != "compare_reports":
        raise ValueError("仅复查对比允许指定对应关系。")
    trace = []
    result = {}
    for key, text in [("current", current), ("previous", previous)]:
        if not text or (key == "previous" and tool != "compare_reports"):
            continue
        group = extract_nodules(text)
        result[key] = group
        trace.append(dict(tool="extract_nodules", input=key, count=len(group["rows"])))
        if tool != "extract_nodules":
            group["checks"] = check_report(group["rows"])
            trace.append(dict(tool="check_report", input=key, count=len(group["checks"])))
    if tool == "compare_reports":
        result["comparisons"] = compare_reports(result["current"]["rows"], result["previous"]["rows"], pairs)
        trace.append(dict(tool=tool, count=len(pairs)))
    return dict(tool=tool, trace=trace, **result)

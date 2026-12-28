"""Topic guard for local citations. Search ranking alone cannot establish scope."""
import json
import re


SUBJECTS = {
    "甲状腺":r"甲状腺|THYROID|TI[- ]?RADS",
    "前列腺":r"前列腺|PROSTATE|PI[- ]?RADS",
    "乳腺":r"乳腺|BREAST",
    "胸部":r"胸部|胸片|肺部|肺结节|肺癌|肺叶|CHEST|LUNG",
    "脑部":r"颅脑|头颅|脑部|脑肿瘤|BRAIN",
    "肝脏":r"肝脏|肝部|肝癌|LIVER",
    "肾脏":r"肾脏|肾部|肾癌|KIDNEY",
}
MODALITIES = {
    "MRI":r"(?<![A-Z])MRI?(?![A-Z])|磁共振|PI[- ]?RADS",
    "CT":r"(?<![A-Z])CT(?![A-Z])|计算机断层|LUNG[- ]?RADS",
    "胸片":r"胸片|胸部X线|(?<![A-Z])CXR(?![A-Z])",
    "超声":r"超声|声像图|B超|ULTRASOUND|TI[- ]?RADS",
    "病理":r"病理|组织切片|免疫组化|H&E|HISTOLOGY|PATHOLOGY",
}


def topics(text, patterns):
    return {name for name,pattern in patterns.items() if re.search(pattern,text,re.I)}


def bilingual_query(query):
    """Expand search terms locally. Always check the scope against the original request."""
    aliases = {"前列腺":"prostate","肺结节":"lung nodule","肺癌":"lung cancer",
               "磁共振":"MRI","计算机断层":"CT","活检":"biopsy","病理":"pathology",
               "报告模板":"report template","测量":"measurement","筛查":"screening"}
    if not re.search(r"前列腺|肺结节|肺癌|PI[- ]?RADS|LUNG[- ]?RADS",query,re.I):
        return query
    extra = [v for k,v in aliases.items() if k in query]
    return " ".join([query,*extra])[:400]


def compatible(query, title, snippet, collection=""):
    if "病理" in query and "视野" in query and "视野" not in title+snippet:
        return False
    for patterns in (SUBJECTS,MODALITIES):
        requested = topics(query,patterns)
        if not requested:
            continue
        # A mention in the body cannot override a different explicit specialty.
        declared = topics(title,patterns) or topics(collection,patterns)
        if not requested <= (declared or topics(snippet,patterns)):
            return False
    return True


def expand(query, keywords):
    """Retain the organ and examination type even when rewriting into topic labels."""
    result = list(dict.fromkeys(keywords))
    for patterns in (SUBJECTS,MODALITIES):
        missing = topics(query,patterns) - topics(" ".join(result),patterns)
        result.extend(k for k in patterns if k in missing)
    return result


def accepts(db, query, quote, *, preview=False):
    if not (topics(query,SUBJECTS) or topics(query,MODALITIES)):
        return True
    meta = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='catalog'").fetchone():
        row = db.execute("SELECT metadata FROM catalog WHERE hash=?", (quote["sha256"],)).fetchone()
        if row:
            meta = json.loads(row[0])
    title = meta.get("title") or " ".join(quote["sources"])
    return compatible(query,title,quote["text"][:240] if preview else quote["text"],meta.get("collection",""))

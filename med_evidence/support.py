"""Conservative evidence checks for questions that share only the document topic."""
import re
import unicodedata

from .index import terms


# Test the form of the requested answer, not only the mention of a field.
# A blank field in a template does not provide a contact address or deadline.
_FIELDS = (
    (r"电子邮箱|邮箱地址|联系邮箱|电子邮件地址|\be-?mail(?: address)?\b",
     r"[\w.+-]+@[\w.-]+\.[a-z]{2,}"),
    (r"联系电话|电话号码|客服热线|\b(?:phone|telephone|fax) number\b",
     r"(?:电话|热线|tel|phone|fax|call)[\s:()0-9+-]{0,20}\d(?:[()\s-]*\d){5,}"),
    (r"网址|链接|网页地址|\b(?:url|web address|download link)\b",
     r"(?:https?://|www\.)[a-z0-9.-]+\.[a-z]{2,}"),
    (r"截止日期|报名截止|\bdeadline\b",
     r"(?:截止|报名|deadline|due by)[^。！？\n]{0,36}(?:\d{1,4}[-/.年月日]|"
     r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d)"),
    (r"文件大小|多少字节|多少兆|\b(?:file size|download size|kilobytes|megabytes|gigabytes)\b",
     r"\d\s*(?:字节|兆|(?:kilo|mega|giga)?bytes?\b|[kmg]i?b\b)"),
)
_EN_FILLER = set("""
a an the is was are were be at on of in for to from and or by with as
do did does what when where which whose who why how should would could
can that this these those have has had it its i you my me please
according describe listed included given mentioned recommendations guidelines guidance
use used provide provided
""".split())
_ZH_BREAK = re.compile(
    r"什么时候|请问|一下|哪些|哪个|哪种|哪里|如何|何时|是否|多少|几个|几种|"
    r"在?这种情况下|上述情况下|那种情况下|还能|怎么办|不符|不一致|"
    r"什么|怎样|分别|能否|可以|有没有|哪一|哪几|[的了与及和是吗呢或时]"
)
_RUNS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")


def _normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _uncovered(question, words):
    # Count consecutive missing terms rather than allowing frequent topic words
    # to compensate for an arbitrarily long unsupported part of the question.
    english = 0
    english_limit = 3 if re.search(r"\b(?:where|how) (?:can|do|should) (?:i|we)\b", question) else 4
    for run in _RUNS.findall(question):
        if run.isascii():
            if run in _EN_FILLER or len(run) == 1:
                continue
            english = 0 if run in words else english + 1
            if english >= english_limit:
                return True
        else:
            english = 0
            # Look for a completely unsupported object after a possessive,
            # even when the question contains several short clauses.
            tail = run.rpartition("的")[2] if "的" in run else ""
            focus = set(terms(_ZH_BREAK.sub(" ", tail)))
            if len(focus) >= 5 and not focus.intersection(words):
                return True
            for part in _ZH_BREAK.split(run):
                gap = 0
                for term in terms(part):
                    gap = 0 if term in words else gap + 1
                    if gap >= 5:
                        return True
    return False


def _passage_terms(text):
    # Treat PDF whitespace between Han characters as a layout break only.
    return terms(re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text))


def secondary_ids(question, citations):
    """Fold pages whose question terms are all present on stronger pages."""
    wanted = set(terms(_ZH_BREAK.sub(" ", _normalize(question)))) - _EN_FILLER
    pages = {}
    for item in citations:
        page = (item["sha256"], item["page"])
        matches = wanted.intersection(_passage_terms(_normalize(item["text"])))
        pages.setdefault(page, set()).update(matches)
    best = max(map(len, pages.values()), default=0)
    if best < 3:
        return set()
    # Process equal scores as a group. Ties cannot suppress one another.
    # Only retained pages may cover a weaker page's terms.
    covered, folded = set(), set()
    for score in sorted({len(words) for words in pages.values()}, reverse=True):
        level = {key: words for key, words in pages.items() if len(words) == score}
        for key, words in level.items():
            if score <= best - 2 and words <= covered:
                folded.add(key)
        for key, words in level.items():
            if key not in folded:
                covered.update(words)
    return {c["id"] for c in citations if (c["sha256"], c["page"]) in folded}


def _parts_supported(parts, texts):
    """Require local, distinctive overlap for every clause before overriding a gap."""
    if not parts:
        return False
    sequences = [[t for t in terms(_ZH_BREAK.sub(" ", _normalize(p))) if t not in _EN_FILLER]
                 for p in parts]
    topics = [set(seq) for seq in sequences]
    passages = [set(_passage_terms(t)) for t in texts]
    for i, topic in enumerate(topics):
        distinct = topic - set().union(*(topics[:i] + topics[i+1:]))
        # A long shared topic at just one end must not hide an unsupported request.
        seq = sequences[i]
        width = (len(seq) + 2) // 3
        first, last = set(seq[:width]), set(seq[-width:])
        if not any(len(topic & words) >= max(3, len(topic) * 0.4) and distinct & words
                   and first & words and last & words
                   for words in passages):
            return False
    return True


def reason(question, evidence, parts=()):
    """Return a refusal reason, or None if this lexical check is inconclusive."""
    if not evidence:
        return None
    query = _normalize(question)
    texts = [_normalize(c["text"]) for c in evidence]
    for request, proof in _FIELDS:
        if not re.search(request, query):
            continue
        # Never construct a value by joining two independent passages.
        if not any(re.search(proof, text) for text in texts):
            return "missing_value"
    words = set()
    for text in texts:
        words.update(_passage_terms(text))
    if words.intersection({"mm", "cm", "kg", "mg", "ml", "mhz", "hz", "mm2", "cm2"}):
        words.update({"unit", "units"})
    if _uncovered(query, words) and not _parts_supported(parts, texts):
        return "missing_focus"
    return None

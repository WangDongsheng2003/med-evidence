"""Local MRI bundle reader. Read only the three needed entries, never extract archive paths."""
import json
from functools import lru_cache
from pathlib import Path
import zipfile

ROOT = "Dataset852_TotalSegMRI_total_3mm_1088subj"
ZIP_NAME = ROOT+".zip"
SUFFIXES = ("fold_0/checkpoint_final.pth","plans.json","dataset.json")


def entries(path, weights=False):
    with zipfile.ZipFile(path) as archive:
        files = {}
        for tail in SUFFIXES:
            entry, = (f for f in archive.infolist() if f.filename.startswith(ROOT+"/")
                      and f.filename.endswith("/"+tail) and "__3d_fullres/" in f.filename)
            if entry.file_size<1 or entry.file_size>(384*1024**2 if tail.endswith(".pth") else 2*1024**2):
                raise ValueError("invalid MRI file size")
            files[tail] = entry
        if len({f.filename[:-len(k)] for k,f in files.items()})!=1:
            raise ValueError("ambiguous model folders")
        plans = json.loads(archive.read(files["plans.json"]))
        meta = json.loads(archive.read(files["dataset.json"]))
        labels = meta["labels"]
        if (not isinstance(labels,dict) or labels.get("background")!=0 or not 2<=len(labels)<=255
                or sorted(labels.values())!=list(range(len(labels))) or any(len(k)>100 for k in labels)):
            raise ValueError("invalid MRI labels")
        conf = plans["configurations"]["3d_fullres"]
        if (conf["normalization_schemes"]!=["ZScoreNormalization"] or
                list(conf["spacing"])!=[3,3,3] or sorted(plans["transpose_forward"])!=[0,1,2]):
            raise ValueError("incompatible MRI preprocessing")
        if weights:
            return plans,labels,archive.read(files[SUFFIXES[0]])
        return plans,labels


@lru_cache(maxsize=2)
def validate(path, length, modified):
    entries(path)
    with zipfile.ZipFile(path) as archive:
        if len(archive.infolist())>128 or sum(f.file_size for f in archive.infolist())>512*1024**2:
            raise ValueError("oversized archive")
        if archive.testzip():
            raise ValueError("incomplete MRI archive")


def status(path: Path):
    try:
        stat = path.stat()
        validate(path,stat.st_size,stat.st_mtime_ns)
    except OSError:
        return "请把 "+ZIP_NAME+" 放在 local/totalsegmentator 下，保持 ZIP 格式。"
    except (zipfile.BadZipFile,ValueError,KeyError,TypeError,RuntimeError,AttributeError,EOFError):
        return "MRI 模型包损坏或配置不兼容，请核对 Dataset852 原始 ZIP。"
    return ""

"""Start the loopback workbench and own only the model process started here."""
import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
import webbrowser

from med_evidence.runtime_config import Settings, VISION_NAME, current, gguf, inspect_index

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT/"local/run"
CONFIG = ROOT/"local/workbench.toml"
HOST = "127.0.0.1"


def say(message):
    print(message,flush=True)


def url(cfg):
    return f"http://{HOST}:{cfg.port}/#assistant"


def available(port):
    with socket.socket() as sock:
        try:
            sock.bind((HOST,port))
            return True
        except OSError:
            return False


def read(port, path, timeout=5):
    conn = HTTPConnection(HOST,port,timeout=timeout)
    try:
        conn.request("GET",path,headers={"X-Med-Evidence":"local"})
        response = conn.getresponse()
        if response.status not in (200,503):
            return {}
        data = json.loads(response.read(262144))
        return data if isinstance(data,dict) else {}
    except (OSError,HTTPException,ValueError):
        return {}
    finally:
        conn.close()


def model_ready(cfg):
    props = read(cfg.vision_port,"/props",2)
    modes = props.get("modalities")
    if not isinstance(modes,dict) or modes.get("vision") is not True:
        return False
    models = read(cfg.vision_port,"/v1/models",2).get("data")
    return isinstance(models,list) and any(isinstance(m,dict) and m.get("id")==VISION_NAME for m in models)


def model_files(cfg):
    return Path(cfg.vision_program).is_file() and gguf(cfg.vision_model) and gguf(cfg.projector)


def bundled(cfg):
    return (cfg.database,cfg.documents)==(Settings.database,Settings.documents)


def inspect(cfg):
    problems = []
    deps = ["fastapi","uvicorn","pydantic","multipart","httpx","pymupdf","reportlab","PIL","numpy","pydicom","nibabel"]
    if cfg.retrieval!="bm25":
        deps.extend(["onnxruntime","tokenizers"])
        for folder in [cfg.encoder]+([cfg.reranker] if cfg.retrieval=="hybrid" else []):
            if not all((Path(folder)/item).is_file() for item in ["model.onnx","tokenizer.json"]):
                problems.append("缺少向量模型或分词器，请检查 "+folder+"，也可改用 bm25。")
    missing = [name for name in deps if find_spec(name) is None]
    if missing:
        problems.append("缺少依赖 "+", ".join(missing)+"。请在当前 Python 环境安装项目 api 和所选可选依赖。")
    if not Path("med_evidence/_web/index.html").is_file():
        problems.append("前端未构建。进入 web 目录依次运行 npm ci 和 npm run build。")
    if bundled(cfg) and not Path(cfg.database).exists():
        say("[首次启动] 将用内置手册初始化独立的演示库。")
    else:
        if not Path(cfg.documents).is_dir():
            problems.append("资料目录不存在，请检查 documents。")
        ok,note = inspect_index(cfg.database,cfg.documents)
        if ok:
            say("[知识库] "+note+" 检索模式 "+cfg.retrieval)
        else:
            problems.append(note)
    generator = gguf(cfg.generator) and find_spec("llama_cpp") is not None
    say("[文献模型] "+("文件头和推理库已检测到，首次问答时加载。" if generator else
                   "未就绪。请检查 generator 和 llama_cpp，仍可检索。"))
    if cfg.vision=="off":
        say("[对话与视觉] 已按配置关闭。")
    elif not available(cfg.vision_port):
        if model_ready(cfg):
            say("[对话与视觉] 现有服务检查通过，停止工作台时会保留它。")
        else:
            problems.append(f"端口 {cfg.vision_port} 已占用，模型标识或视觉能力不匹配。请检查 vision_port。")
    elif cfg.vision=="external":
        problems.append("外部模型尚未启动，请启动本机模型或将 vision 改为 auto。")
    elif model_files(cfg):
        say("[对话与视觉] 程序和两个 GGUF 文件已找到，启动时验证模型接口。")
    else:
        say("[对话与视觉] 缺少程序或权重，请检查 local/vision。可继续使用文献检索和规则核对。")
    return problems


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def exclusive(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/"launcher.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise AlreadyRunning("启动器已运行，请查看当前窗口或执行 stop.cmd。") from exc
        yield


@contextmanager
def instance(folder):
    """A process lock releases on exit. A stale control file cannot stop a later instance."""
    with exclusive(folder):
        token = secrets.token_hex(16)
        state = folder/"launcher.id"
        state.write_text(token,encoding="ascii")
        try:
            yield token
        finally:
            state.unlink(missing_ok=True)
            (folder/"launcher.stop").unlink(missing_ok=True)


def requested(folder,token):
    try:
        return (folder/"launcher.stop").read_text(encoding="ascii")==token
    except (OSError,UnicodeError):
        return False


def stop(folder):
    state = folder/"launcher.id"
    try:
        with exclusive(folder):
            state.unlink(missing_ok=True)
            (folder/"launcher.stop").unlink(missing_ok=True)
            say("没有由本启动器管理的工作台。")
            return
    except AlreadyRunning:
        pass
    try:
        token = state.read_text(encoding="ascii")
        (folder/"launcher.stop").write_text(token,encoding="ascii")
        for _ in range(300):
            if state.read_text(encoding="ascii")!=token:
                say("原工作台已停止。")
                return
            sleep(.1)
    except FileNotFoundError:
        say("工作台已停止，外部服务保持不变。")
        return
    raise RuntimeError("未收到停止确认，请检查原启动窗口，不会按端口强制结束进程。")


def build_app(cfg):
    from med_evidence import library
    from med_evidence.api import create_app
    from med_evidence.catalog import Catalog
    from med_evidence.index import search_index
    from med_evidence.inference import LocalEncoder, LocalReranker
    from med_evidence.hybrid import HybridSearch
    from med_evidence.vectors import VectorSearch
    db,docs = Path(cfg.database),Path(cfg.documents)
    encoder = None
    search = search_index
    if bundled(cfg) and not db.exists():
        from shutil import copyfile
        docs.mkdir(parents=True,exist_ok=True)
        if not any(docs.iterdir()):
            copyfile("examples/manual.pdf",docs/"manual.pdf")
        library.sync(db,docs,chunk_size=60,overlap=10)
    if cfg.retrieval!="bm25":
        encoder = LocalEncoder(Path(cfg.encoder))
        if cfg.retrieval=="hybrid":
            search = HybridSearch(VectorSearch(encoder),reranker=LocalReranker(Path(cfg.reranker)))
            library.query(db,"检索自检",1,search=search)
    catalog = Catalog(db,docs,encoder=encoder)
    return create_app(db,Path(cfg.generator),catalog=catalog,search=search,
                      timeout=cfg.generation_seconds,retries=cfg.generation_retries)


def terminate(child):
    if child is None or child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=8)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def launch_model(cfg,token):
    if cfg.vision!="auto" or not available(cfg.vision_port) or not model_files(cfg):
        return None
    args = [str(Path(cfg.vision_program).resolve()),"-m",str(Path(cfg.vision_model).resolve()),
            "--mmproj",str(Path(cfg.projector).resolve()),"--alias",VISION_NAME,
            "--host",HOST,"--port",str(cfg.vision_port),"--offline","--jinja","--no-webui",
            "-c","8192","-np","1","-t",str(cfg.threads)]
    say("正在加载本机模型…")
    with (RUN/"launcher-model.log").open("wb") as log:
        child = subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
    try:
        until = monotonic()+cfg.startup_seconds
        while child.poll() is None and monotonic()<until and not requested(RUN,token):
            if not available(cfg.vision_port) and model_ready(cfg):
                say("[对话与视觉] 模型标识和视觉能力检查通过。")
                return child
            sleep(.4)
    except BaseException:
        terminate(child)
        raise
    terminate(child)
    say("[降级] 模型启动失败或超时，请检查 local/run/launcher-model.log。")
    return None


def serve(cfg,token,open_page):
    if not available(cfg.port):
        raise RuntimeError(f"工作台端口 {cfg.port} 被占用。请停止旧工作台或修改 port。")
    errors = inspect(cfg)
    if errors:
        raise RuntimeError("\n".join(errors))
    import uvicorn
    app = build_app(cfg)
    server = uvicorn.Server(uvicorn.Config(app,host=HOST,port=cfg.port,access_log=False,
                                           proxy_headers=False,timeout_graceful_shutdown=15))
    child = launch_model(cfg,token)
    done = Event()

    def monitor():
        opened = False
        reported = False
        while not done.wait(.25):
            if requested(RUN,token):
                server.should_exit = True
                return
            if server.started and not opened:
                opened = True
                say("工作台已启动 "+url(cfg)+"\n按 Ctrl+C 或双击 stop.cmd 停止。")
                if open_page:
                    webbrowser.open(url(cfg))
            if child and not reported and child.poll() is not None:
                reported = True
                say("[降级] 本机模型进程已退出，请检查模型日志。文献检索仍可使用。")

    watcher = Thread(target=monitor,daemon=True)
    try:
        if requested(RUN,token):
            return
        watcher.start()
        server.run()
    finally:
        done.set()
        terminate(child)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("start","check","stop","status"))
    parser.add_argument("--open",action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    try:
        if args.action=="stop":
            stop(RUN)
            return 0
        if CONFIG.is_file():
            os.environ["MED_EVIDENCE_CONFIG"] = str(CONFIG)
        cfg = current()
        if args.action=="start":
            with instance(RUN) as token:
                serve(cfg,token,args.open)
        elif args.action=="check":
            errors = inspect(cfg)
            if not available(cfg.port) and read(cfg.port,"/health/ready").get("service")!="med-evidence":
                errors.append(f"端口 {cfg.port} 已被其他应用占用。")
            if errors:
                raise RuntimeError("\n".join(errors))
            say("基础环境检查通过。启动后可执行 status 查看专科工具。")
        else:
            state = read(cfg.port,"/health/ready?models=true",10)
            if state.get("service")!="med-evidence":
                raise RuntimeError("工作台未响应，请运行 start.cmd 并检查启动窗口。")
            say(url(cfg)+"\n"+state["index_note"]+"\n"+state["vision_note"])
            tools = read(cfg.port,"/assistant/tools",90).get("tools",[])
            if not tools:
                raise RuntimeError("未取得工具清单，请检查工作台版本。")
            for item in tools:
                say(item["label"]+" · "+("就绪" if item["ready"] else item.get("note") or "未就绪"))
            if not state["ready"]:
                return 1
    except KeyboardInterrupt:
        say("已停止。")
    except (OSError,RuntimeError,ValueError,ImportError,sqlite3.Error) as exc:
        say("[未完成] "+str(exc))
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())

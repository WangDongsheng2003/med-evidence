"""Serve the bundled demonstration. Only the container listens on all interfaces."""
import os
from pathlib import Path
from shutil import copyfile

import uvicorn

from med_evidence import library
from med_evidence.api import create_app


def application(data, examples, llm, *, agent=False, require_model=False):
    catalog = None
    if agent:
        from med_evidence.catalog import Catalog
        db = data/"agent.sqlite3"
        docs = data/"documents"
        docs.mkdir(exist_ok=True)
        if not db.exists():
            if not any(docs.iterdir()):
                copyfile(examples/"manual.pdf",docs/"manual.pdf")
            library.sync(db,docs,chunk_size=60,overlap=10)
        catalog = Catalog(db,docs)
    else:
        db = data/"demo.sqlite3"
        library.sync(db,examples,chunk_size=60,overlap=10)
    return create_app(db,llm,catalog=catalog,require_model=require_model)


def main():
    app = application(Path("/data"),Path("/app/examples"),Path("/models/model.gguf"),
                      agent=os.getenv("MED_AGENT")=="1",require_model=os.getenv("MED_REQUIRE_MODEL")=="1")
    uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False,proxy_headers=False)


if __name__ == "__main__":
    main()

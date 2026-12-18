"""Serve the bundled demonstration. Only the container listens on all interfaces."""
from pathlib import Path

import uvicorn

from med_evidence import library
from med_evidence.api import create_app


def main():
    db = Path("/data/demo.sqlite3")
    # The bundled manual has a stable path across container replacements.
    library.sync(db, Path("/app/examples"), chunk_size=60, overlap=10)
    app = create_app(db, Path("/models/model.gguf"))
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)


if __name__ == "__main__":
    main()

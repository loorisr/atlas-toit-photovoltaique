"""Serveur de fichiers local acceptant les requêtes Range, indispensables à PMTiles."""

from __future__ import annotations

import functools
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Gestionnaire(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript",
                      ".pmtiles": "application/octet-stream"}

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_GET(self):
        plage = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        chemin = Path(self.translate_path(self.path))
        if not plage or not chemin.is_file():
            return super().do_GET()
        taille = chemin.stat().st_size
        debut = int(plage[1])
        fin = min(int(plage[2]) if plage[2] else taille - 1, taille - 1)
        if debut > fin:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{taille}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        with chemin.open("rb") as f:
            f.seek(debut)
            corps = f.read(fin - debut + 1)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(chemin)))
        self.send_header("Content-Range", f"bytes {debut}-{fin}/{taille}")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, *args):
        pass


def demarrer(dossier: Path, port: int) -> None:
    serveur = ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Gestionnaire, directory=str(dossier)))
    print(f"Site disponible sur http://localhost:{port} (Ctrl+C pour arrêter)", flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass

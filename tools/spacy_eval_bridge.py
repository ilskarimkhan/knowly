"""Loopback-only spaCy vector adapter for synthetic retrieval experiments.

This optional development tool is not a production embedding service.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="en_core_web_md")
    parser.add_argument("--port", type=int, default=18987)
    args = parser.parse_args()

    import spacy  # Optional dependency installed outside the project environment.

    nlp = spacy.load(
        args.model, exclude=["tagger", "parser", "ner", "lemmatizer", "attribute_ruler"]
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/embeddings":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 50000:
                    raise ValueError("invalid content length")
                value = json.loads(self.rfile.read(size))["input"]
                if not isinstance(value, str) or len(value) > 12000:
                    raise ValueError("invalid input")
                vector = [float(x) for x in nlp(value).vector]
                body = json.dumps({"data": [{"embedding": vector}]}).encode()
            except (ValueError, KeyError, TypeError):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

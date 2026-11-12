"""Serve local E5 ONNX embeddings on loopback for synthetic evaluation only."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--port", type=int, default=18988)
    parser.add_argument("--threads", type=int, default=2, choices=range(1, 33))
    args = parser.parse_args()

    # Optional dependencies belong in a separate evaluation environment.
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    model_dir = Path(args.model_dir)
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=512)
    options = ort.SessionOptions()
    options.intra_op_num_threads = args.threads
    session = ort.InferenceSession(
        str(model_dir / "model_quantized.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    input_names = {item.name for item in session.get_inputs()}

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
                encoded = tokenizer.encode(value)
                inputs = {
                    "input_ids": np.asarray([encoded.ids], dtype=np.int64),
                    "attention_mask": np.asarray([encoded.attention_mask], dtype=np.int64),
                    "token_type_ids": np.asarray([encoded.type_ids], dtype=np.int64),
                }
                states = session.run(None, {k: v for k, v in inputs.items() if k in input_names})[0]
                mask = inputs["attention_mask"][..., None]
                vector = (states * mask).sum(axis=1) / mask.sum(axis=1)
                norm = float(np.linalg.norm(vector))
                if not np.isfinite(norm) or norm == 0:
                    raise ValueError("invalid vector")
                body = json.dumps({"data": [{"embedding": (vector[0] / norm).tolist()}]}).encode()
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

"""Local batch access to the same model used by the microphone."""
import gc
import json
import socketserver
import threading
from pathlib import Path
import numpy as np
import torch


def start(engine):
    root = Path.home()/'.cache'/'capswriter-asr'
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    path = root/'inference.sock'
    path.unlink(missing_ok=True)

    class Handler(socketserver.StreamRequestHandler):
        timeout = 30

        def handle(self):
            try:
                sizes = json.loads(self.rfile.readline(256))
                if not isinstance(sizes, list) or len(sizes) > 4:
                    raise ValueError('invalid batch')
                audio = []
                for size in sizes:
                    if type(size) is not int or not 0 < size <= 16000*1200:
                        raise ValueError('invalid segment')
                    buf = self.rfile.read(size*4)
                    if len(buf) != size*4:
                        raise EOFError()
                    audio.append((np.frombuffer(buf, dtype='<f4').copy(), 16000))
                texts = []
                if audio:
                    with engine.inference_lock:
                        old = engine.asr.max_new_tokens
                        try:
                            engine.asr.max_new_tokens = 16384
                            texts = [r.text for r in engine.asr.transcribe(audio=audio)]
                        finally:
                            engine.asr.max_new_tokens = old
                reply = dict(texts=texts)
            except Exception as exc:
                reply = dict(error=str(exc))
            if 'error' in reply or (sizes and len(sizes) > 1):
                if 'error' in reply:
                    gc.collect()
                torch.cuda.empty_cache()
            self.wfile.write(json.dumps(reply).encode()+b'\n')

    server = socketserver.UnixStreamServer(str(path), Handler)
    threading.Thread(target=server.serve_forever, daemon=True, name='asr-batch').start()

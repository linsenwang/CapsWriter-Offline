"""Caller serializes requests with the CapsWriter engine lock."""
import atexit, json, os, socket, subprocess, warnings
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
import numpy as np

class Resident:
    def __init__(self, fallback):
        self.max_new_tokens = 512
        self.fallback = fallback
        self.local = self.child = self.pipe = None
        atexit.register(self.close)
        try:
            self.start()
        except Exception as e:
            self.recover(e)

    def start(self):
        root=Path.home()/'.cache/huggingface/hub/models--Qwen--Qwen3-ASR-1.7B'
        model=root/'snapshots'/(root/'refs/main').read_text().strip()
        python=Path.home()/'miniconda3/envs/mineru/bin/python'
        worker=Path(__file__).with_name('resident_worker.py')
        env=dict(os.environ, PYTHONNOUSERSITE='1', HF_HUB_OFFLINE='1',
                 VLLM_NO_USAGE_STATS='1', VLLM_ENABLE_V1_MULTIPROCESSING='0',
                 OMP_NUM_THREADS='4')
        env.pop('PYTHONPATH',None)
        env.update(CUDA_HOME='/usr/local/cuda-13.1', FLASHINFER_CUDA_ARCH_LIST='12.0f',
                   PATH='/usr/local/cuda-13.1/bin:/usr/local/bin:/usr/bin:/bin',
                   VLLM_LOGGING_LEVEL='WARNING')
        parent, child=socket.socketpair()
        self.pipe=Connection(parent.detach())
        with child:
            fd=child.fileno()
            self.child=subprocess.Popen([str(python),'-u',str(worker),str(fd),
                                         str(os.getpid()),str(model)],pass_fds=(fd,),
                                        env=env,stdin=subprocess.DEVNULL,cwd=worker.parent)
        if not self.pipe.poll(300) or self.pipe.recv_bytes()!=b'ready':
            raise RuntimeError('vLLM startup failed')
        print('[Shared ASR] vLLM ready, KV 384 MiB, batch 4',flush=True)

    def close(self):
        if self.pipe:
            self.pipe.close()
            self.pipe=None
        if self.child is not None:
            if self.child.poll() is None:
                self.child.kill()
            self.child.wait()
            self.child=None

    def recover(self, error):
        self.close()
        warnings.warn(f'vLLM unavailable ({error!r}), using Transformers')
        self.local=self.fallback()
        print('[Shared ASR] Transformers fallback ready',flush=True)

    def transcribe(self,audio,context='',language=None,return_time_stamps=False):
        items=audio if isinstance(audio,list) else [audio]
        if self.local is None:
            try:
                pieces=[]
                counts=[]
                for x,sr in items:
                    if sr!=16000:
                        from scipy.signal import resample_poly
                        x=resample_poly(x,16000,sr)
                    chunks=np.array_split(x,max(1,(len(x)+719999)//720000))
                    counts.append(len(chunks))
                    pieces.extend(chunks)
                texts=[]
                for i in range(0,len(pieces),4):
                    batch=pieces[i:i+4]
                    self.pipe.send_bytes(json.dumps([len(batch),context or '']).encode())
                    for x in batch:
                        self.pipe.send_bytes(np.asarray(x,dtype='<f4').tobytes())
                    if not self.pipe.poll(120):
                        raise TimeoutError('vLLM inference timeout')
                    result=json.loads(self.pipe.recv_bytes())
                    if 'error' in result:
                        raise RuntimeError(result['error'])
                    if len(result['texts'])!=len(batch):
                        raise RuntimeError('Incomplete ASR batch')
                    texts.extend(result['texts'])
                offsets=np.cumsum([0]+counts)
                return [SimpleNamespace(text=''.join(texts[a:b])) for a,b in zip(offsets,offsets[1:])]
            except Exception as e:
                self.recover(e)
        self.local.max_new_tokens=self.max_new_tokens
        return self.local.transcribe(audio=audio,context=context or '',language=language,
                                     return_time_stamps=return_time_stamps)

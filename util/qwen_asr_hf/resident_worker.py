"""One GPU worker, reachable only through a socket inherited from CapsWriter."""
import os, sys, signal, ctypes, json
from multiprocessing.connection import Connection

def main():
    parent = int(sys.argv[2])
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid()!=parent:
        sys.exit(1)
    pipe = Connection(int(sys.argv[1]))
    import numpy as np
    from vllm import LLM, SamplingParams
    model = LLM(model=sys.argv[3], max_model_len=2048, max_num_seqs=4,
                enable_prefix_caching=False, mm_processor_cache_gb=0,
                limit_mm_per_prompt={'audio':1}, gpu_memory_utilization=.36,
                kv_cache_memory_bytes=384*1024**2, skip_mm_profiling=True,
                max_num_batched_tokens=768, disable_log_stats=True, seed=0,
                compilation_config=dict(mode=0,cudagraph_mode='FULL_DECODE_ONLY',
                                        cudagraph_capture_sizes=[1,2,4]))
    sampling = SamplingParams(temperature=0, max_tokens=768)
    def decode(items, context):
        context = context.replace('<|','').replace('|>','')[-256:]
        prompt = ('<|im_start|>system\n'+context+'<|im_end|>\n'
                  '<|im_start|>user\n<|audio_start|><|audio_pad|><|audio_end|><|im_end|>\n'
                  '<|im_start|>assistant\n')
        requests=[dict(prompt=prompt,multi_modal_data={'audio':(x,16000)}) for x in items]
        results=model.generate(requests,sampling,use_tqdm=False)
        texts=[]
        for x,r in zip(items,results,strict=True):
            out=r.outputs[0]
            if out.finish_reason=='length':
                if len(x)<32000:
                    raise RuntimeError('ASR output limit exceeded')
                texts.append(''.join(decode(np.array_split(x,2),context)))
            else:
                texts.append(out.text.split('<asr_text>')[-1].strip())
        return texts
    decode([np.zeros(16000,dtype='float32')],'')
    pipe.send_bytes(b'ready')
    while True:
        try:
            count,context=json.loads(pipe.recv_bytes())
        except EOFError:
            return
        items=[np.frombuffer(pipe.recv_bytes(),dtype='<f4').copy() for _ in range(count)]
        try:
            texts=decode(items,context)
            pipe.send_bytes(json.dumps(dict(texts=texts)).encode())
        except Exception as exc:
            pipe.send_bytes(json.dumps(dict(error=str(exc)[:500])).encode())
            return

if __name__=='__main__':
    main()

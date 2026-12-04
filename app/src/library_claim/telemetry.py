"""Observed timings and allowlisted SDK usage; never secrets, payloads or guessed costs."""
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps


def usage_snapshot(metadata):
    if metadata is None: return None
    if hasattr(metadata,'model_dump'): metadata=metadata.model_dump(mode='json',exclude_none=True)
    if not isinstance(metadata,dict): return None
    allowed = {'prompt_token_count','cached_content_token_count','candidates_token_count','response_token_count',
               'thoughts_token_count','tool_use_prompt_token_count','total_token_count'}
    result={k:v for k,v in metadata.items() if k in allowed and type(v) is int and v>=0}
    for key in ['prompt_tokens_details','candidates_tokens_details','response_tokens_details','cache_tokens_details','tool_use_prompt_tokens_details']:
        if isinstance(metadata.get(key),list):
            result[key]=[{'modality':str(v.get('modality','')), 'token_count':v['token_count']} for v in metadata[key]
                         if isinstance(v,dict) and type(v.get('token_count')) is int and v['token_count']>=0]
    return result or None


@contextmanager
def measured(sink, stage, model='', **context):
    start=time.perf_counter()
    event={'stage':stage,'model':model,'started_at':datetime.now(timezone.utc).isoformat(),'status':'ok','usage':None,
           'cost':None,'cost_currency':None,'cost_reason':'Provider SDK supplies no billed monetary amount; billing reconciliation required.',**context}
    try:
        yield event
    except BaseException as error:
        event['status']='cancelled' if type(error).__name__=='CancelledError' else 'error'
        event['error_type']=type(error).__name__
        raise
    finally:
        event['latency_ms']=round((time.perf_counter()-start)*1000,3)
        sink(event)


def timed_store(stage):
    def decorate(function):
        @wraps(function)
        def wrapped(self,sid,*args,**kwargs):
            with measured(lambda e:self.record_telemetry(sid,e),stage):
                return function(self,sid,*args,**kwargs)
        return wrapped
    return decorate

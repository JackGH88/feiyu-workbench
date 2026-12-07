"""Streaming local-only video return, durable outbox, idempotent server digest."""
import argparse
import http.client
import json
import mimetypes
import os
from pathlib import Path
import re
import uuid
from urllib.parse import urlsplit

RETURN_PATH=re.compile(r'/api/plugins/ai-edit/tasks/[^/]+/return')


def return_path(path):
    if not RETURN_PATH.fullmatch(path): raise ValueError('回传地址必须是本机视频剪辑回传接口。')
    return path


def send(descriptor, video):
    descriptor=Path(descriptor).resolve(); video=Path(video).resolve()
    data=json.loads(descriptor.read_text(encoding='utf-8')); url=urlsplit(data['endpoint'])
    if url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost','::1'):
        raise ValueError('回传地址必须是本机视频剪辑回传接口。')
    path=return_path(url.path)
    if not video.is_file() or not 0<video.stat().st_size<=1024**3: raise ValueError('成片不存在、为空或超过 1 GB。')
    outbox=descriptor.parent/'outbox.json'
    temp=outbox.with_suffix('.tmp'); temp.write_text(json.dumps({'video':str(video),'descriptor':str(descriptor)},ensure_ascii=False),encoding='utf-8')
    if os.name!='nt': os.chmod(temp,0o600)
    os.replace(temp,outbox)
    boundary='wb-'+uuid.uuid4().hex
    # ASCII wire filename; server stores original safe extension, never raw header input.
    if video.suffix.lower() not in ('.mp4','.mov','.m4v','.webm'): raise ValueError('仅支持 MP4/MOV/M4V/WebM 成片。')
    name='final'+video.suffix.lower()
    head=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    tail=f'\r\n--{boundary}--\r\n'.encode()
    conn=http.client.HTTPConnection(url.hostname,url.port,timeout=120)
    try:
        conn.putrequest('POST',path+('?' + url.query if url.query else ''))
        conn.putheader('Content-Type','multipart/form-data; boundary='+boundary)
        conn.putheader('Content-Length',str(len(head)+video.stat().st_size+len(tail)))
        conn.putheader('X-Video-Return-Token',data['token']); conn.endheaders(); conn.send(head)
        with video.open('rb') as f:
            for chunk in iter(lambda:f.read(1024*1024),b''): conn.send(chunk)
        conn.send(tail); response=conn.getresponse(); raw=response.read(1024*1024)
        payload=json.loads(raw)
        if response.status!=200:
            raise ValueError(payload.get('detail',{}).get('message','工作台拒绝回传。'))
        if payload.get('publishStatus') in ('linked','history'): outbox.unlink(missing_ok=True)
        return payload
    finally: conn.close()

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--descriptor',required=True); p.add_argument('--video'); args=p.parse_args()
    try:
        video=args.video or json.loads((Path(args.descriptor).parent/'outbox.json').read_text(encoding='utf-8'))['video']
        result=send(args.descriptor,video)
        print(json.dumps({'status':'saved','publishStatus':result['publishStatus'],'resultId':result['id']},ensure_ascii=False))
    except Exception as exc:
        print('回传未完成：'+str(exc)+ '；成片与待回传记录已保留，可用同一命令重试。')
        raise SystemExit(1)

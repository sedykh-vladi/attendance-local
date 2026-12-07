"""Privacy guardrails for the single-teacher local/private service."""
import base64, io, os, pathlib, re, stat, threading, time, zipfile
from collections import defaultdict, deque
from engine import require

STUDENT_FIELDS={"student_id","name","aliases","account_ids"}
PARTICIPANT_FIELDS={"account_id","name","connections","messages","reactions","speech_seconds","excluded"}
CAMERA_FIELDS={"student_id","camera_seconds","camera_unknown_seconds"}
def restrict_rows(data,field,allowed):
    rows=data.get(field)
    require(isinstance(rows,list),field+" must be an array")
    require(all(isinstance(r,dict) and set(r)<=allowed for r in rows),field+" contains unsupported fields; remove unnecessary personal data")
def validate_statistics(data):
    restrict_rows(data,"students",STUDENT_FIELDS);restrict_rows(data,"participants",PARTICIPANT_FIELDS)
def validate_cameras(data):restrict_rows(data,"camera_totals",CAMERA_FIELDS)

def excel_bytes(data,field):
    raw=base64.b64decode(data[field],validate=True)
    require(0<len(raw)<=7_000_000,"file size limit 7 MB")
    stream=io.BytesIO(raw)
    with zipfile.ZipFile(stream) as book:
        items=book.infolist()
        require(len(items)<=5000 and sum(x.file_size for x in items)<=70_000_000,"expanded Excel size limit 70 MB")
        names=set(book.namelist())
        require("[Content_Types].xml" in names and "xl/workbook.xml" in names,"expected XLSX workbook")
        require(not any(n.lower().endswith("vbaproject.bin") or n.lower().startswith("xl/externallinks/") for n in names),"macros and external workbook links are not allowed")
        for item in items:
            if item.filename.lower().endswith((".xml",".rels")):
                xml=book.read(item).replace(b"\x00",b"").upper()
                require(b"<!DOCTYPE" not in xml and b"<!ENTITY" not in xml,"XML document types and entities are not allowed")
    stream.seek(0)
    return stream

def secure_database(path):
    if path==":memory:":return
    p=pathlib.Path(path)
    require(not p.is_symlink(),"database must not be a symlink")
    if p.exists():
        require(stat.S_ISREG(p.stat().st_mode),"database must be a regular file")
    fd=os.open(p,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:os.fchmod(fd,0o600)
    finally:os.close(fd)

class AuthLimiter:
    def __init__(self,limit=10,window=60):
        self.limit=limit;self.window=window;self.failures={};self.lock=threading.Lock()
    def allow(self,peer,valid):
        now=time.monotonic()
        with self.lock:
            for k,q in list(self.failures.items()):
                while q and now-q[0]>=self.window:q.popleft()
                if not q:del self.failures[k]
            if valid:return True
            if peer not in self.failures:
                if len(self.failures)>=2048:return False
                self.failures[peer]=deque()
            q=self.failures[peer]
            if len(q)>=self.limit:return False
            q.append(now);return True

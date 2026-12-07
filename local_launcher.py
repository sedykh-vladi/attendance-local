"""Start the local-only application or create a consistent private SQLite backup."""
import os
import pathlib
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

ROOT=pathlib.Path(__file__).resolve().parent
DB=ROOT/"attendance.sqlite3"

def backup():
    if not DB.is_file():
        raise SystemExit("База ещё не создана. Запустите Attendance.")
    folder=ROOT/"backups"
    folder.mkdir(mode=0o700,exist_ok=True)
    folder.chmod(0o700)
    target=folder/f"attendance-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
    with sqlite3.connect(str(DB)) as src, sqlite3.connect(str(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise RuntimeError("Ошибка проверки резервной копии")
    target.chmod(0o600)
    print(f"Резервная копия создана: {target}")

def main():
    os.umask(0o077)
    if "--backup" in sys.argv:
        backup()
        return
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    key=secrets.token_urlsafe(48)
    token=secrets.token_urlsafe(32)
    env={k:v for k,v in os.environ.items() if not k.startswith("ATTENDANCE_")}
    env.update(HOST="127.0.0.1",PORT=str(port),ATTENDANCE_DB=str(DB),
               ATTENDANCE_API_KEY=key,ATTENDANCE_LOCAL_LOGIN=token)
    url=f"http://127.0.0.1:{port}"
    proc=subprocess.Popen([sys.executable,str(ROOT/"server.py")],cwd=ROOT,env=env)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("Сервер не запустился")
            try:
                with urllib.request.urlopen(url+"/health",timeout=.3): pass
                break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("Сервер не ответил")
        print(f"Attendance работает локально: {url}\nКлюч для повторного входа: {key}\nНе закрывайте это окно до окончания работы. Ctrl+C — остановить.",flush=True)
        subprocess.run(["open",url+"/#login="+token],check=True)
        proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)

if __name__=="__main__":
    main()

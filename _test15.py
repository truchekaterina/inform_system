import os,subprocess,secrets,time,sys,pytest
from scripts.provision_local_test import provision
from uuid import uuid5,NAMESPACE_URL
print(uuid5(NAMESPACE_URL,'graph:fixtures:v1'),uuid5(NAMESPACE_URL,'manifest:fixtures:hr:v1'))
pwd=secrets.token_hex(20)
os.environ.update(POSTGRES_PASSWORD=pwd,RUN_E5='1')
cid=subprocess.check_output('docker run -d --rm -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD pgvector/pgvector:0.8.1-pg15-bookworm'.split(),text=True).strip()
try:
 port=int(subprocess.check_output(['docker','port',cid,'5432/tcp'],text=True).strip().split(':')[-1])
 for _ in range(35):
    time.sleep(1)
    if not subprocess.call(['docker','exec',cid,'pg_isready','-h','127.0.0.1','-U','postgres'],stdout=subprocess.DEVNULL):break
 os.environ.update(line.split('=',1) for line in provision('127.0.0.1',port,pwd) if '=' in line)
 sys.exit(pytest.main(['-q','--tb=short',*sys.argv[1:]]))
finally:
 subprocess.run(['docker','stop',cid],stdout=subprocess.DEVNULL)

from pathlib import Path
import hashlib, json, stat, sys, zipfile
root=Path(__file__).resolve().parents[1]
pub=root/'publish'
sa='soyuz-apollo-0.6.1-rc.3.zip'
om='sa-embassy-bridge-0.4.0-rc.1.zip'
expected={sa:'0a6b1931728859ba87cd2c03599e62107fb3ab6cc997f3f14aad4e493beda8ea',om:'dd02e6b8a857cb53a809f41bfa6d61a6af90d605472e6ff2b6741664c54fc95e'}
def sha(data): return hashlib.sha256(data).hexdigest()
def members(z):
    names=z.namelist()
    assert len(names)==len(set(names))
    for i in z.infolist():
        n=i.filename
        assert n and not n.startswith('/') and chr(92) not in n and '..' not in n.split('/') and not stat.S_ISLNK(i.external_attr>>16), n
    assert z.testzip() is None
    return {n:z.read(n) for n in names if not n.endswith('/')}
for name,digest in expected.items():
    assert sha((pub/name).read_bytes())==digest
    assert (pub/(name+'.sha256')).read_text(encoding='utf8').split()==[digest,name]
with zipfile.ZipFile(pub/sa) as z:
    a=members(z)
with zipfile.ZipFile(pub/om) as z:
    b=members(z)
m=json.loads(a['release-manifest.json'])
assert m['version']=='0.6.1-rc.3' and m['src']=='b4856a9' and len(m['kit'])==95
assert all(sha(a[n])==h for n,h in m['kit'].items())
skel={'projects/.gitkeep','system-projects/.gitkeep','port/inbox/.gitkeep','port/outbox/.gitkeep','port/large-files/.gitkeep'}
assert {n for n in a if n.startswith(('port/','projects/','system-projects/'))}==skel
assert all(a[n]==b'' for n in skel)
assert '.agents/config/instance.toml' not in a
assert len(b)==17 and {'.agents/skills/'+n:raw for n,raw in b.items()}=={n:raw for n,raw in a.items() if n.startswith('.agents/skills/sa-embassy-bridge/')}
actual={f.relative_to(root/'install').as_posix():f.read_bytes() for f in (root/'install').rglob('*') if f.is_file()}
assert actual==a, 'install/ differs from tested package'
print('Verified two ZIPs, manifest, empty skeleton, 17 matching Bridge files and install snapshot.')

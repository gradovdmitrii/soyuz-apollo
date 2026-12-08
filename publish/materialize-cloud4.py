import base64, hashlib, json
from pathlib import Path

# Reassemble the already verified cloud.4 ZIP byte-for-byte from the archived
# cloud.2 ZIP and this branch's immutable text delta. Never execute ZIP data.
root = Path(__file__).resolve().parent
old = (root / "soyuz-apollo-0.6.0-cloud.2.zip").read_bytes()
sha = lambda b: hashlib.sha256(b).hexdigest()
if sha(old) != "e46c08188e9c539df9467b35a1a97b48a62a4c5b26d9d0f686be042787bf4a06":
    raise ValueError("Unexpected baseline")
parts = []
for item in json.loads((root / "cloud4.delta.json").read_bytes()):
    if isinstance(item, list):
        a, b = item
        if not 0 <= a <= b <= len(old):
            raise ValueError("Invalid byte range")
        parts.append(old[a:b])
    else:
        parts.append(base64.b64decode(item, validate=True))
kit = b"".join(parts)
digest = "22b9a69ef726044a03edb03decd41034f439e19f489c223dce8622ffa75ae729"
if sha(kit) != digest:
    raise ValueError("Cloud.4 ZIP does not match approved bytes")
name = "soyuz-apollo-0.6.0-cloud.4.zip"
(root / name).write_bytes(kit)
(root / (name+".sha256")).write_text(f"{digest}  {name}\n",encoding="ascii")
